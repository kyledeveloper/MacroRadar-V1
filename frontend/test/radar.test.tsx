// @vitest-environment jsdom
import React, { act } from 'react';
import {createRoot} from 'react-dom/client';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect, test, vi} from 'vitest';
import {App, Dashboard} from '../src/App';
import {parseSnapshot} from '../src/snapshot';
import {packs} from '../src/i18n';
import {bands, bandHealth} from '../src/health';

const today = '2026-09-11';
const metric = {status:'fresh', value:0, source:'Example', observed_at:today, reason:null};
const sample = {
  schema_version:2, timestamp:today, mode:'demo',
  pool:{name:'Demo index', total:500, eligible:307, breadth_count:480, max_days:89,required_days:90, session:today},
  metrics:{gex:{...metric,regime:'NEUTRAL_GAMMA'}, flip:{...metric,value:null,status:'unavailable'},
    vix:{...metric,value:23.77,status:'stale'}, ivr:{...metric,status:'unavailable',value:42.13},
    breadth:{...metric,value:61.77}, ratio:{...metric,value:1.334,observed_at:null}}
};

test('every locale has all descriptions, statuses, and dashboard labels',()=>{
  expect(Object.keys(packs)).toHaveLength(5);
  for (const pack of Object.values(packs)){
    expect(Object.keys(pack).sort()).toEqual(Object.keys(packs['en-US']).sort());
    expect(Object.values(pack).every(v=>v.trim())).toBe(true);
  }
});

test('health ranges apply metric-specific boundaries and respect data quality',()=>{
  const health=(name:Parameters<typeof bandHealth>[0],value:number,regime?:string)=>
    bandHealth(name,parseSnapshot({...sample,metrics:{...sample.metrics,[name]:{...metric,value,regime}}}).metrics[name]);
  expect(Object.keys(bands)).toHaveLength(15);
  expect(health('spread',-0.01)).toBe('risk');
  expect(health('spread',0)).toBe('caution');
  expect(health('spread',25)).toBe('good');
  expect(health('pc',0.80)).toBe('good');
  expect(health('pc',1.02)).toBe('caution');
  expect(health('pc',1.20)).toBe('risk');
  expect(health('ratio',0.99,'BACKWARDATION')).toBe('risk');
  expect(health('ratio',0.94,'CONTANGO')).toBe('good');
  expect(health('rate10',4.25)).toBeNull();
  expect(bandHealth('vix',parseSnapshot(sample).metrics.vix)).toBeNull();
});

test('fresh regime badges show health colours while non-directional status stays neutral',()=>{
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,
    gex:{...metric,value:1,regime:'POSITIVE_GAMMA'},
    breadth:{...metric,value:42,regime:'NEUTRAL'},
    hy:{...metric,value:510,regime:'DISTRESS'},
    vix:{...metric,value:21,regime:null}}});
  const node=document.createElement('div');
  node.innerHTML=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
  const tag=(key:string)=>node.querySelector('[data-metric="'+key+'"] .tag')!;
  expect(tag('gex').getAttribute('data-health')).toBe('good');
  expect(tag('gex').classList.contains('health-good')).toBe(true);
  expect(tag('breadth').getAttribute('data-health')).toBe('caution');
  expect(tag('breadth').classList.contains('health-caution')).toBe(true);
  expect(tag('hy').getAttribute('data-health')).toBe('risk');
  expect(tag('hy').classList.contains('health-risk')).toBe(true);
  expect(tag('hy').getAttribute('aria-label')).toContain('Health: Risk');
  expect(tag('vix').getAttribute('data-health')).toBe('caution');
  expect(tag('vix').classList.contains('fresh')).toBe(true);
  expect(node.querySelector('.healthLegend')!.textContent).toContain('Healthy');
  expect(node.querySelector('.healthLegend')!.textContent).toContain('Caution');
  expect(node.querySelector('.healthLegend')!.textContent).toContain('Risk');
});

test('a valid zero is distinct from absent, undated, stale, and fallback data',()=>{
  const parsed=parseSnapshot(sample);
  const node=document.createElement('div');
  node.innerHTML=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
  const text=(key:string)=>node.querySelector('[data-metric="'+key+'"]')?.textContent;
  expect(text('gex')).toContain('0.00');
  expect(text('gex')).toContain('Flat gamma');
  expect(text('flip')).not.toContain('0.00');
  expect(text('vix')).toContain('23.77');
  expect(text('vix')).toContain('Stale');
  expect(text('ivr')).not.toContain('42.13');
  expect(text('ratio')).not.toContain('1.33');
  expect(text('breadth')).toContain('61.77%');
  expect(node.textContent).toContain('89 / 90');
  expect(node.textContent).toContain('307 / 500');
  expect(node.textContent).toContain('480 / 500');
  expect(node.querySelectorAll('[data-metric]')).toHaveLength(17);
});

