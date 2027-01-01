// @vitest-environment jsdom
import React, { act } from 'react';
import {createRoot} from 'react-dom/client';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect, test, vi} from 'vitest';
import {App, Dashboard} from '../src/App';
import {names, parseSnapshot} from '../src/snapshot';
import {packs} from '../src/i18n';
import {bands, bandHealth} from '../src/health';
import {MetricHistory} from '../src/MetricReference';

const today = '2026-09-11';
const metric = {status:'fresh', value:0, source:'Example', observed_at:today, reason:null};
const sample = {
  schema_version:2, timestamp:today, mode:'demo',
  pool:{name:'Demo index', total:500, eligible:307, breadth_count:480, max_days:89,required_days:90, session:today},
  metrics:{gex:{...metric,regime:'NEUTRAL_GAMMA'}, flip:{...metric,value:null,status:'unavailable'},
    vix:{...metric,value:23.77,status:'stale'}, ivr:{...metric,status:'unavailable',value:42.13},
    breadth:{...metric,value:61.77}, ratio:{...metric,value:1.334,observed_at:null}}
};

test.each([
  {name:'cpi' as const, days:365, labels:["Jan 2026","Mar 2026","May 2026"]},
  {name:'claims' as const, days:90, labels:["Jan 14","Mar 12","May 14"]},
])('$name history uses release-date ticks and skips unpublished dates when selecting',async({name,days,labels})=>{
  const releases=['2026-01-14','2026-03-12','2026-05-14'];
  const start=Date.parse('2026-01-01');
  const sessions=Array.from({length:150},(_,i)=>new Date(start+i*86400000).toISOString().slice(0,10));
  const rows=releases.map((session,i)=>({session,value:i+1,source:'fixture',quality:'release'})).reverse();
  const fetch=vi.spyOn(globalThis,'fetch').mockResolvedValue(new Response(
    JSON.stringify({metric:name,rows,sessions})));
  const host=document.createElement('div');
  document.body.append(host);
  const root=createRoot(host);
  try {
    await act(async()=>root.render(<MetricHistory name={name} lang="en-US" mode="offline"
      format={(_,value)=>String(value)}/>));
    expect(fetch.mock.calls[0][0]).toContain('days='+days);
    const ticks=Array.from(host.querySelectorAll('time'));
    expect(ticks.map(tick=>tick.dateTime)).toEqual(releases);
    expect(ticks.map(tick=>tick.textContent)).toEqual(labels);
    expect(host.querySelector('.historyReading')?.textContent).toContain('2026-05-14');
    expect(host.querySelector('input[type="range"]')?.getAttribute('max')).toBe('2');
    expect(host.textContent).toContain('3 published observations');
    const graph=host.querySelector('.historyGraph')!;
    graph.getBoundingClientRect=()=>new DOMRect(0,0,480,154);
    const middle=parseFloat(ticks[1].style.left)*4.8;
    await act(async()=>graph.dispatchEvent(new MouseEvent('pointermove',{bubbles:true,clientX:middle})));
    expect(host.querySelector('.historyReading')?.textContent).toContain('2026-03-12');
  }finally{
    await act(async()=>root.unmount());
    host.remove();
    fetch.mockRestore();
  }
});

test('every locale has all descriptions, statuses, and dashboard labels',()=>{
  expect(Object.keys(packs)).toHaveLength(5);
  for (const pack of Object.values(packs)){
    expect(Object.keys(pack).sort()).toEqual(Object.keys(packs['en-US']).sort());
    expect(Object.values(pack).every(v=>v.trim())).toBe(true);
  }
});

test('all metric details display a collection schedule even without a reading',async()=>{
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  const host=document.createElement('div');
  const root=createRoot(host);
  const snapshot=parseSnapshot({...sample,metrics:{vix:{status:'unavailable',value:null}}});
  const classifications={cpi:'月频',claims:'周频',vix:'盘中轮询 · 日终',breadth:'日频 · 收盘后',gex:'按来源更新'};
  try {
    await act(async()=>root.render(<Dashboard snapshot={snapshot} lang="zh-CN"/>));
    for(const name of names){
      await act(async()=>host.querySelector<HTMLButtonElement>('[data-metric="'+name+'"]')!.click());
      const schedule=host.querySelector('dialog .detailSchedule');
      expect(schedule?.querySelector('dt')?.textContent,name).toBe('抓取频率');
      const description=schedule?.querySelector('dd')?.textContent;
      expect(description,name).toBeTruthy();
      if(name in classifications) expect(description,name).toBe(classifications[name as keyof typeof classifications]);
    }
  }finally{
    await act(async()=>root.unmount());
  }
});

