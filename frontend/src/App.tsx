import {useEffect, useRef, useState} from 'react';
import {Activity, ArrowUpRight, ChevronDown, CircleAlert, Clock3, Globe2, Landmark,
  Layers3, Radar, RefreshCw, ScanLine, X} from 'lucide-react';
import {packs, message, type Language} from './i18n';
import {load, type Name, type Reading, type Snapshot} from './snapshot';

const sections = [
  ['vol',Activity,['vix','ratio','pc','skew','vvix']],
  ['credit',Landmark,['rate10','spread','tips','hy','move']],
  ['equities',Layers3,['ivr','breadth','vrp']],
] as const;
const tickers:Record<Name,string>={
  vix:'VIX', ratio:'VIX / VIX3M', pc:'P/C · 10D', skew:'SKEW', vvix:'VVIX',
  rate10:'UST 10Y', spread:'10Y − 2Y',tips:'TIPS 10Y',hy:'HY OAS',move:'MOVE',
  ivr:'IVR · 30D',breadth:'> 50 DMA',vrp:'VIX − HV20',gex:'SPY · GEX',flip:'SPY · FLIP',
};

function dateLabel(raw:string|null,lang:Language){
  if (!raw) return '—';
  if (raw.length===10) return raw;
  return new Date(raw).toLocaleString(lang,{month:'short',day:'numeric',year:'numeric',
    hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'short'});
}

function formatted(key:Name,value:number|null,lang:Language){
  if (value===null) return '—';
  const sign=(key==='gex'||key==='vrp'||key==='spread') && value>0?'+':'';
  const digits=key==='gex'?4:key==='rate10'||key==='tips'||key==='ratio'?3:2;
  const num=Math.abs(value).toLocaleString(lang,{minimumFractionDigits:2, maximumFractionDigits:digits});
  const unit=['rate10','tips','ivr','breadth'].includes(key)?'%':
    key==='hy'||key==='spread'?' bp':key==='vrp'?' '+packs[lang].pts:key==='gex'?'B':'';
  return (value<0?'−':sign)+(key==='gex'||key==='flip'?'$':'')+num+unit;
}

function Tag({reading,lang}:{reading:Reading,lang:Language}){
  const label=message(lang,reading.regime) || packs[lang][reading.status];
  return <span className={'tag '+reading.status} title={label}>{label}</span>;
}

function ScopeGraphic(){
  return <svg className="scope" aria-hidden="true" viewBox="-150 -150 300 300">
    <defs>
      <pattern id="dots" width="9" height="9" patternUnits="userSpaceOnUse">
        <circle cx="2" cy="2" r=".8" fill="#7ee0bd" opacity=".36"/>
      </pattern>
      <linearGradient id="beam" x1="0" x2="1" y1="0" y2=".5">
        <stop stopColor="#39eab2" stopOpacity="0"/><stop offset="1" stopColor="#39eab2" stopOpacity=".54"/>
      </linearGradient>
    </defs>
    <circle r="142" fill="url(#dots)"/>
    <g fill="none" stroke="#7ccebb" strokeOpacity=".5" strokeWidth=".8">
      {[32,64,96,128].map(r=><circle key={r} r={r}/>)}
      <circle r="137" strokeWidth="4" strokeDasharray="1 5"/>
      {[0,45,90,135].map(a=><path key={a} transform={'rotate('+a+')'} d="M -143 0 H 143"/>)}
    </g>
    <path d="M0 0 L-4 -128 A128 128 0 0 1 102 -77Z" fill="url(#beam)"/>
    <path d="M0 0 L102 -77" stroke="#8bf6c8" strokeWidth="1.6"/>
    <circle r="4" fill="#9effd4"/>
  </svg>;
}