test('surface evidence for SPY and the index without hiding small nonzero estimates',()=>{
  const parsed=parseSnapshot({...sample,pool:{...sample.pool,max_days:207},
    metrics:{...sample.metrics,gex:{...metric,value:0.0004,regime:'POSITIVE_GAMMA',included:3257,
      reason:'forward_fallback',spot:778.57},pc:{...metric,value:1.28,regime:'EXTREME'}}});
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
  expect(el.textContent).toContain('0.0004B');
  expect(el.textContent).toContain('3,257');
  expect(el.textContent).toContain('778.57');
  expect(el.textContent).toContain('Fallback forwards');
  expect(el.textContent).toContain('Extreme fear');
  expect(el.textContent).toContain('207 / 252');
});

test('reject incompatible responses and never present an invalid flip',()=>{
  expect(()=>parseSnapshot({...sample,schema_version:1})).toThrow();
  expect(()=>parseSnapshot({...sample,mode:'unknown'})).toThrow();
  const invalid=parseSnapshot({...sample,metrics:{flip:{...metric,value:123}, gex:{...metric,value:null}}});
  expect(invalid.metrics.flip.value).toBeNull();
  const negative=parseSnapshot({...sample,metrics:{...sample.metrics,flip:{...metric,value:-1}}});
  expect(negative.metrics.flip.value).toBeNull();
});

test('fetches only the snapshot and clears old readings after failed refresh',async()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
  const el=document.createElement('div');
  const root=createRoot(el);
  const fetcher=vi.fn().mockResolvedValueOnce(new Response(JSON.stringify(sample))).mockResolvedValueOnce(new Response('',{status:503}));
  vi.stubGlobal('fetch',fetcher);
  try{
    await act(async()=>root.render(<App/>));
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0][0]).toBe('/api/v1/macro');
    expect(el.textContent).toContain('演示数据');
    expect(el.textContent).toContain('23.77');
    await act(async()=>el.querySelector<HTMLButtonElement>('[data-refresh]')!.click());
    expect(el.querySelector('[role=alert]')).toBeTruthy();
    expect(el.textContent).not.toContain('23.77');
    expect(fetcher).toHaveBeenCalledTimes(2);
  }finally{
    await act(async()=>root.unmount());
    vi.unstubAllGlobals();
  }
});

const estimated = {status:'fresh', quality:'estimated', value:1.2345, source:'Nasdaq public delayed',
  observed_at:null, coverage_limited:false, model_regime:'POSITIVE_GAMMA', fetched_at:'2026-12-24T17:10:00Z', oi_known:3200, oi_total:4700,
  reason:'nasdaq_estimate', regime:'POSITIVE_GAMMA'};

test('Nasdaq estimates retain unknown observation time and expose evidence',()=>{
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,gex:estimated,
    flip:{...estimated,value:730,regime:null}}});
  expect(parsed.metrics.gex.value).toBe(1.2345);
  expect(parsed.metrics.gex.observed_at).toBeNull();
  expect(parsed.metrics.gex.fetchedAt).toBe(estimated.fetched_at);
  expect(parsed.metrics.flip.value).toBe(730);
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
  const gex=el.querySelector('[data-metric=gex]')!.textContent;
  expect(gex).toContain('Positive gamma');
  expect(gex).toContain('Model estimate · Positive gamma');
  expect(gex).not.toContain('Current');
  expect(el.querySelector('[data-metric=gex] .tag')!.hasAttribute('data-health')).toBe(false);
  expect(el.textContent).toContain('3,200 / 4,700');
  expect(el.textContent).toContain('Quote time and open-interest date are unverified');
  expect(el.textContent).not.toContain('T+1 open interest');
});

