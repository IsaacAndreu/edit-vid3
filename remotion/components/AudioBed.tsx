import type { FC } from 'react';
import { Audio, Sequence, interpolate, staticFile, useVideoConfig } from 'remotion';
import type { AudioSpec } from '../types';

const RAMP = 8; // frames to fade the music down/up around speech

// A reveal (its hit has this name): the music goes out before it and comes back stronger. Same numbers as pipeline/render.py.
const REVEAL_HIT = 'golpe-revelacion';
const DROP = 1.4;
const DROP_FADE = 0.35;
const DROP_FLOOR = 0.05;
const LIFT = 1.6;
const LIFT_SECONDS = 3;

const revealGain = (seconds: number, hits: number[]): number => {
  for (const hit of hits) {
    if (seconds >= hit - DROP && seconds < hit) return Math.max(DROP_FLOOR, 1 - (seconds - (hit - DROP)) / DROP_FADE);
    if (seconds >= hit && seconds < hit + LIFT_SECONDS) return 1 + (LIFT - 1) * (1 - (seconds - hit) / LIFT_SECONDS);
  }
  return 1;
};

/** Narration + optional music ducked under the voice + optional SFX. Clip audio is muted, except the
 *  cold-open clips, which play their original sound before the narration starts. */
export const AudioBed: FC<{ audio: AudioSpec }> = ({ audio }) => {
  const { fps } = useVideoConfig();
  const hits = audio.sfx.filter((s) => s.src.includes(REVEAL_HIT)).map((s) => s.from / fps);
  const musicVolume = (frame: number): number => Math.min(1, ducked(frame) * revealGain(frame / fps, hits));
  const ducked = (frame: number): number => {
    // Distance (in frames) to the nearest speech segment → 0 inside speech.
    let distance = Infinity;
    for (const [from, to] of audio.speech) {
      if (frame >= from && frame < to) return audio.duckedVolume;
      distance = Math.min(distance, frame < from ? from - frame : frame - to + 1);
    }
    return interpolate(distance, [0, RAMP], [audio.duckedVolume, audio.musicVolume], { extrapolateRight: 'clamp' });
  };
  return (
    <>
      <Sequence from={audio.voiceFrom ?? 0} layout="none">
        <Audio src={staticFile(audio.voice)} />
      </Sequence>
      {(audio.clips ?? []).map((c, i) => (
        <Sequence key={`clip-${i}`} from={c.from} durationInFrames={c.durationInFrames} layout="none">
          <Audio
            src={staticFile(c.src)}
            volume={(f) =>
              (c.volume ?? 1) *
              (c.fade
                ? Math.min(1, f / Math.max(1, Math.round(c.durationInFrames / 8)), (c.durationInFrames - f) / Math.max(1, Math.round(c.durationInFrames / 4)))
                : 1)
            }
          />
        </Sequence>
      ))}
      {audio.music ? <Audio src={staticFile(audio.music)} loop volume={musicVolume} /> : null}
      {audio.sfx.map((s, i) => (
        <Sequence key={`${s.src}-${i}`} from={s.from} durationInFrames={90} layout="none">
          <Audio src={staticFile(s.src)} volume={s.volume} />
        </Sequence>
      ))}
    </>
  );
};