type Props={snapshot:Snapshot,lang:Language};
function Coverage({snapshot,lang}:Props){
  const t=packs[lang], p=snapshot.pool;
  const bars=[
    [t.ivCoverage,p.eligible,p.total],
    [t.brCoverage,p.breadth_count,p.total],
    [t.progress,p.max_days,p.max_days>=p.required_days ? 252 : p.required_days],
  ] as const;
  return <section className="coverage">
    <div className="coverTitle"><h2><ScanLine size={19}/>{t.pool}</h2><span>{p.name==='Custom'?t.custom:p.name||t.poolUnknown}</span></div>
    {bars.map(([title,n,d],i)=><div className="bar" key={title}>
      <div><span>{title}</span><strong>{d ? n+' / '+d+(i===2?' '+t.days:''):'—'}</strong></div>
      <progress value={Math.min(n,d)} max={d||1} aria-label={title}/>
    </div>)}
    <small>{p.session && <time>{dateLabel(p.session,lang)} · </time>}{t.coverageHint}</small>
    {snapshot.metrics.ivr.status==='unavailable' && snapshot.metrics.ivr.reason &&
      <small className="poolReason">{message(lang,snapshot.metrics.ivr.reason) || t.unverified}</small>}
  </section>;
}

function Detail({snapshot,lang,name,close}:Props & {name:Name,close:()=>void}){
  const t=packs[lang], m=snapshot.metrics[name];
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{ref.current?.showModal();},[]);
  return <dialog aria-labelledby="detail-title" ref={ref} onClose={close}
    onClick={e=>{if(e.target===ref.current) ref.current.close();}}>
    <article>
      <div className="detailHead">
        <b>{tickers[name]}</b>
        <button aria-label={t.close} onClick={()=>ref.current?.close()}><X size={19}/></button>
      </div>
      <h2 id="detail-title">{t[name]}</h2>
      <div className="detailValue"><strong>{formatted(name,m.value,lang)}</strong><Tag lang={lang} reading={m}/></div>
      <p>{t[(name+'Help') as `${Name}Help`]}</p>
      <dl>
        <dt>{t.source}</dt><dd>{(name==='breadth' && snapshot.pool.breadthSource) || m.source || '—'}</dd>
        <dt>{t.observed}</dt><dd>{dateLabel(m.observed_at,lang)}</dd>
        {m.rateAsOf && <><dt>{t.rateAsOf}</dt><dd>{dateLabel(m.rateAsOf,lang)}</dd></>}
        {(name==='ivr'||name==='breadth') && snapshot.pool.version &&
          <><dt>{t.revision}</dt><dd>{snapshot.pool.version}</dd></>}
        {m.change!==null && <><dt>Δ</dt><dd>{m.change>0?'+':''}{m.change.toLocaleString(lang)}</dd></>}
        {(m.reason||m.status!=='fresh')&&<><dt>{t.reason}</dt>
          <dd>{message(lang,m.reason) || (m.status==='stale'?t.stale:t.unverified)}</dd></>}
      </dl>
      {(name==='rate10'||name==='spread')&&snapshot.curve.length>0&&<>
        <h3>{t.curve}</h3>
        <div className="yields">{snapshot.curve.map(([tenor,value])=>
          <div key={tenor}><small>{tenor}</small><strong>{formatted('rate10',value,lang)}</strong></div>)}</div>
      </>}
    </article>
  </dialog>;
}