test('an estimate requires a retrieval time and stale estimates remain labeled',()=>{
  for(const fetched_at of [null,'invalid']){
    expect(parseSnapshot({...sample,metrics:{gex:{...estimated,fetched_at}}}).metrics.gex.value).toBeNull();
  }
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,
    gex:{...estimated,status:'stale',regime:'POSITIVE_GAMMA'},
    vix:{...estimated}}});
  expect(parsed.metrics.vix.value).toBeNull();
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
  const gex=el.querySelector('[data-metric=gex]')!.textContent;
  expect(gex).toContain('Stale');
  expect(gex).toContain('Estimate');
  expect(gex).not.toContain('Positive gamma');
});

test('SPY reference estimates are visible and counted separately from stale readings',()=>{
  const reference={...estimated,status:'reference',source_asof:'2026-10-09',
    model_regime:'POSITIVE_GAMMA',reason:'nasdaq_reference'};
  const parsed=parseSnapshot({...sample,metrics:{gex:reference,flip:{...reference,value:600.5}}});
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="zh-CN"/>);
  for(const key of ['gex','flip']){
    expect(parsed.metrics[key as 'gex'|'flip'].modelRegime).toBeNull();
    expect(el.querySelector(`[data-metric=${key}] .tag`)!.textContent).toBe('参考估算');
  }
  expect(el.textContent).toContain('2026-10-09');
  expect(el.textContent).toContain('参考估算 2');
  expect(el.textContent).toContain('已过期 0');
});

test('estimate details separate retrieval and unknown observation times',async()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  const el=document.createElement('div');
  const root=createRoot(el);
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,gex:estimated}});
  try{
    await act(async()=>root.render(<Dashboard snapshot={parsed} lang="en-US"/>));
    await act(async()=>el.querySelector<HTMLButtonElement>('[data-metric=gex]')!.click());
    const dialog=el.querySelector('dialog')!;
    expect(dialog.textContent).toContain('Retrieved');
    expect(dialog.textContent).toContain('Unknown');
    expect(dialog.textContent).toContain('Known open-interest contracts');
    expect(dialog.textContent).toContain('3,200 / 4,700');
  }finally{await act(async()=>root.unmount());}
});

test('Nasdaq estimates disclose fallback forwards alongside incomplete coverage',async()=>{
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  const report={...sample,metrics:{...sample.metrics,
    gex:{...estimated,forward_fallback_expiries:['2026-12-24','2026-12-31']}}};
  const parsed=parseSnapshot(report);
  expect(parsed.metrics.gex.forwardFallbackCount).toBe(2);
  const html=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
  expect(html).toContain('Fallback forwards used for some expirations');
  expect(html).toContain('3,200 / 4,700');
  expect(html).toContain('Quote time and open-interest date are unverified');
  for(const invalid of [null,undefined,3,'2026-12-24']){
    const item=parseSnapshot({...report,metrics:{...report.metrics,
      gex:{...report.metrics.gex,forward_fallback_expiries:invalid}}});
    expect(item.metrics.gex.forwardFallbackCount).toBe(0);
  }
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
  const el=document.createElement('div');
  const root=createRoot(el);
  try{
    await act(async()=>root.render(<Dashboard snapshot={parsed} lang="en-US"/>));
    await act(async()=>el.querySelector<HTMLButtonElement>('[data-metric=gex]')!.click());
    expect(el.querySelector('dialog')!.textContent).toContain('Fallback forwards used for some expirations');
  }finally{await act(async()=>root.unmount());}
});

test('limited or untimed gamma estimates retain diagnostics without a directional badge',()=>{
  const evidence={...estimated,atm_known:8,atm_total:12,atm_usable:6,coverage_limited:true,
    quote_time_unknown:true,oi_empty_expiries:['2027-01-06']};
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,gex:evidence,
    flip:{...evidence,value:730,crossings:[{price:730,direction:'neg_to_pos'},
      {price:745,direction:'pos_to_neg'}]}}});
  expect(parsed.metrics.gex.atmKnown).toBe(8);
  expect(parsed.metrics.gex.atmUsable).toBe(6);
  expect(parsed.metrics.gex.coverageLimited).toBe(true);
  expect(parsed.metrics.gex.quoteTimeUnknown).toBe(true);
  expect(parsed.metrics.flip.crossings).toHaveLength(2);
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
  expect(el.querySelector('[data-metric=gex]')!.textContent).not.toContain('Positive gamma');
  expect(el.querySelector('[data-metric=gex]')!.textContent).not.toContain('Current');
  expect(el.textContent).toContain('6 / 8 / 12');
  expect(el.textContent).toContain('2027-01-06');
});

