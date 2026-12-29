import {useEffect, useState} from 'react';
import {bands} from './health';
import {packs, type Language} from './i18n';
import {loadHistory, type History, type HistoryRow, type Name} from './snapshot';

type Format = (name:Name, value:number|null, lang:Language, compact?:boolean)=>string;
type Props = {name:Name; lang:Language; format:Format};

export function HealthReference({name,lang,format}:Props) {
  const t=packs[lang];
  const ranges=bands[name];
  return <div className="metricReference">
    <h3>{t.healthReference}</h3>
    {ranges && <>
      <p>{t.healthBandsBasis}</p>
      <ul>{ranges.map(({health,min,max,includeMax,excludeMin},index)=>{
        const edge=(n:number)=>format(name,n,lang,true);
        const lower=min===undefined?'':(excludeMin?'> ':'≥ ')+edge(min);
        const upper=max===undefined?'':(includeMax?'≤ ':'< ')+edge(max);
        return <li key={index}>
          <span className={'referenceLabel health-'+health}>{t[`health_${health}`]}</span>
          <span>{min===max && min!==undefined ? '= '+edge(min) : [lower,upper].filter(Boolean).join(' · ')}</span>
        </li>;
      })}</ul>
    </>}
    {name==='rate10' && <p>{t.healthRateContext}</p>}
    {name==='flip' && <p>{t.healthFlipContext}</p>}
    {name==='ratio' && <p>{t.healthRatioContext}</p>}
    {name==='gex' && <p>{t.healthGexContext}</p>}
    {name==='erp' && <p>{t.healthErpContext}</p>}
    {name==='nfci' && <p>{t.healthNfciContext}</p>}
    {name==='ffr' && <p>{t.healthFfrContext}</p>}
    {name==='fedbal' && <p>{t.healthFedbalContext}</p>}
    {name==='dxy' && <p>{t.healthDxyContext}</p>}
    {name==='cape' && <p>{t.healthCapeContext}</p>}
    {name==='sahm' && <p>{t.healthSahmContext}</p>}
    {name==='igoas' && <p>{t.healthIgoasContext}</p>}
  </div>;
}

type Days = 30|90|365;
type Result = {days:Days; history:History|null};

export function MetricHistory({name,lang,format,mode}:Props & {mode:'demo'|'live'|'offline'}) {
  const t=packs[lang];
  const [days,setDays]=useState<Days>(30);
  const [result,setResult]=useState<Result>();
  useEffect(()=>{
    if(mode==='demo') return;
    const controller=new AbortController();
    loadHistory(name,days,controller.signal)
      .then(history=>{if(!controller.signal.aborted) setResult({days,history});})
      .catch(()=>{if(!controller.signal.aborted) setResult({days,history:null});});
    return ()=>controller.abort();
  },[name,days,mode]);

  const history=result?.days===days ? result.history : undefined;
  const observed=history?.rows.filter(row=>row.quality==='close').map(row=>row.value) ?? [];
  return <section className="metricHistory" aria-labelledby="metric-history-title">
    <div className="historyHeading">
      <h3 id="metric-history-title">{t.historyTitle}</h3>
      {mode!=='demo' && <select aria-label={t.historyPeriod} value={days}
        onChange={event=>{setResult(undefined);setDays(Number(event.target.value) as Days);}}>
        {([30,90,365] as const).map(n=><option key={n} value={n}>{t.historyDays.replace('{days}',String(n))}</option>)}
      </select>}
    </div>
    {(name==='gex' || name==='flip') && <p>{t.historySpyScope}</p>}
    {mode==='demo' ? <p>{t.historyDemo}</p> :
      history===undefined ? <p role="status">{t.historyLoading}</p> :
      history===null ? <p role="status">{t.historyError}</p> : <>
        <p>{t.historyCoverage.replace('{count}',String(history.rows.length)).replace('{total}',String(history.sessions.length))}</p>
        {name==='rate10' && observed.length>0 && <p>{t.historyRange} {format(name,Math.min(...observed),lang)} – {format(name,Math.max(...observed),lang)}</p>}
        {history.rows.length ? <HistoryChart key={days} history={history} name={name} lang={lang} format={format}/> : <p>{t.historyEmpty}</p>}
      </>}
  </section>;
}

