import {useEffect, useState} from 'react';
import {bands} from './health';
import {packs, type Language} from './i18n';
import {historyFrequency} from './metricSchedule';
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
  const frequency=historyFrequency(name);
  const [days,setDays]=useState<Days>(()=>frequency==='monthly'?365:frequency==='weekly'?90:30);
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
        <p>{(frequency==='daily'?t.historyCoverage:t.historyReleaseCoverage)
          .replace('{count}',String(history.rows.length)).replace('{total}',String(history.sessions.length))}</p>
        {name==='rate10' && observed.length>0 && <p>{t.historyRange} {format(name,Math.min(...observed),lang)} – {format(name,Math.max(...observed),lang)}</p>}
        {history.rows.length ? <HistoryChart key={days} history={history} name={name} lang={lang} format={format}/> : <p>{t.historyEmpty}</p>}
      </>}
  </section>;
}

function HistoryChart({history,name,lang,format}:Props & {history:History}) {
  const t=packs[lang];
  const frequency=historyFrequency(name);
  const releaseHistory=frequency!=='daily';
  const sessions=history.sessions;
  const byDate=new Map<string,HistoryRow>(history.rows.map(row=>[row.session,row]));
  // The time scale includes gaps, while release charts step only through published observations.
  const dates=releaseHistory?sessions.filter(day=>byDate.has(day)):sessions;
  const points=dates.map(day=>byDate.get(day));
  const [active,setActive]=useState<number|null>(null);
  const selected=active ?? dates.indexOf(history.rows[0].session);
  const row=points[selected];
  const min=Math.min(...history.rows.map(point=>point.value));
  const max=Math.max(...history.rows.map(point=>point.value));
  const inset=8;
  const height=154;
  const width=480;
  const first=Date.parse(sessions[0]);
  const last=Date.parse(sessions[sessions.length-1]);
  const position=(i:number)=>releaseHistory
    ? (last===first?0.5:(Date.parse(dates[i])-first)/(last-first))
    : i/Math.max(1,dates.length-1);
  const x=(i:number)=>inset+(width-2*inset)*position(i);
  const y=(value:number)=>max===min ? height/2 : inset+(height-2*inset)*(max-value)/(max-min);
  const line=releaseHistory?'':points.map((point,i)=>point ? `${points[i-1]?'L':'M'}${x(i)},${y(point.value)}` : '').join(' ');
  const acrossYears=sessions[0].slice(0,4)!==sessions[sessions.length-1].slice(0,4);
  const date=new Intl.DateTimeFormat(lang,{
    month:'short', day:frequency==='monthly'?undefined:'numeric',
    year:frequency==='monthly'?'numeric':releaseHistory&&acrossYears?'2-digit':undefined,
    timeZone:'UTC',
  });
  const lastPoint=dates.length-1;
  const ticks=[lastPoint];
  if(releaseHistory && position(lastPoint)-position(0)>=0.26){
    ticks.unshift(0);
    const middle=points.reduce((nearest,_,i)=>{
      if(position(i)-position(0)<0.26 || position(lastPoint)-position(i)<0.26) return nearest;
      const center=(position(0)+position(lastPoint))/2;
      return nearest===null || Math.abs(position(i)-center)<Math.abs(position(nearest)-center)?i:nearest;
    },null as number|null);
    if(middle!==null) ticks.splice(1,0,middle);
  }
  const tickLabels=ticks.map(i=>date.format(new Date(dates[i])));
  const exactDate=new Intl.DateTimeFormat(lang,{month:'short',day:'numeric',year:'2-digit',timeZone:'UTC'});
  return <div className="historyChart">
    <div className="historyReading">
      <span>{dates[selected]}</span>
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
        if(!rect.width) return;
        const cursor=(event.clientX-rect.left)/rect.width*width;
        const index=releaseHistory
          ? dates.reduce((nearest,_,i)=>Math.abs(x(i)-cursor)<Math.abs(x(nearest)-cursor)?i:nearest,0)
          : Math.round(Math.max(0,Math.min(1,(cursor-inset)/(width-2*inset)))*lastPoint);
        setActive(index);
      }} onPointerLeave={()=>setActive(null)}>
        <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
          {[inset,height/2,height-inset].map(at=><line className="chartGrid" key={at} x1={0} x2={width} y1={at} y2={at}/>)}
          {releaseHistory && ticks.map(i=><line className="chartGrid" key={i} x1={x(i)} x2={x(i)} y1={height-inset} y2={height}/>)}
          {line && <path className="chartLine" d={line}/>}
          {points.map((point,i)=>point && (releaseHistory || point.quality!=='close' || (!points[i-1] && !points[i+1])) &&
            <circle key={point.session} className={point.quality==='close'||point.quality==='release'?'chartPoint':'chartEstimate'}
              cx={x(i)} cy={y(point.value)} r={3}/>)}
          <line className="chartCursor" x1={x(selected)} x2={x(selected)} y1={inset} y2={height-inset}/>
          {row && <circle className={row.quality==='close'||row.quality==='release'?'chartPoint':'chartEstimate'}
            cx={x(selected)} cy={y(row.value)} r={4}/>}
        </svg>
        <input className="chartKeyboard" type="range" min={0} max={lastPoint} value={selected}
          aria-label={t.historyTitle} aria-valuetext={`${dates[selected]} · ${row?format(name,row.value,lang):t.unavailable}`}
          onChange={event=>setActive(Number(event.target.value))}/>
        {releaseHistory ? <div className="historyDates historyReleaseDates" aria-hidden="true">
          {ticks.map((i,j)=><time key={dates[i]} dateTime={dates[i]}
            style={{left:`${x(i)/width*100}%`,transform:position(i)<0.15?'none':position(i)>0.85?'translateX(-100%)':undefined}}>
            {tickLabels.indexOf(tickLabels[j])===tickLabels.lastIndexOf(tickLabels[j])
              ? tickLabels[j] : exactDate.format(new Date(dates[i]))}
          </time>)}
        </div> : <div className="historyDates" aria-hidden="true">
          <span>{date.format(new Date(sessions[0]))}</span><span>{date.format(new Date(sessions[sessions.length-1]))}</span>
        </div>}
      </div>
    </div>
  </div>;
}