test('flip reasons and crossing directions remain distinguishable',()=>{
  for(const reason of ['reverse_only','search_incomplete','no_crossing']){
    const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,flip:{...metric,
      status:'unavailable',value:null,reason}}});
    expect(parsed.metrics.flip.reason).toBe(reason);
  }
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,gex:estimated,
    flip:{...estimated,value:730,crossings:[{price:730,direction:'neg_to_pos'},
      {price:745,direction:'pos_to_neg'},{price:-1,direction:'neg_to_pos'},
      {price:720,direction:'unknown'}]}}});
  expect(parsed.metrics.flip.crossings).toEqual([{price:730,direction:'neg_to_pos'},
    {price:745,direction:'pos_to_neg'}]);
});

test('estimated gamma badges do not use the current style and details distinguish crossings',async()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  const report={...sample,metrics:{...sample.metrics,gex:{...estimated,source_asof:'2026-12-23',
    atm_known:12,atm_total:12,atm_usable:12,atm_by_expiry:[{expiry:'2027-01-06',atm_known:12,atm_total:12,atm_usable:12}]},
    flip:{...estimated,value:730,crossings:[{price:730,direction:'neg_to_pos'},{price:745,direction:'pos_to_neg'}]}}};
  const el=document.createElement('div');
  const root=createRoot(el);
  try{
    await act(async()=>root.render(<Dashboard snapshot={parseSnapshot(report)} lang="en-US"/>));
    expect(el.querySelector('[data-metric=gex] .tag')!.classList.contains('fresh')).toBe(false);
    await act(async()=>el.querySelector<HTMLButtonElement>('[data-metric=flip]')!.click());
    expect(el.querySelector('dialog')!.textContent).toContain('Negative to positive');
    expect(el.querySelector('dialog')!.textContent).toContain('Positive to negative');
  }finally{await act(async()=>root.unmount());}
});

test('unknown quote time requires an explicit model regime for a direction',()=>{
  for(const extra of [{model_regime:null},{model_regime:'POSITIVE_GAMMA',coverage_limited:true},
    {model_regime:'POSITIVE_GAMMA',status:'stale'}]){
    const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,gex:{...estimated,...extra}}});
    const html=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
    expect(html).not.toContain('Positive gamma');
  }
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,gex:{...estimated,regime:'UNAVAILABLE'}}});
  const html=renderToStaticMarkup(<Dashboard snapshot={parsed} lang="en-US"/>);
  expect(html).toContain('Model estimate · Positive gamma');
});

const analysisFixture={
  buckets:{same_day:{value:0,included:2},days_1_7:{value:null,included:0},
    days_8_45:{value:-0.125,included:4},excluding_same_day:{value:-0.125,included:4}},
  scenarios:{base:-0.125,reverse:0.125,long_both:0,short_both:0}
};

test('GEX analysis validates the complete payload and preserves zero and empty buckets',()=>{
  const parse=(analysis:unknown,value:number|null=1)=>parseSnapshot({...sample,metrics:{
    ...sample.metrics,gex:{...metric,value,analysis}}}).metrics.gex;
  expect(parse(analysisFixture).analysis).toEqual(analysisFixture);
  expect(parse(analysisFixture,null).analysis).toBeUndefined();
  for(const bad of [undefined,null,{}, {...analysisFixture,scenarios:{...analysisFixture.scenarios,base:NaN}},
    {...analysisFixture,buckets:{...analysisFixture.buckets,same_day:{value:0,included:-1}}},
    {...analysisFixture,buckets:{...analysisFixture.buckets,days_1_7:{included:0}}}]){
    expect(parse(bad).analysis).toBeUndefined();
  }
});

test('GEX detail alone displays localized hypothetical diagnostics before ATM evidence',async()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  const el=document.createElement('div'), root=createRoot(el);
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,gex:{...metric,value:1,status:'stale',
    coverage_limited:true,analysis:analysisFixture,atm_known:2,atm_total:4,atm_usable:2,
    atm_by_expiry:[{expiry:today,atm_known:2,atm_total:4,atm_usable:2}]}}});
  try{
    await act(async()=>root.render(<Dashboard snapshot={parsed} lang="en-US"/>));
    expect(el.textContent).not.toContain('Hypothetical dealer positions');
    await act(async()=>el.querySelector<HTMLButtonElement>('[data-metric=gex]')!.click());
    const dialog=el.querySelector('dialog')!;
    expect(dialog.textContent).toContain('Hypothetical dealer positions');
    expect(dialog.textContent).toContain('−$0.1250B'.replace('0B','B'));
    expect(dialog.textContent).toContain('Stale');
    expect(dialog.textContent).toContain('Near-spot coverage is limited');
    expect(dialog.querySelector('.gexAnalysis')!.compareDocumentPosition(dialog.querySelector('.gammaEvidence h3')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }finally{await act(async()=>root.unmount());}
});