function HistoryChart({history,name,lang,format}:Props & {history:History}) {
  const t=packs[lang];
  const sessions=history.sessions;
  const byDate=new Map<string,HistoryRow>(history.rows.map(row=>[row.session,row]));
  const points=sessions.map(day=>byDate.get(day));
  const [active,setActive]=useState<number|null>(null);
  const selected=active ?? sessions.indexOf(history.rows[0].session);
  const row=points[selected];
  const min=Math.min(...history.rows.map(point=>point.value));
  const max=Math.max(...history.rows.map(point=>point.value));
  const inset=8;
  const height=154;
  const width=480;
  const x=(i:number)=>inset+(width-2*inset)*i/Math.max(1,sessions.length-1);
  const y=(value:number)=>max===min ? height/2 : inset+(height-2*inset)*(max-value)/(max-min);
  const line=points.map((point,i)=>point ? `${points[i-1]?'L':'M'}${x(i)},${y(point.value)}` : '').join(' ');
  const date=(session:string)=>new Intl.DateTimeFormat(lang,{month:'short',day:'numeric',timeZone:'UTC'})
    .format(new Date(session));
  return <div className="historyChart">
    <div className="historyReading">
      <span>{sessions[selected]}</span>
      <strong>{row ? format(name,row.value,lang) : t.unavailable}</strong>
      {row?.quality==='revised' && <small>{t.historyRevised}</small>}
      {row && (row.quality==='estimated'||row.quality==='estimated_limited') && <small>{t.historyEstimate}
        {row.quality==='estimated_limited' && ' · '+t.limitedCoverage}</small>}
    </div>
    <div className="historyPlot">
      <div className="historyAxis" aria-hidden="true">
        {(min===max ? [max] : [max,(max+min)/2,min]).map(value=>
          <span key={value}>{format(name,value,lang,true)}</span>)}
      </div>
      <div className="historyGraph" onPointerMove={event=>{
        const rect=event.currentTarget.getBoundingClientRect();
        const position=((event.clientX-rect.left)/rect.width*width-inset)/(width-2*inset);
        setActive(Math.round(Math.max(0,Math.min(1,position))*(sessions.length-1)));
      }} onPointerLeave={()=>setActive(null)}>
        <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
          {[inset,height/2,height-inset].map(at=><line className="chartGrid" key={at} x1={0} x2={width} y1={at} y2={at}/>)}
          <path className="chartLine" d={line}/>
          {points.map((point,i)=>point && (point.quality!=='close' || (!points[i-1] && !points[i+1])) &&
            <circle key={point.session} className={point.quality==='close'||point.quality==='release'?'chartPoint':'chartEstimate'}
              cx={x(i)} cy={y(point.value)} r={3}/>)}
          <line className="chartCursor" x1={x(selected)} x2={x(selected)} y1={inset} y2={height-inset}/>
          {row && <circle className={row.quality==='close'||row.quality==='release'?'chartPoint':'chartEstimate'}
            cx={x(selected)} cy={y(row.value)} r={4}/>}
        </svg>
        <input className="chartKeyboard" type="range" min={0} max={sessions.length-1} value={selected}
          aria-label={t.historyTitle} aria-valuetext={`${sessions[selected]} · ${row?format(name,row.value,lang):t.unavailable}`}
          onChange={event=>setActive(Number(event.target.value))}/>
        <div className="historyDates" aria-hidden="true"><span>{date(sessions[0])}</span>
          <span>{date(sessions[sessions.length-1])}</span></div>
      </div>
    </div>
  </div>;
}
