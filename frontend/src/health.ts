import type {Name, Reading} from './snapshot';

export type Health = 'good' | 'caution' | 'risk';
type Band = {health:Health; min?:number; max?:number; includeMax?:boolean; excludeMin?:boolean};

// UI reference bands for US market conditions, shared by the badges and details.
export const bands:Partial<Record<Name, Band[]>> = {
  vix: [{health:'good',max:20},{health:'caution',min:20,max:30},{health:'risk',min:30}],
  vix3m: [{health:'good',max:20},{health:'caution',min:20,max:30},{health:'risk',min:30}],
  hv20: [{health:'good',max:20},{health:'caution',min:20,max:30},{health:'risk',min:30}],
  ratio: [{health:'good',max:.90},{health:'caution',min:.90,max:1.05},{health:'risk',min:1.05}],
  pc: [{health:'caution',max:.80},{health:'good',min:.80,max:1.02},
    {health:'caution',min:1.02,max:1.20},{health:'risk',min:1.20}],
  skew: [{health:'good',max:130,includeMax:true},
    {health:'caution',min:130,excludeMin:true,max:145,includeMax:true},{health:'risk',min:145,excludeMin:true}],
  vvix: [{health:'good',max:85},{health:'caution',min:85,max:110,includeMax:true},
    {health:'risk',min:110,excludeMin:true}],
  spread: [{health:'risk',max:0},{health:'caution',min:0,max:25},{health:'good',min:25}],
  hy: [{health:'good',max:350},{health:'caution',min:350,max:500,includeMax:true},
    {health:'risk',min:500,excludeMin:true}],
  tips: [{health:'good',max:1},{health:'caution',min:1,max:2,includeMax:true},
    {health:'risk',min:2,excludeMin:true}],
  move: [{health:'good',max:90},{health:'caution',min:90,max:120,includeMax:true},
    {health:'risk',min:120,excludeMin:true}],
  ivr: [{health:'good',max:40},{health:'caution',min:40,max:60,includeMax:true},
    {health:'risk',min:60,excludeMin:true}],
  breadth: [{health:'risk',max:40},{health:'caution',min:40,max:60},{health:'good',min:60}],
  vrp: [{health:'risk',max:0},{health:'good',min:0,max:3,includeMax:true},
    {health:'caution',min:3,excludeMin:true}],
  gex: [{health:'risk',max:0},{health:'caution',min:0,max:0,includeMax:true},
    {health:'good',min:0,excludeMin:true}],
};

export function bandHealth(name:Name, reading:Reading):Health|null {
  const {value, regime}=reading;
  if (reading.status!=='fresh' || value===null || reading.quality || reading.coverageLimited ||
      reading.quoteTimeUnknown || regime==='UNAVAILABLE') return null;
  // The collector owns VIX ratio hysteresis and classifies GEX before rounding.
  if (name==='ratio') {
    if (regime==='BACKWARDATION') return 'risk';
    if (regime==='CONTANGO') return 'good';
    if (regime==='NEUTRAL') return 'caution';
  }
  if (name==='gex') {
    if (regime==='POSITIVE_GAMMA') return 'good';
    if (regime==='NEGATIVE_GAMMA') return 'risk';
    return regime==='NEUTRAL_GAMMA' ? 'caution' : null;
  }
  return bands[name]?.find(({min,max,excludeMin,includeMax})=>
    (min===undefined || (excludeMin ? value>min : value>=min)) &&
    (max===undefined || (includeMax ? value<=max : value<max)))?.health ?? null;
}