test('collector health separates estimates, stale and missing values across all 17 cards',()=>{
  const collector={status:'waiting',last_completed_at:today,overdue:true};
  const summary=(mode:string,state?:unknown)=>{
    const el=document.createElement('div');
    const snapshot=parseSnapshot({...sample,mode,collector:state,
      metrics:{...sample.metrics,gex:{...metric,quality:'estimated'}}});
    el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={snapshot} lang="en-US"/>);
    return el.querySelector('.collection')?.textContent;
  };
  const live=summary('live',collector);
  for(const label of ['Collector waiting',today,'Overdue','Current 2','Estimate 1','Stale 1','Unavailable 14','Check observation times']){
    expect(live).toContain(label);
  }
  expect(summary('live')).toContain('Collector status unknown');
  expect(summary('live',{status:'other'})).toContain('Collector status unknown');
  expect(summary('live',{status:'stopped'})).toContain('Collector stopped');
  expect(summary('live',{status:'running'})).toContain('Collector running');
  for(const mode of ['demo','offline'] as const){
    expect(summary(mode,collector)).toContain(packs['en-US'][mode]);
    expect(summary(mode,collector)).not.toContain('Collector waiting');
  }
});

const americanFixture={status:'available',matched:12,total:20,black76:1.25,american:1.5,difference:0.25,source:'Dividend calendar',excluded:{quote:8}};
const studyFixture={observations:70,excluded:{estimated:3},groups:[{
  source:'Verified',method:'v2',positive:30,negative:29,missing:2,positive_median_pct:1.23,negative_median_pct:9.87
}]};

test('P2 parses comparison only for fresh GEX and study independently of current reading',()=>{
  const parse=(status:string)=>parseSnapshot({...sample,study:studyFixture,metrics:{
    ...sample.metrics,gex:{...metric,status,american:americanFixture}}});
  expect(parse('fresh').metrics.gex.american).toEqual(americanFixture);
  expect(parse('stale').metrics.gex.american).toBeUndefined();
  expect(parse('unavailable').study?.observations).toBe(70);
  expect(parse('fresh').study?.groups[0].negative_median_pct).toBeNull();
  expect(parse('fresh').study?.groups[0].positive_median_pct).toBeNull();
});

test('P2 detail labels matched samples and prospective study without current GEX',async()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  const el=document.createElement('div'), root=createRoot(el);
  const parsed=parseSnapshot({...sample,study:{...studyFixture,groups:[{...studyFixture.groups[0],negative:30}]},metrics:{...sample.metrics,
    gex:{...metric,status:'fresh',quality:'estimated',fetched_at:today,american:americanFixture}}});
  try{
    await act(async()=>root.render(<Dashboard snapshot={parsed} lang="en-US"/>));
    await act(async()=>el.querySelector<HTMLButtonElement>('[data-metric=gex]')!.click());
    const detail=el.querySelector('dialog')!.textContent!;
    expect(detail).toContain('Matched sample');
    expect(detail).toContain('12 / 20');
    expect(detail).toContain('Estimate');
    expect(detail).toContain('15:30–15:45');
    expect(detail).toContain('next trading session');
    expect(detail).toContain('not a return forecast');
    expect(detail).toContain('1.23%');
    expect(detail).toContain('9.87%');
  }finally{await act(async()=>root.unmount());}
  const unavailable=parseSnapshot({...sample,study:{observations:0,excluded:{},groups:[]},
    metrics:{...sample.metrics,gex:{...metric,status:'unavailable',american:americanFixture}}});
  const el2=document.createElement('div'), root2=createRoot(el2);
  try{
    await act(async()=>root2.render(<Dashboard snapshot={unavailable} lang="en-US"/>));
    await act(async()=>el2.querySelector<HTMLButtonElement>('[data-metric=gex]')!.click());
    expect(el2.querySelector('dialog')!.textContent).toContain('Prospective study');
    expect(el2.querySelector('dialog')!.textContent).not.toContain('Matched sample');
  }finally{await act(async()=>root2.unmount());}
});
