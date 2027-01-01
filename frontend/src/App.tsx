import {useCallback, useEffect, useRef, useState} from 'react';
import {Activity, ArrowUpRight, BriefcaseBusiness, CalendarDays, ChevronDown, CircleAlert, Clock3,
  Flame, Gauge, Globe2, Landmark, Layers3, Radar, RefreshCw, Scale, ScanLine, X} from 'lucide-react';
import {packs, message, type Language} from './i18n';
import {bandHealth, type Health} from './health';
import {HealthReference, MetricHistory} from './MetricReference';
import {collectionSchedule} from './metricSchedule';
import {load, names, type Name, type Reading, type Snapshot} from './snapshot';

const sections = [
  ['vol',Activity,['vix','vix3m','ratio','pc','skew','vvix']],
  ['credit',Landmark,['rate10','spread','tips','hy','move']],
  ['equities',Layers3,['ivr','breadth','hv20','vrp']],
  ['macroInflation',Flame,['be10','be5y5y','cpi','corecpi','pce','corepce']],
  ['macroCredit',Landmark,['igoas','nfci']],
  ['crossAsset',Globe2,['dxy','wti','gold','copper']],
  ['macroLabor',BriefcaseBusiness,['sahm','unrate','claims','nfp','ip','sent']],
  ['macroPolicy',Gauge,['ffr','fedbal','rrp']],
  ['macroValuation',Scale,['cape','erp']],
] as const;
const tickers:Record<Name,string>={
  vix:'VIX', vix3m:'VIX3M', hv20:'SPY · HV20', ratio:'VIX / VIX3M', pc:'P/C · 10D', skew:'SKEW', vvix:'VVIX',
  rate10:'UST 10Y', spread:'10Y − 2Y',tips:'TIPS 10Y',hy:'HY OAS',move:'MOVE',
  ivr:'IVR · 30D',breadth:'> 50 DMA',vrp:'VIX − HV20',gex:'SPY · GEX',flip:'SPY · FLIP',
  be10:'T10YIE',be5y5y:'T5YIFR',igoas:'IG OAS',nfci:'NFCI',
  dxy:'DXY',wti:'WTI',gold:'GOLD',copper:'COPPER',
  sahm:'SAHM',unrate:'UNRATE',claims:'ICSA',ffr:'DFF',fedbal:'WALCL',rrp:'RRP',nfp:'PAYEMS',
  cpi:'CPI',corecpi:'CORE CPI',pce:'PCE',corepce:'CORE PCE',ip:'INDPRO',sent:'UMCSENT',cape:'CAPE',erp:'ERP',
};
const healthKeys={good:'health_good',caution:'health_caution',risk:'health_risk'} as const;
const healthOrder:Health[]=['good','caution','risk'];

function dateLabel(raw:string|null,lang:Language){
  if (!raw) return '—';
  if (raw.length===10) return raw;
  return new Date(raw).toLocaleString(lang,{month:'short',day:'numeric',year:'numeric',
    hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'short'});
}

function referenceNow(snapshot:Snapshot){
  return snapshot.mode==='demo' && snapshot.timestamp?new Date(snapshot.timestamp):new Date();
}

function calendarDayDiff(from:Date,to:Date){
  const start=(day:Date)=>new Date(day.getFullYear(),day.getMonth(),day.getDate()).getTime();
  return Math.round((start(to)-start(from))/86400000);
}

const percentKeys=new Set<Name>(['rate10','tips','ivr','breadth','hv20',
  'be10','be5y5y','unrate','ffr','cpi','corecpi','pce','corepce','ip']);
