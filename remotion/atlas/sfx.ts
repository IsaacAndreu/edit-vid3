/**
 * Sonido ligado a los eventos del storyboard (10-12, opcional: `audio.sfx`): un tic cuando aparece un punto o una
 * cinta en un mapa, papel en cada corte con fundido y el golpe grave cuando entra la cifra final (atlas-climax).
 * Los sonidos son los de pipeline/sfx_synth.py (tick, paper, impact) copiados a `audio.sfx.dir`.
 */
import type { AtlasStoryboard } from './schema';
import { sec } from './time';

export type SfxName = 'tick' | 'paper' | 'boom';
export interface SfxEvent {
  name: SfxName;
  t: number;
  volume: number;
}

/** Eventos en segundos del vídeo, ordenados; los tics a menos de 0,12 s de otro se funden en uno. */
export const sfxEvents = (storyboard: AtlasStoryboard, ends: number[]): SfxEvent[] => {
  const out: SfxEvent[] = [];
  storyboard.scenes.forEach((scene, i) => {
    const start = sec(scene.start);
    const end = ends[i] ?? Infinity;
    const inside = (t: number) => t >= start && t < end;
    if (i > 0 && scene.enter === 'fade') out.push({ name: 'paper', t: start, volume: 0.55 });
    const appear: { at: Parameters<typeof sec>[0] }[] = [
      ...('points' in scene && Array.isArray(scene.points) ? scene.points : []),
      ...('tags' in scene && Array.isArray(scene.tags) ? scene.tags : []),
    ];
    for (const item of appear) {
      const t = sec(item.at);
      if (inside(t)) out.push({ name: 'tick', t, volume: 0.6 });
    }
    if (scene.type === 'atlas-climax') {
      const t = sec(scene.at);
      if (inside(t)) out.push({ name: 'boom', t, volume: 0.9 });
    }
  });
  out.sort((a, b) => a.t - b.t);
  return out.filter((e, i) => e.name !== 'tick' || !out.slice(0, i).some((o) => o.name === 'tick' && e.t - o.t < 0.12));
};