test('health ranges apply metric-specific boundaries and respect data quality',()=>{
  const health=(name:Parameters<typeof bandHealth>[0],value:number,regime?:string)=>
    bandHealth(name,parseSnapshot({...sample,metrics:{...sample.metrics,[name]:{...metric,value,regime}}}).metrics[name]);
  expect(Object.keys(bands)).toHaveLength(30);
  expect(health('spread',-0.01)).toBe('risk');
  expect(health('spread',0)).toBe('caution');
  expect(health('spread',25)).toBe('good');
  expect(health('pc',0.80)).toBe('good');
  expect(health('pc',1.02)).toBe('caution');
  expect(health('pc',1.20)).toBe('risk');
  expect(health('ratio',0.99,'BACKWARDATION')).toBe('risk');
  expect(health('ratio',0.94,'CONTANGO')).toBe('good');
  expect(health('rate10',4.25)).toBeNull();
  expect(bandHealth('vix',parseSnapshot(sample).metrics.vix)).toBe('caution');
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
  expect(tag('vix').classList.contains('fresh')).toBe(false);
  expect(node.querySelector('[data-metric=vix] .timing')?.textContent).toBe('Current');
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
  expect(node.querySelector('[data-metric=vix] .timing')?.textContent).toBe('Stale');
  expect(node.querySelector('[data-metric=vix] .health-caution')?.textContent).toBe('Caution');
  expect(text('ivr')).not.toContain('42.13');
  expect(text('ratio')).not.toContain('1.33');
  expect(text('breadth')).toContain('61.77%');
  expect(node.textContent).toContain('89 / 90');
  expect(node.textContent).toContain('307 / 500');
  expect(node.textContent).toContain('480 / 500');
  expect(node.querySelectorAll('[data-metric]')).toHaveLength(40);
});

