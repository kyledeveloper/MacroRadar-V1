export const names = [
  'rate10','spread','vix','vix3m','ratio','pc','skew','vvix','hv20','vrp','ivr','hy','tips','move','breadth','gex','flip',
  'be10','be5y5y','igoas','nfci','dxy','wti','gold','copper',
  'sahm','unrate','claims','ffr','fedbal','rrp','nfp',
  'cpi','corecpi','pce','corepce','ip','sent','cape','erp'
] as const;
export type Name = (typeof names)[number];
export interface Crossing { price:number; direction:'neg_to_pos'|'pos_to_neg' }
export interface AtmExpiry { expiry:string; known:number; total:number; usable:number }
export interface GexAnalysis {
  buckets:Record<'same_day'|'days_1_7'|'days_8_45'|'excluding_same_day',{value:number|null,included:number}>;
  scenarios:Record<'base'|'reverse'|'long_both'|'short_both',number>;
}
export interface AmericanComparison {
  status:'available'|'no_calendar'|'invalid_calendar'|'no_matches'|'unavailable';
  matched:number; total:number; black76:number|null; american:number|null; difference:number|null;
  source:string; excluded:Record<string,number>;
}
export interface Study {
  observations:number; excluded:Record<string,number>;
  groups:{source:string;method:string;positive:number;negative:number;missing:number;
    positive_median_pct:number|null;negative_median_pct:number|null}[];
}

export interface Reading {
  value:number|null;
  status:'fresh'|'reference'|'stale'|'unavailable';
  source:string;
  observed_at:string|null;
  regime:string|null;
  reason:string|null;
  change:number|null;
  momentum50d:number|null;
  spot:number|null;
  included:number;
  rateAsOf:string|null;
  quality?:'estimated';
  fetchedAt?:string|null;
  oiKnown?:number;
  oiTotal?:number;
  forwardFallbackCount?:number;
  atmKnown?:number;
  atmTotal?:number;
  atmUsable?:number;
  coverageLimited?:boolean;
  quoteTimeUnknown?:boolean;
  oiEmptyExpiries?:string[];
  atmByExpiry?:AtmExpiry[];
  crossings?:Crossing[];
  sourceAsOf?:string|null;
  modelRegime?:string|null;
  analysis?:GexAnalysis;
  american?:AmericanComparison;
  nextReleaseAt?:string|null;
  referencePeriod?:string|null;
  calendarVersion?:string|null;
}