const bpKeys=new Set<Name>(['hy','spread','igoas']);
const dollarKeys=new Set<Name>(['gex','flip','wti','gold','copper','fedbal','rrp']);
const digitsByKey:Partial<Record<Name,number>>={
  gex:4,rate10:3,tips:3,ratio:3,claims:1,nfp:0,fedbal:3,rrp:2,cape:1,
  unrate:1,ip:1,sent:1,igoas:1,
};
function formatted(key:Name,value:number|null,lang:Language,compact=false){
  if (value===null) return '—';
  const sign=(key==='gex'||key==='vrp'||key==='spread') && value>0?'+':'';
  const digits=digitsByKey[key]??2;
  const num=Math.abs(value).toLocaleString(lang,{minimumFractionDigits:compact?0:Math.min(2,digits),
    maximumFractionDigits:digits});
  let unit='';
  if (percentKeys.has(key)) unit='%';
  else if (bpKeys.has(key)) unit=' bp';
  else if (key==='vrp') unit=' '+packs[lang].pts;
  else if (key==='erp') unit=' pp';
  else if (key==='gex') unit='B';
  else if (key==='fedbal') unit='T';
  else if (key==='rrp') unit='B';
  else if (key==='claims'||key==='nfp') unit='K';
  else if (key==='cape') unit='×';
  else if (key==='sahm') unit=' pp';
  const prefix=dollarKeys.has(key)?'$':'';
  return (value<0?'−':sign)+prefix+num+unit;
}

function Tag({name,reading,lang}:{name:Name,reading:Reading,lang:Language}){
  const t=packs[lang];
  const uncertain=reading.coverageLimited || (reading.quoteTimeUnknown && !reading.regime);
  const model=reading.modelRegime ? message(lang,reading.modelRegime) : null;
  const health=bandHealth(name,reading);
  const regime=reading.status==='fresh' && !uncertain
    ? message(lang,name==='spread' && health==='caution' ? 'curveFlat' : reading.regime) : null;
  const estimated=reading.quality==='estimated' || uncertain || reading.quoteTimeUnknown;
  const label=model ? t.modelEstimate+' · '+model : regime || (health ? t[healthKeys[health]] : null);
  const healthText=health ? t.healthTitle+': '+t[healthKeys[health]] : '';
  const timing=reading.status==='fresh' && (!reading.observed_at || reading.quoteTimeUnknown)
    ? t.timeUnknown : t[reading.status];
  return <span className="metricTags">
    {reading.reason==='history_close' && <span className="tag">{t.history_close}</span>}
    {label && <span className={'tag'+(health?' health-'+health:'')} data-health={health??undefined}
      aria-label={health ? label+' · '+healthText : undefined}
      title={healthText || label}>{label}</span>}
    {estimated && !model && reading.status!=='reference' && <span className="tag">{t.estimated}</span>}
    <span className="tag timing" data-status={reading.status} title={t.timeliness+' · '+timing}>
      <Clock3 size={12} aria-hidden="true"/>{timing}
    </span>
  </span>;
}

function GammaEvidence({reading:m,lang,detail=false}:{reading:Reading,lang:Language,detail?:boolean}){
  const t=packs[lang];
  const atm=m.atmKnown!==undefined && m.atmTotal!==undefined && m.atmUsable!==undefined;
  const counts=(n:number)=>n.toLocaleString(lang);
  return <>
    {atm && <div>{t.atmCoverage} {counts(m.atmUsable!)} / {counts(m.atmKnown!)} / {counts(m.atmTotal!)}</div>}
    {m.coverageLimited && <div>{t.limitedCoverage}</div>}
    {m.quoteTimeUnknown && <div>{t.unknownQuoteTime}</div>}
    {!!m.oiEmptyExpiries?.length && <div>{t.emptyExpiries} {m.oiEmptyExpiries.join(', ')}</div>}
    {(detail || m.status==='reference') && m.sourceAsOf && <div>{t.underlyingDate} {dateLabel(m.sourceAsOf,lang)}</div>}
    {detail && !!m.atmByExpiry?.length && <div>
      <h3>{t.atmByExpiry}</h3>
      {m.atmByExpiry.map(e=><div key={e.expiry}>{e.expiry} · {counts(e.usable)} / {counts(e.known)} / {counts(e.total)}</div>)}
    </div>}
    {detail && !!m.crossings?.length && <div>
      <h3>{t.crossings}</h3>
      {m.crossings.map((c,i)=><div key={i}>{formatted('flip',c.price,lang)} · {c.direction==='neg_to_pos'?t.negToPos:t.posToNeg}</div>)}
    </div>}
  </>;
}

