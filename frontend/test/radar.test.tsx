// @vitest-environment jsdom
import React, { act } from 'react';
import {createRoot} from 'react-dom/client';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect, test, vi} from 'vitest';
import {App, Dashboard} from '../src/App';
import {parseSnapshot} from '../src/snapshot';
import {packs} from '../src/i18n';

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
  expect(node.querySelectorAll('[data-metric]')).toHaveLength(15);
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
