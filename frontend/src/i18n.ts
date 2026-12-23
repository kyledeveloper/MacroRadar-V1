import zh from '../locales/zh-CN/radar.json';
import en from '../locales/en-US/radar.json';
import ja from '../locales/ja-JP/radar.json';
import ko from '../locales/ko-KR/radar.json';
import es from '../locales/es-ES/radar.json';

export const packs = {'zh-CN':zh, 'en-US':en, 'ja-JP':ja, 'ko-KR':ko, 'es-ES':es} satisfies Record<string, typeof zh>;
export type Language = keyof typeof packs;

export function message(lang:Language, key:string|null|undefined) {
  const pack = packs[lang];
  if(key==='EXTREME') return pack.EXTREME_FEAR;
  if(key==='provider_error') return pack.source_error;
  if(key==='missing_verified_observation') return pack.unverified;
  return key && Object.hasOwn(pack,key) ? pack[key as keyof typeof zh] : undefined;
}