function GexDiagnostics({reading,lang}:{reading:Reading,lang:Language}){
  const a=reading.analysis, t=packs[lang];
  if(!a) return null;
  const buckets=[
    [t.sameDay,a.buckets.same_day],[t.days1to7,a.buckets.days_1_7],
    [t.days8to45,a.buckets.days_8_45],[t.excludingSameDay,a.buckets.excluding_same_day],
  ] as const;
  const scenarios=[
    [t.basePosition,a.scenarios.base],[t.reversePosition,a.scenarios.reverse],
    [t.longBoth,a.scenarios.long_both],[t.shortBoth,a.scenarios.short_both],
  ] as const;
  return <section className="gexAnalysis">
    <h3>{t.expiryAnalysis}</h3>
    <p>{t.expiryBasis}</p>
    <dl>{buckets.map(([label,b])=><div key={label}>
      <dt>{label}</dt><dd>{formatted('gex',b.value,lang)} · {b.included.toLocaleString(lang)} {t.sides}</dd>
    </div>)}</dl>
    <h3>{t.hypotheticalPositions}</h3>
    <p>{t.scenarioBasis}</p>
    <dl>{scenarios.map(([label,value])=><div key={label}>
      <dt>{label}</dt><dd>{formatted('gex',value,lang)}</dd>
    </div>)}</dl>
  </section>;
}