test('a fallback close is visible on the homepage with its historical label',()=>{
  const snapshot=parseSnapshot({...sample,metrics:{...sample.metrics,
    be10:{...metric,value:2.17,status:'stale',reason:'history_close'}}});
  const node=document.createElement('div');
  node.innerHTML=renderToStaticMarkup(<Dashboard snapshot={snapshot} lang="zh-CN"/>);
  const row=node.querySelector('[data-metric="be10"]')!;
  const tag=row.querySelector('.tag')!;
  expect(row.textContent).toContain('2.17%');
  expect(tag.textContent).toBe('历史收盘');
  expect(tag.hasAttribute('data-health')).toBe(false);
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

test('collector health separates estimates, stale and missing values across all 40 cards',()=>{
  const collector={status:'waiting',last_completed_at:today,overdue:true};
  const summary=(mode:string,state?:unknown)=>{
    const el=document.createElement('div');
    const snapshot=parseSnapshot({...sample,mode,collector:state,
      metrics:{...sample.metrics,gex:{...metric,quality:'estimated'}}});
    el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={snapshot} lang="en-US"/>);
    return el.querySelector('.collection')?.textContent;
  };
  const live=summary('live',collector);
  for(const label of ['Collector waiting',today,'Overdue','Current 2','Estimate 1','Stale 1','Unavailable 37','Check observation times']){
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

const v2 = (value:number, extra:Record<string,unknown> = {}) => ({...metric, value, ...extra});

test('V2 metrics and release metadata are parsed, including optional fields',()=>{
  const parsed=parseSnapshot({...sample,metrics:{...sample.metrics,
    unrate:v2(4.2,{observed_at:'2026-10-02',reference_period:'2026-09-01',
      next_release_at:'2026-11-06T08:30:00-05:00',calendar_version:'2027.1'}),
    cpi:v2(3.25),
    dxy:v2(98.4,{regime:'DOLLAR_STRENGTHENING'}),
  }});
  expect(Object.keys(parsed.metrics)).toHaveLength(40);
  expect(parsed.metrics.unrate.value).toBe(4.2);
  expect(parsed.metrics.unrate.nextReleaseAt).toBe('2026-11-06T08:30:00-05:00');
  expect(parsed.metrics.unrate.referencePeriod).toBe('2026-09-01');
  expect(parsed.metrics.unrate.calendarVersion).toBe('2027.1');
  expect(parsed.metrics.cpi.value).toBe(3.25);
  expect(parsed.metrics.dxy.regime).toBe('DOLLAR_STRENGTHENING');
  expect(parsed.metrics.be10.nextReleaseAt).toBeNull();
  const bad=parseSnapshot({...sample,metrics:{...sample.metrics,
    be10:v2(2.3,{next_release_at:'not-a-date',reference_period:'nope'})}});
  expect(bad.metrics.be10.nextReleaseAt).toBeNull();
  expect(bad.metrics.be10.referencePeriod).toBeNull();
});

test('V2 macro bands use the documented boundaries for health badges',()=>{
  const health=(name:Parameters<typeof bandHealth>[0],value:number)=>
    bandHealth(name,parseSnapshot({...sample,metrics:{...sample.metrics,[name]:v2(value)}}).metrics[name]);
  const cases:[Parameters<typeof bandHealth>[0],number,string|null][]=[
    ['be10',1.49,'risk'],['be10',1.5,'good'],['be10',2.5,'good'],['be10',2.51,'risk'],
    ['be5y5y',1.79,'risk'],['be5y5y',2.3,'good'],['be5y5y',2.31,'risk'],
    ['igoas',119.9,'good'],['igoas',120,'caution'],['igoas',200,'caution'],['igoas',200.1,'risk'],
    ['nfci',-0.01,'good'],['nfci',0,'caution'],['nfci',0.6,'caution'],['nfci',0.61,'risk'],
    ['sahm',0.49,'good'],['sahm',0.5,'risk'],
    ['unrate',3.99,'good'],['unrate',4,'caution'],['unrate',5,'caution'],['unrate',5.01,'risk'],
    ['claims',229,'good'],['claims',230,'caution'],['claims',300,'caution'],['claims',300.1,'risk'],
    ['cpi',0.9,'risk'],['cpi',1,'caution'],['cpi',3,'caution'],['cpi',3.1,'risk'],
    ['corecpi',3.1,'risk'],['pce',1,'caution'],['corepce',0.9,'risk'],
    ['ip',-0.1,'risk'],['ip',0,'good'],['ip',3,'good'],['ip',3.1,'caution'],
    ['sent',69.9,'risk'],['sent',70,'good'],['sent',85,'good'],['sent',85.1,'caution'],
    ['cape',19.9,'good'],['cape',20,'caution'],['cape',30,'caution'],['cape',30.1,'risk'],
    ['erp',-0.1,'risk'],['erp',0,'caution'],['erp',3,'caution'],['erp',3.1,'good'],
  ];
  for(const [name,value,expected] of cases){
    expect(health(name,value),name+' '+value).toBe(expected);
  }
  for(const name of ['dxy','wti','gold','copper','ffr','fedbal','rrp','nfp'] as const){
    expect(bands[name],name).toBeUndefined();
  }
});

test('V2 dashboard formats units, directional regimes and the economic calendar',()=>{
  const snapshot=parseSnapshot({...sample,timestamp:'2026-10-09T20:00:00Z',metrics:{...sample.metrics,
    be10:v2(2.3),igoas:v2(96),dxy:v2(98.4,{regime:'DOLLAR_STRENGTHENING'}),
    wti:v2(79.89,{regime:'OIL_NORMAL'}),gold:v2(3603.1,{regime:'RISING'}),copper:v2(5.4,{regime:'FALLING'}),
    claims:v2(221,{next_release_at:'2026-10-15T08:30:00-04:00',reference_period:'2026-10-03'}),
    fedbal:v2(6.709,{regime:'BALANCE_SHEET_CONTRACTING',next_release_at:'2026-10-15T16:30:00-04:00'}),
    rrp:v2(320.5),nfp:v2(159100,{change:50}),ffr:v2(4.14,{regime:'RESTRICTIVE'}),
    cape:v2(38.3,{next_release_at:'2026-11-01T12:00:00-05:00',reference_period:'2026-10-01'}),
    erp:v2(-1.42,{next_release_at:'2026-11-01T12:00:00-05:00',reference_period:'2026-10-01'}),
    sahm:v2(0.10,{next_release_at:'2026-11-06T08:30:00-05:00',reference_period:'2026-09-01'}),
    unrate:v2(4.2,{next_release_at:'2026-11-06T08:30:00-05:00',reference_period:'2026-09-01',
      observed_at:'2026-10-02',calendar_version:'2027.1'}),
  }});
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={snapshot} lang="en-US"/>);
  const text=(key:string)=>el.querySelector('[data-metric="'+key+'"]')!.textContent!;
  expect(text('be10')).toContain('2.30%');
  expect(text('igoas')).toContain('96.0 bp');
  expect(text('dxy')).toContain('98.40');
  expect(text('wti')).toContain('$79.89');
  expect(text('gold')).toContain('$3,603.10');
  expect(text('copper')).toContain('$5.40');
  expect(text('claims')).toContain('221.0K');
  expect(text('fedbal')).toContain('$6.709T');
  expect(text('rrp')).toContain('$320.50B');
  expect(text('nfp')).toContain('159,100K');
  expect(text('ffr')).toContain('4.14%');
  expect(text('cape')).toContain('38.3×');
  expect(text('erp')).toContain('−1.42 pp');
  expect(text('sahm')).toContain('0.10 pp');
  const dxyTag=el.querySelector('[data-metric="dxy"] .tag')!;
  expect(dxyTag.textContent).toContain('Dollar strengthening');
  expect(dxyTag.getAttribute('data-health')).toBeNull();
  expect(el.querySelector('[data-metric="ffr"] .tag')!.textContent).toContain('Restrictive');
  expect(el.querySelector('[data-metric="nfp"] .tag')!.textContent).toContain('Current');
  const calendar=el.querySelector('.calendar')!;
  expect(calendar).toBeTruthy();
  expect(calendar.textContent).toContain('Economic calendar');
  expect(calendar.textContent).toContain('No consensus');
  expect(calendar.textContent).toContain('Next release');
  expect(calendar.querySelectorAll('tbody tr')).toHaveLength(6);
  expect(calendar.querySelector('tbody tr')!.textContent).toContain('Initial jobless claims');
  expect(calendar.textContent).toContain('4.2%');
});

test('V2 metric cards reuse the V1 interactive row and badge styling',()=>{
  const snapshot=parseSnapshot({...sample,metrics:{...sample.metrics,ip:v2(1.8)}});
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={snapshot} lang="en-US"/>);
  for(const key of ['vix','ip']){
    const row=el.querySelector('button.row[data-metric="'+key+'"]')!;
    expect(row).toBeTruthy();
    expect(row.querySelector('.identity b')).toBeTruthy();
    expect(row.querySelector('.figure .tag')).toBeTruthy();
  }
});

test('V2 industrial production renders year-over-year percent in both the card and the calendar',()=>{
  const snapshot=parseSnapshot({...sample,metrics:{...sample.metrics,
    ip:v2(1.8,{next_release_at:'2026-11-16T09:15:00-05:00',reference_period:'2026-09-01'})}});
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={snapshot} lang="en-US"/>);
  const card=el.querySelector('[data-metric="ip"] .figure strong')!;
  const calendarActual=el.querySelector('.calendar tbody td:nth-child(3)')!;
  expect([card.textContent,calendarActual.textContent]).toEqual(['1.8%','1.8%']);
});

test('V2 dollar index detail renders its 50-day momentum as a signed percentage',async()=>{
  const snapshot=parseSnapshot({...sample,metrics:{...sample.metrics,
    dxy:v2(98.4,{momentum_50d:1.35,regime:'DOLLAR_STRENGTHENING'})}});
  const host=document.createElement('div');
  document.body.append(host);
  const root=createRoot(host);
  try{
    await act(async()=>root.render(<Dashboard snapshot={snapshot} lang="en-US"/>));
    await act(async()=>host.querySelector<HTMLButtonElement>('[data-metric="dxy"]')!.click());
    const detail=host.querySelector('dialog')!.textContent;
    expect(detail).toContain('50-day momentum');
    expect(detail).toContain('+1.35%');
  }finally{
    await act(async()=>root.unmount());
    host.remove();
  }
});

test('V2 calendar marks stale or unavailable actuals and a missed release as overdue',()=>{
  const snapshot=parseSnapshot({...sample,timestamp:'2026-10-16T20:00:00Z',metrics:{...sample.metrics,
    cpi:v2(2.9,{status:'stale',reason:'release_overdue',observed_at:'2026-09-11',
      reference_period:'2026-08-01',next_release_at:'2026-10-14T08:30:00-04:00'}),
    unrate:v2(4.2,{next_release_at:'2026-11-06T08:30:00-05:00',reference_period:'2026-09-01'})}});
  const el=document.createElement('div');
  el.innerHTML=renderToStaticMarkup(<Dashboard snapshot={snapshot} lang="en-US"/>);
  const rows=[...el.querySelectorAll('.calendar tbody tr')];
  expect(rows).toHaveLength(2);
  expect(rows[0].textContent).toContain('CPI inflation');
  expect(rows[0].textContent).toContain('Stale');
  expect(rows[0].textContent).toContain('release date reached');
  expect(rows[0].textContent).not.toContain('Nov 10');
  expect(rows[1].textContent).toContain('Unemployment rate');
});

test('V2 release countdown uses calendar dates so a later-today release reads today',async()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  const el=document.createElement('div'), root=createRoot(el);
  const before=new Date(2026,9,14,9,0,0), later=new Date(2026,9,14,23,0,0);
  const parsed=parseSnapshot({...sample,timestamp:before.toISOString(),metrics:{...sample.metrics,
    unrate:v2(4.2,{observed_at:'2026-09-11',reference_period:'2026-08-01',
      next_release_at:later.toISOString(),calendar_version:'2027.1'})}});
  try{
    await act(async()=>root.render(<Dashboard snapshot={parsed} lang="en-US"/>));
    await act(async()=>el.querySelector<HTMLButtonElement>('[data-metric=unrate]')!.click());
    const detail=el.querySelector('dialog')!.textContent!;
    expect(detail).toContain('today');
    expect(detail).not.toContain('in 1 days');
  }finally{await act(async()=>root.unmount());}
});