export interface Snapshot {
  health?:{
    issues:boolean; states:Partial<Record<Name,string>>;
    auditAt:string|null; gaps:number; backupAt:string|null; backupFailed:boolean;
  };
  collector:{
    status:'running'|'waiting'|'stopped'|'unknown';
    lastCompletedAt:string|null;
    startedAt:string|null;
    nextRunAt:string|null;
    overdue:boolean;
  };
  timestamp:string|null;
  mode:'demo'|'live'|'offline';
  metrics:Record<Name,Reading>;
  study?:Study;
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
function counts(input:unknown):Record<string,number>{
  return Object.fromEntries(Object.entries(obj(input)).filter((entry):entry is [string,number]=>
    typeof entry[1]==='number' && Number.isSafeInteger(entry[1]) && entry[1]>=0));
}
function americanComparison(input:unknown):AmericanComparison|undefined {
  const a=obj(input), status=a.status;
  if(status!=='available' && status!=='no_calendar' && status!=='invalid_calendar' &&
    status!=='no_matches' && status!=='unavailable') return undefined;
  const matched=count(a.matched), total=count(a.total);
  if(matched>total) return undefined;
  const black76=finite(a.black76), american=finite(a.american), difference=finite(a.difference);
  if(status==='available' && (!matched || black76===null || american===null || difference===null)) return undefined;
  return {status,matched,total,black76:status==='available'?black76:null,
    american:status==='available'?american:null,difference:status==='available'?difference:null,
    source:text(a.source)??'',excluded:counts(a.excluded)};
}
function studyData(input:unknown):Study|undefined {
  const s=obj(input);
  if(!Array.isArray(s.groups)) return undefined;
  const groups:Study['groups']=s.groups.flatMap(item=>{
    const g=obj(item), source=text(g.source), method=text(g.method);
    if(!source || !method) return [];
    const positive=count(g.positive), negative=count(g.negative);
    const sufficient=positive>=30 && negative>=30;
    return [{source,method,positive,negative,missing:count(g.missing),
      positive_median_pct:sufficient?finite(g.positive_median_pct):null,
      negative_median_pct:sufficient?finite(g.negative_median_pct):null}];
  });
  return {observations:count(s.observations),excluded:counts(s.excluded),groups};
}

function gexAnalysis(input:unknown):GexAnalysis|undefined {
  const a=obj(input), buckets=obj(a.buckets), scenarios=obj(a.scenarios);
  const parsedBuckets={} as GexAnalysis['buckets'];
  for(const key of ['same_day','days_1_7','days_8_45','excluding_same_day'] as const){
    const b=obj(buckets[key]), value=finite(b.value), included=b.included;
    if(typeof included!=='number' || !Number.isSafeInteger(included) || included<0 ||
      (included===0 ? b.value!==null : value===null)) return undefined;
    parsedBuckets[key]={value,included};
  }
  const parsedScenarios={} as GexAnalysis['scenarios'];
  for(const key of ['base','reverse','long_both','short_both'] as const){
    const value=finite(scenarios[key]);
    if(value===null) return undefined;
    parsedScenarios[key]=value;
  }
  return {buckets:parsedBuckets,scenarios:parsedScenarios};
}

function reading(input:unknown, allowEstimate=false, allowAnalysis=false):Reading {
  const m=obj(input);
  const observed_at=time(m.observed_at);
  const value=finite(m.value);
  const quality=allowEstimate && m.quality==='estimated' ? 'estimated' : undefined;
  const fetchedAt=quality ? time(m.fetched_at) : null;
  const status=m.status==='fresh'||m.status==='stale'||(quality && m.status==='reference')
    ? m.status : 'unavailable';
  const shown=(observed_at || (quality && fetchedAt)) && value!==null && status!=='unavailable';
  const unknown=m.quote_time_unknown===true || (!!quality && !observed_at);
  const guarded=m.coverage_limited===true || unknown;
  const modelRegime=shown && m.status==='fresh' && quality && unknown && m.coverage_limited===false
    && ['POSITIVE_GAMMA','NEGATIVE_GAMMA','NEUTRAL_GAMMA'].includes(String(m.model_regime)) ? text(m.model_regime) : null;
  const optionalCount=(v:unknown)=>typeof v==='number' && Number.isSafeInteger(v) && v>=0 ? v : undefined;
  const crossings:Crossing[]=Array.isArray(m.crossings) ? m.crossings.flatMap(item=>{
    const c=obj(item), price=finite(c.price), direction=c.direction;
    return price!==null && price>0 && (direction==='neg_to_pos'||direction==='pos_to_neg')
      ? [{price,direction}] : [];
  }) : [];
  const atmByExpiry:AtmExpiry[]=Array.isArray(m.atm_by_expiry) ? m.atm_by_expiry.flatMap(item=>{
    const e=obj(item), expiry=time(e.expiry);
    return expiry ? [{expiry,known:count(e.atm_known),total:count(e.atm_total),usable:count(e.atm_usable)}] : [];
  }) : [];
  return {
    american:allowAnalysis && shown && m.status==='fresh' ? americanComparison(m.american) : undefined,
    analysis:shown && allowAnalysis ? gexAnalysis(m.analysis) : undefined,
    source:text(m.source) ?? '', observed_at, quality, fetchedAt,
    forwardFallbackCount:Array.isArray(m.forward_fallback_expiries) ? m.forward_fallback_expiries.length : 0,
    oiKnown:quality ? count(m.oi_known) : undefined, oiTotal:quality ? count(m.oi_total) : undefined,
    atmKnown:optionalCount(m.atm_known), atmTotal:optionalCount(m.atm_total), atmUsable:optionalCount(m.atm_usable),
    coverageLimited:m.coverage_limited===true, quoteTimeUnknown:m.quote_time_unknown===true || (!!quality && !observed_at),
    oiEmptyExpiries:Array.isArray(m.oi_empty_expiries) ? m.oi_empty_expiries.filter((v):v is string=>!!time(v)) : [],
    atmByExpiry, crossings, sourceAsOf:time(m.source_asof), modelRegime,
    value:shown ? value : null, status:shown ? status:'unavailable',
    regime:shown && m.status==='fresh' && !guarded ? text(m.regime) : null, reason:text(m.reason),
    change:shown ? finite(m.change) : null,
    momentum50d:shown ? finite(m.momentum_50d) : null,
    spot:shown ? finite(m.spot) : null, included:shown ? count(m.included) : 0, rateAsOf:time(m.rate_asof),
    nextReleaseAt:time(m.next_release_at), referencePeriod:time(m.reference_period),
    calendarVersion:text(m.calendar_version),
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
  const items=Object.fromEntries(names.map(key=>[key,reading(metrics[key],key==='gex'||key==='flip',key==='gex')])) as Snapshot['metrics'];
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
  const c=obj(data.collector);
  const collector:Snapshot['collector']={
    status:c.status==='running'||c.status==='waiting'||c.status==='stopped' ? c.status : 'unknown',
    lastCompletedAt:time(c.last_completed_at), startedAt:time(c.started_at),
    nextRunAt:time(c.next_run_at), overdue:c.overdue===true,
  };
  const h=obj(data.health), audit=obj(h.audit), backup=obj(h.backup), checks=obj(h.metrics);
  const health=h.status==='ok'||h.status==='degraded'?{
    issues:h.status==='degraded', auditAt:time(audit.checked_at), gaps:count(audit.missing),
    backupAt:time(backup.checked_at), backupFailed:backup.status==='failed'||backup.mirror==='failed',
    states:Object.fromEntries(names.map(key=>[key,text(obj(checks[key]).state)??''])),
  }:undefined;
  return {health,collector,mode:data.mode,timestamp:time(data.timestamp),metrics:items,study:studyData(data.study),curve:points,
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

export interface HistoryRow {
  session:string;
  value:number;
  source:string;
  quality:'close'|'release'|'revised'|'estimated'|'estimated_limited';
}

export interface History {
  sessions:string[];
  rows:HistoryRow[];
}

export async function loadHistory(name:Name, days:30|90|365, signal:AbortSignal):Promise<History> {
  const query=new URLSearchParams({metric:name,days:String(days)});
  const response=await fetch(base+'/api/v1/history?'+query,{signal,cache:'no-store'});
  if (!response.ok) throw new Error('Cannot read metric history');
  const data=obj(await response.json());
  const session=(v:unknown):v is string => typeof v==='string' && /^\d{4}-\d{2}-\d{2}$/.test(v);
  if (data.metric!==name || !Array.isArray(data.rows) || !Array.isArray(data.sessions) ||
      !data.sessions.every(session)) throw new Error('Unexpected history response');
  const sessions=new Set<string>(data.sessions);
  const rows:HistoryRow[]=data.rows.map(item=>{
    const row=obj(item);
    const value=finite(row.value), source=text(row.source), quality=row.quality;
    if (!session(row.session) || !sessions.has(row.session) || value===null || !source ||
        (quality!=='close' && quality!=='release' && quality!=='revised'
          && quality!=='estimated' && quality!=='estimated_limited')) {
      throw new Error('Invalid history row');
    }
    return {session:row.session,value,source,quality};
  });
  return {sessions:[...sessions],rows};
}
