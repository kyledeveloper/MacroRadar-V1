import type {Name} from './snapshot';

export const collectionSchedule = {
  rate10:'collectionAfterClose', spread:'collectionAfterClose',
  vix:'collectionIntradayClose', vix3m:'collectionIntradayClose', ratio:'collectionIntradayClose',
  pc:'collectionAfterClose', skew:'collectionIntradayClose', vvix:'collectionIntradayClose',
  hv20:'collectionAfterClose', vrp:'collectionDerivedClose',
  ivr:'collectionAfterClose', hy:'collectionNextSession', tips:'collectionAfterClose',
  move:'collectionIntradayClose', breadth:'collectionAfterClose', gex:'collectionOptions', flip:'collectionOptions',
  be10:'collectionAfterClose', be5y5y:'collectionAfterClose', igoas:'collectionDailyRelease',
  nfci:'collectionWeekly', dxy:'collectionAfterClose', wti:'collectionAfterClose',
  gold:'collectionAfterClose', copper:'collectionAfterClose',
  sahm:'collectionMonthly', unrate:'collectionMonthly', claims:'collectionWeekly',
  ffr:'collectionDailyRelease', fedbal:'collectionWeekly', rrp:'collectionDailyRelease',
  nfp:'collectionMonthly', cpi:'collectionMonthly', corecpi:'collectionMonthly',
  pce:'collectionMonthly', corepce:'collectionMonthly', ip:'collectionMonthly',
  sent:'collectionMonthly', cape:'collectionMonthlyMirror', erp:'collectionMonthlyMirror',
} as const satisfies Record<Name,string>;

export function historyFrequency(name:Name) {
  const schedule=collectionSchedule[name];
  if(schedule==='collectionMonthly'||schedule==='collectionMonthlyMirror') return 'monthly';
  if(schedule==='collectionWeekly') return 'weekly';
  return 'daily';
}
