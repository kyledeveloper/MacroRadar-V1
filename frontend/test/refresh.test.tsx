// @vitest-environment jsdom
import React, {act} from 'react';
import {createRoot} from 'react-dom/client';
import {afterEach, expect, test, vi} from 'vitest';
import {App} from '../src/App';

Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
const snapshot=(timestamp:string)=>({schema_version:2,mode:'live',timestamp,
  collector:{status:'stopped'},metrics:{vix:{status:'fresh',value:20,observed_at:timestamp}},pool:{}});
const response=(timestamp:string)=>new Response(JSON.stringify(snapshot(timestamp)));
const first='2026-09-11T12:00:00Z', next='2026-09-11T12:05:00Z';
function deferred(){
  let resolve!:(r:Response)=>void;
  const promise=new Promise<Response>(r=>{resolve=r;});
  return {promise,resolve};
}
async function mount(fetcher:ReturnType<typeof vi.fn>){
  localStorage.setItem('radar.language','en-US');
  vi.stubGlobal('fetch',fetcher);
  const el=document.createElement('div'), root=createRoot(el);
  await act(async()=>root.render(<App/>));
  return {el,root,click:()=>el.querySelector<HTMLButtonElement>('[data-refresh]')!.click(),
    feedback:()=>el.querySelector('[data-refresh-status]')?.textContent};
}
afterEach(()=>{vi.useRealTimers();vi.unstubAllGlobals();localStorage.clear();vi.restoreAllMocks();});

test('manual reads report pending, unchanged, newer publication and failure',async()=>{
  const pending=deferred();
  const fetcher=vi.fn().mockResolvedValueOnce(response(first)).mockReturnValueOnce(pending.promise)
    .mockResolvedValueOnce(response(next)).mockResolvedValueOnce(new Response('',{status:503}));
  const ui=await mount(fetcher);
  try{
    await act(async()=>ui.click());
    expect(ui.feedback()).toContain('Refreshing');
    expect(ui.el.querySelector<HTMLButtonElement>('[data-refresh]')!.disabled).toBe(true);
    await act(async()=>pending.resolve(response(first)));
    expect(ui.feedback()).toContain('Waiting for collection');
    expect(ui.el.textContent).toContain('Collector stopped');
    await act(async()=>ui.click());
    expect(ui.feedback()).toContain('Latest publication loaded');
    await act(async()=>ui.click());
    expect(ui.feedback()).toContain('Refresh failed');
    expect(ui.el.querySelector('[role=alert]')).toBeTruthy();
    expect(fetcher).toHaveBeenCalledTimes(4);
    for(const [url,options] of fetcher.mock.calls){
      expect(url).toBe('/api/v1/macro');
      expect(options.cache).toBe('no-store');
    }
  }finally{await act(async()=>ui.root.unmount());}
});

test('visible polling and visibility recovery avoid overlapping requests and abort on timeout or unmount',async()=>{
  vi.useFakeTimers();
  const pending=deferred();
  const fetcher=vi.fn().mockResolvedValueOnce(response(first)).mockReturnValueOnce(pending.promise);
  const ui=await mount(fetcher);
  try{
    await act(async()=>vi.advanceTimersByTime(60000));
    expect(fetcher).toHaveBeenCalledTimes(2);
    await act(async()=>document.dispatchEvent(new Event('visibilitychange')));
    expect(fetcher).toHaveBeenCalledTimes(2);
    const signal=fetcher.mock.calls[1][1].signal as AbortSignal;
    await act(async()=>vi.advanceTimersByTime(15000));
    expect(signal.aborted).toBe(true);
    await act(async()=>pending.resolve(response(first)));
    expect(ui.el.querySelector('[role=alert]')).toBeTruthy();
  }finally{await act(async()=>ui.root.unmount());}
});

test('hidden pages do not poll; returning to visibility reads and unmount aborts the read',async()=>{
  vi.useFakeTimers();
  const pending=deferred();
  let hidden=true;
  vi.spyOn(document,'hidden','get').mockImplementation(()=>hidden);
  const fetcher=vi.fn().mockResolvedValueOnce(response(first)).mockReturnValueOnce(pending.promise);
  const ui=await mount(fetcher);
  try{
    await act(async()=>vi.advanceTimersByTime(60000));
    await act(async()=>document.dispatchEvent(new Event('visibilitychange')));
    expect(fetcher).toHaveBeenCalledTimes(1);
    hidden=false;
    await act(async()=>document.dispatchEvent(new Event('visibilitychange')));
    expect(fetcher).toHaveBeenCalledTimes(2);
    const signal=fetcher.mock.calls[1][1].signal as AbortSignal;
    await act(async()=>ui.root.unmount());
    expect(signal.aborted).toBe(true);
    await act(async()=>pending.resolve(response(next)));
    await act(async()=>vi.advanceTimersByTime(60000));
    expect(fetcher).toHaveBeenCalledTimes(2);
  }finally{
    if(ui.el.hasChildNodes()) await act(async()=>ui.root.unmount());
  }
});

test('first successful manual read after an initial failure reports the publication',async()=>{
  const fetcher=vi.fn().mockResolvedValueOnce(new Response('',{status:503}))
    .mockResolvedValueOnce(response(first)).mockResolvedValueOnce(response(first));
  const ui=await mount(fetcher);
  try{
    expect(ui.el.querySelector('[role=alert]')).toBeTruthy();
    await act(async()=>ui.click());
    expect(ui.feedback()).toContain('Latest publication loaded');
    await act(async()=>ui.click());
    expect(ui.feedback()).toContain('Waiting for collection');
  }finally{await act(async()=>ui.root.unmount());}
});

test('poll failure keeps the last snapshot visible until recovery',async()=>{
  const ui=await mount(vi.fn().mockResolvedValueOnce(response(first))
    .mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(response(next)));
  try{
    await act(async()=>ui.click());
    expect(ui.el.querySelector('[role=alert]')?.textContent).toContain('Connection lost');
    expect(ui.el.querySelector('[data-metric=vix]')?.textContent).toContain('20');
    expect(ui.el.querySelector('.mode.live')).toBeNull();
    await act(async()=>ui.click());
    expect(ui.el.querySelector('[role=alert]')).toBeNull();
    expect(ui.el.querySelector('.mode.live')).toBeTruthy();
  }finally{await act(async()=>ui.root.unmount());}
});

test('operational details identify affected metrics and the latest audit',async()=>{
  const data={...snapshot(first),health:{status:'degraded',metrics:{vix:{state:'review'}},
    audit:{checked_at:first,missing:12},backup:{checked_at:first,status:'failed'}}};
  const ui=await mount(vi.fn().mockResolvedValueOnce(new Response(JSON.stringify(data))));
  try{
    const panel=ui.el.querySelector('details.systemHealth')!;
    expect(panel.textContent).toContain('Pending verification');
    expect(panel.textContent).toContain('VIX');
    expect(panel.textContent).toContain('12');
    expect(panel.textContent).toContain('Restore check failed');
  }finally{await act(async()=>ui.root.unmount());}
});
