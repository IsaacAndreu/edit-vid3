import type { FC, ReactNode } from 'react';
import { AbsoluteFill, Easing, useCurrentFrame, useVideoConfig } from 'remotion';

export interface Transition {
  // zoom / pull / whip / punch / flash / black: the pipeline's key cuts (timeline.key_cuts says when); blur: the editor's
  // pull: the reverse of zoom (coming back out of a graphic) · punch: a hard cut that lands slightly close and settles
  kind: 'zoom' | 'pull' | 'whip' | 'punch' | 'black' | 'flash' | 'blur';
  dir?: 'left' | 'right' | 'up' | 'down'; // whip: where the camera goes (right when missing, as before)
  from: number; // the cut is in the middle: from + durationInFrames / 2
  durationInFrames: number;
}

const ease = Easing.in(Easing.quad);

/**
 * Motion on key cuts (the ones with a whoosh): the outgoing shot punches in (zoom) or flies off
 * sideways (whip) with motion blur, and the incoming one lands from the same move. Wraps the
 * footage and graphics layers; labels and credits stay still on top.
 */
export interface Shake {
  from: number; // the hit (a big figure landing)
  durationInFrames: number;
}

/** Camera shake after a hit: a few decaying jolts. */
const shakeOffset = (frame: number, shakes: Shake[]): string => {
  const s = shakes.find((x) => frame >= x.from && frame < x.from + x.durationInFrames);
  if (!s) return '';
  const p = (frame - s.from) / s.durationInFrames;
  const amp = 14 * (1 - p) ** 2;
  return `translate(${(Math.sin(frame * 2.9) * amp).toFixed(1)}px, ${(Math.cos(frame * 3.7) * amp * 0.6).toFixed(1)}px) `;
};

export const CutMotion: FC<{ transitions?: Transition[]; shakes?: Shake[]; children: ReactNode }> = ({
  transitions = [],
  shakes = [],
  children,
}) => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const shake = shakeOffset(frame, shakes);
  const t = transitions.find((x) => frame >= x.from && frame < x.from + x.durationInFrames);
  if (!t) {
    return shake ? (
      <AbsoluteFill style={{ overflow: 'hidden', backgroundColor: '#000' }}>
        <AbsoluteFill style={{ transform: `${shake}scale(1.03)` }}>{children}</AbsoluteFill>
      </AbsoluteFill>
    ) : (
      <AbsoluteFill>{children}</AbsoluteFill>
    );
  }
  const half = t.durationInFrames / 2;
  const d = frame - (t.from + half); // -half … half-1
  const k = ease(Math.max(0, 1 - Math.abs(d + 0.5) / half)); // 0 at the edges, 1 at the cut
  if (t.kind === 'black' || t.kind === 'flash') {
    // the shot fades out to a colour and the next one fades in from it (linear: a dip reads better without easing)
    const dip = Math.max(0, 1 - Math.abs(d + 0.5) / half);
    return (
      <AbsoluteFill style={{ overflow: 'hidden', backgroundColor: '#000' }}>
        <AbsoluteFill style={{ transform: shake || undefined }}>{children}</AbsoluteFill>
        <AbsoluteFill style={{ backgroundColor: t.kind === 'black' ? '#000' : '#fff', opacity: t.kind === 'black' ? dip : 0.6 * dip ** 1.5 }} />
      </AbsoluteFill>
    );
  }
  if (t.kind === 'blur') {
    return (
      <AbsoluteFill style={{ overflow: 'hidden', backgroundColor: '#000' }}>
        <AbsoluteFill style={{ transform: `${shake}scale(${1 + 0.06 * k})`, filter: k > 0.02 ? `blur(${(28 * k).toFixed(1)}px)` : undefined }}>{children}</AbsoluteFill>
      </AbsoluteFill>
    );
  }
  if (t.kind === 'punch') {
    // a plain cut: nothing before it, and the new shot lands 9 % closer and settles (the picture stays sharp)
    const settle = d < 0 ? 0 : (1 - (d + 0.5) / half) ** 3;
    return (
      <AbsoluteFill style={{ overflow: 'hidden', backgroundColor: '#000' }}>
        <AbsoluteFill style={{ transform: `${shake}scale(${1 + 0.09 * settle})` }}>{children}</AbsoluteFill>
      </AbsoluteFill>
    );
  }
  if (t.kind === 'whip') {
    // both halves travel the same way: the old shot leaves towards `dir` and the new one comes in from the other side.
    // The blur runs only along the move, like a real camera's (an even blur just looks out of focus).
    const dir = t.dir ?? 'right';
    const flat = dir === 'left' || dir === 'right';
    const side = flat ? width : height;
    const sign = dir === 'left' || dir === 'up' ? -1 : 1;
    const travel = (d < 0 ? 1 : -1) * sign * 0.27 * side * k;
    const deviation = (0.034 * side * k).toFixed(1);
    return (
      <AbsoluteFill style={{ overflow: 'hidden', backgroundColor: '#000' }}>
        <svg width="0" height="0" style={{ position: 'absolute' }}>
          <filter id="whip-blur" x="-20%" y="-20%" width="140%" height="140%" colorInterpolationFilters="sRGB">
            <feGaussianBlur stdDeviation={flat ? `${deviation} 0` : `0 ${deviation}`} />
          </filter>
        </svg>
        {/* the shot grows as it slides so its edge never shows, not even through the blur */}
        <AbsoluteFill
          style={{
            transform: `${shake}translate${flat ? 'X' : 'Y'}(${travel.toFixed(1)}px) scale(${1 + 0.74 * k + 0.02})`,
            filter: k > 0.02 ? 'url(#whip-blur)' : undefined,
          }}
        >
          {children}
        </AbsoluteFill>
      </AbsoluteFill>
    );
  }
  // zoom: into the shot and landing from the same push. pull: the new shot starts close and the camera backs away.
  const pull = t.kind === 'pull';
  const scale = pull ? (d < 0 ? 1 + 0.06 * k : 1 + 0.34 * k) : d < 0 ? 1 + 0.42 * k : 1 + 0.16 * k;
  const blur = (pull ? 9 : 11) * k;
  return (
    <AbsoluteFill style={{ overflow: 'hidden', backgroundColor: '#000' }}>
      <AbsoluteFill style={{ transform: `${shake}scale(${scale.toFixed(4)})`, filter: blur > 0.3 ? `blur(${blur.toFixed(1)}px)` : undefined }}>
        {children}
      </AbsoluteFill>
      {pull ? null : <AbsoluteFill style={{ backgroundColor: '#fff', opacity: 0.12 * k ** 3 }} />}
    </AbsoluteFill>
  );
};