function GexResearch({snapshot,lang}:{snapshot:Snapshot,lang:Language}){
  const t=packs[lang], reading=snapshot.metrics.gex, a=reading.american, study=snapshot.study;
  const number=(n:number)=>n.toLocaleString(lang);
  const percent=(n:number|null)=>n===null?'—':n.toLocaleString(lang,{maximumFractionDigits:2})+'%';
  const reasons=(values:Record<string,number>)=>Object.entries(values).map(([key,n])=>
    <div key={key}>{message(lang,'reason_'+key) || key.replaceAll('_',' ')} · {number(n)}</div>);
  const comparisonStatus={no_calendar:t.noCalendar,invalid_calendar:t.invalidCalendar,
    no_matches:t.noMatches,unavailable:t.unavailable};
  return <>
    {a && <section className="gexAnalysis">
      <h3>{t.americanComparison}</h3>
      {a.status==='available' ? <>
        <p>{t.matchedSample} · {number(a.matched)} / {number(a.total)}</p>
        <p>{t.matchedOnly}</p>
        {(reading.quality==='estimated' || reading.quoteTimeUnknown || reading.coverageLimited) && <p>{t.estimated}</p>}
        <dl>
          <div><dt>Black-76</dt><dd>{formatted('gex',a.black76,lang)}</dd></div>
          <div><dt>{t.americanModel}</dt><dd>{formatted('gex',a.american,lang)}</dd></div>
          <div><dt>{t.modelDifference}</dt><dd>{formatted('gex',a.difference,lang)}</dd></div>
        </dl>
      </> : <p>{comparisonStatus[a.status]}</p>}
      {a.source && <p>{t.source} · {a.source}</p>}
      {!!Object.keys(a.excluded).length && <div className="researchReasons"><p>{t.exclusions}</p>{reasons(a.excluded)}</div>}
    </section>}
    <section className="gexAnalysis">
      <h3>{t.prospectiveStudy}</h3>
      <p>{t.studyBasis}</p>
      <p>{t.studyObservations} · {number(study?.observations??0)}</p>
      {!study?.groups.length && <p>{t.noStudyGroups}</p>}
      {study?.groups.map((g,i)=><div className="studyGroup" key={g.source+'-'+g.method+'-'+i}>
        <strong>{g.source} · {g.method}</strong>
        <dl>
          <div><dt>{t.positivePairs}</dt><dd>{number(g.positive)} / 30 · {percent(g.positive_median_pct)}</dd></div>
          <div><dt>{t.negativePairs}</dt><dd>{number(g.negative)} / 30 · {percent(g.negative_median_pct)}</dd></div>
          <div><dt>{t.missingOutcomes}</dt><dd>{number(g.missing)}</dd></div>
        </dl>
      </div>)}
      {study && !!Object.keys(study.excluded).length && <div className="researchReasons"><p>{t.exclusions}</p>{reasons(study.excluded)}</div>}
    </section>
  </>;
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

function EconomicCalendar({snapshot,lang}:Props){
  const t=packs[lang];
  const now=referenceNow(snapshot);
  const at=(value:string|null|undefined)=>{
    const parsed=value?Date.parse(value):NaN;
    return Number.isFinite(parsed)?parsed:Number.POSITIVE_INFINITY;
  };
  const rows=names.map(key=>({key,reading:snapshot.metrics[key]}))
    .filter(({reading})=>!!reading.nextReleaseAt||!!reading.referencePeriod)
    .sort((a,b)=>at(a.reading.nextReleaseAt)-at(b.reading.nextReleaseAt));
  if(!rows.length) return null;
  return <section className="calendar">
    <div className="sectionHead"><h2><CalendarDays size={19}/>{t.economicCalendar}</h2><small>{t.calendarHint}</small></div>
    <div className="calendarScroll"><table>
      <thead><tr><th>{t.calendarIndicator}</th><th>{t.calendarLastRelease}</th>
        <th>{t.calendarActual}</th><th>{t.calendarNextRelease}</th></tr></thead>
      <tbody>{rows.map(({key,reading})=><tr key={key}>
        <th scope="row">{t[key]}<b>{tickers[key]}</b></th>
        <td>{dateLabel(reading.observed_at,lang)}</td>
        <td>{formatted(key,reading.value,lang)}
          {reading.status!=='fresh' && <small className="calendarStatus">{t[reading.status]}</small>}</td>
        <td>{reading.nextReleaseAt?dateLabel(reading.nextReleaseAt,lang):'—'}
          {!!reading.nextReleaseAt && Date.parse(reading.nextReleaseAt)<=now.getTime() &&
            <small className="calendarStatus caution">{t.releaseDue}</small>}</td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}

function Detail({snapshot,lang,name,close}:Props & {name:Name,close:()=>void}){
  const t=packs[lang], m=snapshot.metrics[name];
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{ref.current?.showModal();},[]);
  const now=referenceNow(snapshot);
  const releaseAt=m.nextReleaseAt?new Date(m.nextReleaseAt):null;
  const releaseDays=releaseAt && Number.isFinite(releaseAt.getTime())
    ? calendarDayDiff(now,releaseAt) : null;
  const releaseDue=releaseAt!==null && Number.isFinite(releaseAt.getTime()) && releaseAt.getTime()<=now.getTime();
  const releaseRelative=releaseDays===null?null:
    releaseDue?t.releaseDue:
    releaseDays>0?t.nextReleaseIn.replace('{days}',String(releaseDays)):t.releaseToday;
  return <dialog aria-labelledby="detail-title" ref={ref} onClose={close}
    onClick={e=>{if(e.target===ref.current) ref.current.close();}}>
    <article>
      <div className="detailHead">
        <b>{tickers[name]}</b>
        <button aria-label={t.close} onClick={()=>ref.current?.close()}><X size={19}/></button>
      </div>
      <h2 id="detail-title">{t[name]}</h2>
      <div className="detailValue"><strong>{formatted(name,m.value,lang)}</strong><Tag name={name} lang={lang} reading={m}/></div>
      <p>{t[(name+'Help') as `${Name}Help`]}</p>
      <dl className="detailSchedule">
        <dt>{t.collectionFrequency}</dt><dd>{t[collectionSchedule[name]]}</dd>
      </dl>
      <MetricHistory name={name} lang={lang} format={formatted} mode={snapshot.mode}/>
      <HealthReference name={name} lang={lang} format={formatted}/>
      {name==='gex' && <GexDiagnostics reading={m} lang={lang}/>}
      {name==='gex' && <GexResearch snapshot={snapshot} lang={lang}/>}
      {(name==='gex'||name==='flip') && <div className="gammaEvidence"><GammaEvidence reading={m} lang={lang} detail/></div>}
      {(m.forwardFallbackCount??0)>0 && <p>{message(lang,'forward_fallback')} ({m.forwardFallbackCount})</p>}
      <dl>
        <dt>{t.source}</dt><dd>{(name==='breadth' && snapshot.pool.breadthSource) || m.source || '—'}</dd>
        <dt>{t.observed}</dt><dd>{m.quality==='estimated' && !m.observed_at ? t.unknown : dateLabel(m.observed_at,lang)}</dd>
        {m.referencePeriod && <><dt>{t.referencePeriod}</dt><dd>{dateLabel(m.referencePeriod,lang)}</dd></>}
        {m.nextReleaseAt && <><dt>{t.nextRelease}</dt>
          <dd>{dateLabel(m.nextReleaseAt,lang)}{releaseRelative?' · '+releaseRelative:''}</dd></>}
        {m.calendarVersion && <><dt>{t.releaseCalendarVersion}</dt><dd>{m.calendarVersion}</dd></>}
        {m.quality==='estimated' && <>
          <dt>{t.retrieved}</dt><dd>{dateLabel(m.fetchedAt??null,lang)}</dd>
          <dt>{t.oiCoverage}</dt><dd>{(m.oiKnown??0).toLocaleString(lang)} / {(m.oiTotal??0).toLocaleString(lang)}</dd>
        </>}
        {m.rateAsOf && <><dt>{t.rateAsOf}</dt><dd>{dateLabel(m.rateAsOf,lang)}</dd></>}
        {(name==='ivr'||name==='breadth') && snapshot.pool.version &&
          <><dt>{t.revision}</dt><dd>{snapshot.pool.version}</dd></>}
        {m.change!==null && <><dt>Δ</dt><dd>{m.change>0?'+':''}{m.change.toLocaleString(lang)}</dd></>}
        {name==='dxy' && m.momentum50d!==null && <><dt>{t.momentum50d}</dt>
          <dd>{m.momentum50d>0?'+':''}{m.momentum50d.toLocaleString(lang)}%</dd></>}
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

function Collection({snapshot,lang}:Props){
  const t=packs[lang], c=snapshot.collector;
  const counts={fresh:0,reference:0,stale:0,unavailable:0};
  let estimates=0;
  for(const m of Object.values(snapshot.metrics)){
    counts[m.status]++;
    if(m.status==='fresh' && (m.quality==='estimated'||m.coverageLimited||m.quoteTimeUnknown)) estimates++;
  }
  return <div className="collection" role="status">
    {snapshot.mode==='live' ? <>
      <strong className={c.status==='stopped'||c.status==='unknown'?'caution':''}>{t[`collector_${c.status}`]}</strong>
      <span>{t.lastCompleted} · {dateLabel(c.lastCompletedAt,lang)}</span>
      {c.overdue && <strong className="caution">{t.overdue}</strong>}
    </> : <strong>{t[snapshot.mode]}</strong>}
    <span>{t.timeliness} · {t.fresh} {counts.fresh}{estimates>0 && ` (${t.includesEstimate} ${estimates})`}</span>
    {counts.reference>0 && <span>{t.reference} {counts.reference}</span>}
    <span>{t.stale} {counts.stale}</span>
    <span>{t.unavailable} {counts.unavailable}</span>
    {counts.stale>0 && <strong className="caution">{t.staleWarning}</strong>}
  </div>;
}

function SystemHealth({snapshot,lang}:Props){
  const h=snapshot.health, t=packs[lang], c=snapshot.collector;
  if(!h) return null;
  const issues=h.issues||h.backupFailed||(snapshot.mode==='live'&&(c.overdue||c.status==='stopped'||c.status==='unknown'));
  const labels={review:t.quality_review,missing:t.dataMissing,waiting:t.dataWaiting,limited:t.dataLimited};
  return <details className="systemHealth">
    <summary className={issues?'caution':''}>{t.systemHealth} · {issues?t.systemIssue:t.systemOk}</summary>
    {Object.entries(labels).map(([state,label])=>{
      const keys=names.filter(key=>h.states[key]===state);
      return keys.length>0 && <p key={state}><b>{label} · {keys.length}</b> {keys.map(key=>{
        const source=snapshot.metrics[key].source;
        return source&&(state==='missing'||state==='review')?tickers[key]+' ('+source+')':tickers[key];
      }).join(', ')}</p>;
    })}
    {h.auditAt&&<p>{t.auditGaps} · {h.gaps} · {dateLabel(h.auditAt,lang)}</p>}
    {h.backupAt&&<p>{t.backupCheck} · {h.backupFailed?t.backupFailed:t.systemOk} · {dateLabel(h.backupAt,lang)}</p>}
  </details>;
}

export function Dashboard({snapshot,lang}:Props){
  const [selected,select]=useState<Name|null>(null);
  const t=packs[lang], {gex,flip}=snapshot.metrics;
  return <>
    <Collection snapshot={snapshot} lang={lang}/>
    <SystemHealth snapshot={snapshot} lang={lang}/>
    <div className="highlights">
      <section className="gamma">
        <ScopeGraphic/>
        <button className="net" data-metric="gex" onClick={()=>select('gex')}>
          <span>{t.gex} <ArrowUpRight size={16}/></span>
          <strong>{formatted('gex',gex.value,lang)}</strong>
          <Tag name="gex" reading={gex} lang={lang}/>
        </button>
        <button className="flip" data-metric="flip" onClick={()=>select('flip')}>
          {t.flip} <strong>{formatted('flip',flip.value,lang)}</strong>
          <Tag name="flip" reading={flip} lang={lang}/><ArrowUpRight size={14}/>
        </button>
        <div className="gammaNote">
          {gex.spot!==null && gex.included>0 &&
            <div className="evidence">{t.spot} {formatted('flip',gex.spot,lang)} · {t.contracts} {gex.included.toLocaleString(lang)}</div>}
          {gex.quality==='estimated' ? <>
            <div>{t.oiCoverage} {(gex.oiKnown??0).toLocaleString(lang)} / {(gex.oiTotal??0).toLocaleString(lang)}</div>
            <div>{t.retrieved} {dateLabel(gex.fetchedAt??null,lang)}</div>
          </> : t.gammaNote}
          <GammaEvidence reading={gex} lang={lang}/>
          {flip.value===null && flip.reason && <div>{message(lang,flip.reason) || t.unverified}</div>}
          {(gex.forwardFallbackCount??0)>0 && <div>{message(lang,'forward_fallback')} ({gex.forwardFallbackCount})</div>}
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
              <Tag name={key} reading={m} lang={lang}/></span>
            <ArrowUpRight className="arrow" size={15}/>
          </button>;
        })}
        {title==='equities' && <p className="note">{t.ivrHelp}</p>}
      </section>)}
    </div>
    <EconomicCalendar snapshot={snapshot} lang={lang}/>
    <footer><Clock3 size={14}/>{t.legend}
      <span className="healthLegend">
        <b>{t.healthTitle}</b>
        {healthOrder.map(health=><span key={health}>
          <i className={'healthDot '+health} aria-hidden="true"/>{t[healthKeys[health]]}
        </span>)}
      </span>
    </footer>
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
  const [disconnected,setDisconnected]=useState(false);
  const [busy,setBusy]=useState(true);
  const [feedback,setFeedback]=useState<'refreshing'|'updated'|'unchanged'|'failed'|null>(null);
  const request=useRef<{controller:AbortController; timer:ReturnType<typeof setTimeout>}|null>(null);
  const lastPublished=useRef<string|null>(null);
  const t=packs[lang];
  useEffect(()=>{
    document.documentElement.lang=lang;
    document.title=t.title+' · MacroRadar';
    try{localStorage.setItem('radar.language',lang);}catch{ /* Preference stays in memory. */ }
  },[lang,t]);
  const refresh=useCallback((manual=false)=>{
    // Polls and visibility changes share the same in-flight read.
    if(request.current) return;
    const controller=new AbortController();
    let timeout!:()=>void;
    const expired=new Promise<never>((_,reject)=>{timeout=()=>reject(new Error('Request timed out'));});
    const timer=setTimeout(()=>{controller.abort();timeout();},15000);
    const current={controller,timer};
    request.current=current;
    setBusy(true);
    setFeedback(manual?'refreshing':null);
    Promise.race([load(controller.signal),expired]).then(s=>{
      if(request.current!==current) return;
      const previous=lastPublished.current;
      const newer=!!s.timestamp && (!previous || Date.parse(s.timestamp)>Date.parse(previous));
      lastPublished.current=s.timestamp;
      setDisconnected(false);
      setSnapshot(s);
      if(manual) setFeedback(newer?'updated':'unchanged');
    }).catch(()=>{
      if(request.current!==current) return;
      setDisconnected(true);
      setSnapshot(previous=>previous?.mode==='demo'?null:previous);
      if(manual) setFeedback('failed');
    }).finally(()=>{
      clearTimeout(timer);
      if(request.current===current){request.current=null;setBusy(false);}
    });
  },[]);
  useEffect(()=>{
    refresh();
    const onVisible=()=>{if(!document.hidden)refresh();};
    const timer=setInterval(onVisible,60000);
    document.addEventListener('visibilitychange',onVisible);
    return ()=>{
      clearInterval(timer);document.removeEventListener('visibilitychange',onVisible);
      const current=request.current;
      request.current=null;
      if(current){clearTimeout(current.timer);current.controller.abort();}
    };
  },[refresh]);
  const visibleSnapshot:Snapshot|null=snapshot&&disconnected?{
    ...snapshot,mode:'offline',health:undefined,curve:[],
    metrics:Object.fromEntries(names.map(key=>{
      const m=snapshot.metrics[key];
      return [key,m.value===null?m:{...m,status:'stale',regime:null,modelRegime:null,reason:'disconnected'}];
    })) as Snapshot['metrics'],
  }:snapshot;
  return <>
    <header><div className="wrap">
      <div className="brand"><Radar size={28} strokeWidth={2.2}/>MacroRadar</div>
      <label><Globe2 size={16}/>{t.self}<ChevronDown size={14}/>
        <select aria-label={t.language} value={lang} onChange={e=>setLang(e.target.value as Language)}>
          {Object.entries(packs).map(([code,p])=><option key={code} value={code}>{p.self}</option>)}
        </select>
      </label>
      <button className="refresh" data-refresh disabled={busy} onClick={()=>refresh(true)}>
        <RefreshCw size={15}/>{t.update}
      </button>
    </div></header>
    <main className="wrap" aria-busy={busy}>
      <div className="title">
        <h1>{t.title}</h1>
        {snapshot&&<><span className={'mode '+(disconnected?'stale':snapshot.mode)}>{disconnected?t.offline:t[snapshot.mode]}</span>
          <small>{t.published} · {dateLabel(snapshot.timestamp,lang)}</small></>}
      </div>
      {snapshot&&disconnected&&<p role="alert" className="disconnectWarning">{t.disconnected}</p>}
      {feedback&&<p className="refreshStatus" data-refresh-status role="status">
        {t[('refresh_'+feedback) as 'refresh_refreshing'|'refresh_updated'|'refresh_unchanged'|'refresh_failed']}
      </p>}
      {visibleSnapshot?<Dashboard snapshot={visibleSnapshot} lang={lang}/>:
        busy?<div className="blank" role="status"><Radar/>{t.loading}</div>:
        <div className="blank" role="alert"><CircleAlert/>{t.loadingError}</div>}
    </main>
  </>;
}