export function Dashboard({snapshot,lang}:Props){
  const [selected,select]=useState<Name|null>(null);
  const t=packs[lang], {gex,flip}=snapshot.metrics;
  return <>
    <div className="highlights">
      <section className="gamma">
        <ScopeGraphic/>
        <button className="net" data-metric="gex" onClick={()=>select('gex')}>
          <span>{t.gex} <ArrowUpRight size={16}/></span>
          <strong>{formatted('gex',gex.value,lang)}</strong>
          <Tag reading={gex} lang={lang}/>
        </button>
        <button className="flip" data-metric="flip" onClick={()=>select('flip')}>
          {t.flip} <strong>{formatted('flip',flip.value,lang)}</strong>
          {flip.status!=='fresh' && <Tag reading={flip} lang={lang}/>}<ArrowUpRight size={14}/>
        </button>
        <div className="gammaNote">
          {gex.spot!==null && gex.included>0 &&
            <div className="evidence">{t.spot} {formatted('flip',gex.spot,lang)} · {t.contracts} {gex.included.toLocaleString(lang)}</div>}
          {t.gammaNote}
          {gex.reason && <div>{message(lang,gex.reason) || t.unverified}</div>}
        </div>
      </section>
      <Coverage snapshot={snapshot} lang={lang}/>
    </div>
    <div className="sectionHead"><h2>{t.overview}</h2><small>{t.help}</small></div>
    <div className="groups">
      {sections.map(([title,Icon,keys])=><section className="group" key={title}>
        <h3><Icon size={19}/>{t[title]}</h3>
        {keys.map(key=>{
          const m=snapshot.metrics[key];
          return <button key={key} className="row" data-metric={key} onClick={()=>select(key)}>
            <span className="identity">{t[key]}<b>{tickers[key]}</b></span>
            <span className="figure"><strong>{formatted(key,m.value,lang)}</strong>
              <Tag reading={m} lang={lang}/></span>
            <ArrowUpRight className="arrow" size={15}/>
          </button>;
        })}
        {title==='equities' && <p className="note">{t.ivrHelp}</p>}
      </section>)}
    </div>
    <footer><Clock3 size={14}/>{t.legend}</footer>
    {selected&&<Detail name={selected} lang={lang} snapshot={snapshot} close={()=>select(null)}/>}
  </>;
}

function preferred():Language{
  try{
    const key=localStorage.getItem('radar.language');
    if(key&&Object.hasOwn(packs,key)) return key as Language;
  }catch{ /* Browser privacy mode can disable preferences. */ }
  return 'zh-CN';
}

export function App(){
  const [lang,setLang]=useState<Language>(preferred);
  const [snapshot,setSnapshot]=useState<Snapshot|null>(null);
  const [attempt,retry]=useState(0);
  const [busy,setBusy]=useState(true);
  const t=packs[lang];
  useEffect(()=>{
    document.documentElement.lang=lang;
    document.title=t.title+' · MacroRadar';
    try{localStorage.setItem('radar.language',lang);}catch{ /* Preference stays in memory. */ }
  },[lang,t]);
  useEffect(()=>{
    const ctl=new AbortController();
    let active=true;
    const timer=setTimeout(()=>ctl.abort(),15000);
    setBusy(true);
    load(ctl.signal).then(s=>{if(active)setSnapshot(s);})
      .catch(()=>{if(active)setSnapshot(null);})
      .finally(()=>{clearTimeout(timer);if(active)setBusy(false);});
    return ()=>{active=false;clearTimeout(timer);ctl.abort();};
  },[attempt]);
  useEffect(()=>{
    const refresh=()=>{if(!document.hidden)retry(n=>n+1);};
    const timer=setInterval(refresh,60000);
    document.addEventListener('visibilitychange',refresh);
    return ()=>{clearInterval(timer);document.removeEventListener('visibilitychange',refresh);};
  },[]);
  return <>
    <header><div className="wrap">
      <div className="brand"><Radar size={28} strokeWidth={2.2}/>MacroRadar</div>
      <label><Globe2 size={16}/>{t.self}<ChevronDown size={14}/>
        <select aria-label={t.language} value={lang} onChange={e=>setLang(e.target.value as Language)}>
          {Object.entries(packs).map(([code,p])=><option key={code} value={code}>{p.self}</option>)}
        </select>
      </label>
      <button className="refresh" data-refresh disabled={busy} onClick={()=>retry(n=>n+1)}>
        <RefreshCw size={15}/>{t.update}
      </button>
    </div></header>
    <main className="wrap" aria-busy={busy}>
      <div className="title">
        <h1>{t.title}</h1>
        {snapshot&&<><span className={'mode '+snapshot.mode}>{t[snapshot.mode]}</span>
          <small>{t.published} · {dateLabel(snapshot.timestamp,lang)}</small></>}
      </div>
      {snapshot?<Dashboard snapshot={snapshot} lang={lang}/>:
        busy?<div className="blank" role="status"><Radar/>{t.loading}</div>:
        <div className="blank" role="alert"><CircleAlert/>{t.loadingError}</div>}
    </main>
  </>;
}