test('V2 detail shows reference period, next release countdown, calendar version and help',async()=>{
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
  Object.defineProperty(HTMLDialogElement.prototype,'showModal',{configurable:true,value(){this.setAttribute('open','');}});
  const el=document.createElement('div'), root=createRoot(el);
  const parsed=parseSnapshot({...sample,timestamp:'2026-10-09T20:00:00Z',metrics:{...sample.metrics,
    unrate:v2(4.2,{observed_at:'2026-10-02',reference_period:'2026-09-01',
      next_release_at:'2026-11-06T08:30:00-05:00',calendar_version:'2027.1'})}});
  try{
    await act(async()=>root.render(<Dashboard snapshot={parsed} lang="en-US"/>));
    await act(async()=>el.querySelector<HTMLButtonElement>('[data-metric=unrate]')!.click());
    const detail=el.querySelector('dialog')!.textContent!;
    expect(detail).toContain('Reference period');
    expect(detail).toContain('2026-09-01');
    expect(detail).toContain('Next release');
    expect(detail).toContain('in 28 days');
    expect(detail).toContain('Release calendar version');
    expect(detail).toContain('2027.1');
    expect(detail).toContain('US civilian unemployment rate');
  }finally{await act(async()=>root.unmount());}
});

test('every locale carries V2 titles, help, regimes, reasons and calendar labels',()=>{
  const needed=['be10','be10Help','igoas','igoasHelp','dxy','dxyHelp','sahm','sahmHelp',
    'claims','claimsHelp','ffr','ffrHelp','fedbal','fedbalHelp','nfp','nfpHelp',
    'cpi','cpiHelp','cape','capeHelp','erp','erpHelp',
    'DOLLAR_STRENGTHENING','OIL_INFLATION_PRESSURE','BALANCE_SHEET_CONTRACTING',
    'ACCOMMODATIVE','RESTRICTIVE','RISING','FALLING','FLAT',
    'release_overdue','release_not_published','release_calendar_expired',
    'macroInflation','crossAsset','macroValuation',
    'economicCalendar','calendarHint','calendarLastRelease','calendarNextRelease',
    'nextRelease','referencePeriod','nextReleaseIn','releaseCalendarVersion',
    'healthErpContext','healthNfciContext','healthFfrContext','healthFedbalContext'];
  for(const pack of Object.values(packs)){
    for(const key of needed){
      expect(pack[key as keyof typeof pack],key).toBeTruthy();
      expect(String(pack[key as keyof typeof pack]).trim()).not.toBe('');
    }
  }
});
