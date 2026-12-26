/** Presentation-only reading of the regime labels supplied by the API. */
export type Health = 'good' | 'caution' | 'risk';

// The regime names describe a direction or level, not how healthy that reading is.
// This is the display interpretation used for the red/yellow/green badge and legend.
const REGIME_HEALTH: Record<string,Health> = {
  POSITIVE_GAMMA: 'good',
  NEGATIVE_GAMMA: 'risk',
  NEUTRAL_GAMMA: 'caution',

  BREADTH_EXPANSION: 'good',
  BREADTH_CONTRACTION: 'risk',

  ELEVATED_IV: 'risk',
  SUBDUED_IV: 'good',

  NEUTRAL: 'caution',
  TIGHT: 'good',
  CAUTION: 'caution',
  DISTRESS: 'risk',

  HIGH_HURDLE: 'risk',
  MODERATE: 'caution',
  EXPANSIONARY: 'good',

  RICH_PREMIUM: 'caution',
  BALANCED: 'good',
  NEGATIVE_VRP: 'risk',

  BACKWARDATION: 'risk',
  CONTANGO: 'good',

  TURBULENCE: 'risk',
  NORMAL: 'good',
  CALM: 'good',

  HIGH_RISK: 'risk',
  ELEVATED: 'caution',
  VOL_JUMP_ALERT: 'risk',
  SUBDUED: 'good',

  INVERTED: 'risk',
  STEEP: 'good',

  EXTREME_FEAR: 'risk',
  FEAR: 'caution',
  GREED: 'caution',
};

/** `null` means the reading is not directional enough to have a health colour. */
export function regimeHealth(regime:string|null|undefined):Health|null {
  return regime ? REGIME_HEALTH[regime] ?? null : null;
}

export const knownRegimes = Object.keys(REGIME_HEALTH);
