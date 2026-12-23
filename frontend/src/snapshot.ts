export const names = [
  'rate10','spread','vix','ratio','pc','skew','vvix','vrp','ivr','hy','tips','move','breadth','gex','flip'
] as const;
export type Name = (typeof names)[number];

export interface Reading {
  value:number|null;
  status:'fresh'|'stale'|'unavailable';
  source:string;
  observed_at:string|null;
  regime:string|null;
  reason:string|null;
  change:number|null;
  spot:number|null;
  included:number;
  rateAsOf:string|null;
}

export interface Snapshot {
  timestamp:string|null;
  mode:'demo'|'live'|'offline';
  metrics:Record<Name,Reading>;
  pool:{name:string,total:number,eligible:number,breadth_count:number,max_days:number,required_days:number,
    session:string|null,version:string|null,breadthSource:string|null};
  curve:[string,number][];
}

function obj(value:unknown):Record<string,unknown>{
  return value && typeof value==='object' && !Array.isArray(value) ? value as Record<string,unknown> : {};
}
function text(value:unknown){
  return typeof value==='string' && value.trim() ? value : null;
}
function time(value:unknown){
  const raw=text(value);
  return raw && Number.isFinite(Date.parse(raw)) ? raw : null;
}
function finite(value:unknown){
  return typeof value==='number' && Number.isFinite(value) ? value : null;
}
function count(value:unknown){
  return typeof value==='number' && Number.isSafeInteger(value) && value>=0 ? value : 0;
}

function reading(input:unknown):Reading {
  const m=obj(input);
  const observed_at=time(m.observed_at);
  const value=finite(m.value);
  const shown=observed_at && value!==null && (m.status==='fresh'||m.status==='stale');
  return {
    source:text(m.source) ?? '', observed_at,
    value:shown ? value : null, status:shown ? (m.status==='fresh'?'fresh':'stale'):'unavailable',
    regime:shown && m.status==='fresh' ? text(m.regime) : null, reason:text(m.reason),
    change:shown ? finite(m.change) : null,
    spot:shown ? finite(m.spot) : null, included:shown ? count(m.included) : 0, rateAsOf:time(m.rate_asof),
  };
}

export function parseSnapshot(input:unknown):Snapshot {
  const data=obj(input);
  const metrics=obj(data.metrics);
  const pool=obj(data.pool);
  if (data.schema_version!==2 || !Object.keys(metrics).length ||
    (data.mode!=='live' && data.mode!=='offline' && data.mode!=='demo')) {
    throw new Error('Unexpected radar response');
  }
  const items=Object.fromEntries(names.map(key=>[key,reading(metrics[key])])) as Snapshot['metrics'];
  if (items.gex.value===null || (items.flip.value??0)<=0) {
    items.flip={...items.flip,value:null,status:'unavailable',regime:null};
  }
  const curve=obj(data.yield_curve);
  const rates=obj(curve.rates);
  const tenors=['1M','3M','6M','1Y','2Y','5Y','10Y','30Y'];
  const points:[string,number][]=[];
  if (items.rate10.status==='fresh' && curve.is_fallback===false && curve.asof===items.rate10.observed_at) {
    for (const tenor of tenors) {
      const rate=finite(rates[tenor]);
      if(rate!==null) points.push([tenor,rate]);
    }
  }
  return {mode:data.mode,timestamp:time(data.timestamp),metrics:items,curve:points,
    pool:{name:text(pool.name)??'',session:time(pool.session),total:count(pool.total),
      version:text(pool.version),breadthSource:text(pool.breadth_source),
      eligible:count(pool.eligible),breadth_count:count(pool.breadth_count),
      max_days:count(pool.max_days),required_days:count(pool.required_days)}};
}

const base = (import.meta.env.VITE_API_BASE ?? '').replace(/\/+$/,'');
export async function load(signal:AbortSignal) {
  const response=await fetch(base+'/api/v1/macro',{signal,cache:'no-store'});
  if (!response.ok) throw new Error('Cannot read radar snapshot');
  return parseSnapshot(await response.json());
}
