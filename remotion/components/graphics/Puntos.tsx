import type { FC } from 'react';
import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from 'remotion';
import type { PuntosGraphic } from '../../graphics';
import { alpha, fontFamily, theme } from '../../theme';
import { GridBackground } from '../GridBackground';
import { GraphicTitle } from './GraphicTitle';

const START = 18; // keep in sync with pipeline/timeline.py (PUNTOS_START, PUNTOS_RUN)
const RUN = 78;
const MOST = 500; // above this, each dot stands for several (same proportion)
const STRAIGHT = 520; // straight side of the stand
const INNER = 215; // radius of the first row: the counter fits inside
const CX = 960;

interface Dot { x: number; y: number; row: number; order: number }

const clamp = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const;

/** Point at a share (0-1, clockwise from the top centre) of a racetrack of radius r. */
const onTrack = (share: number, r: number): [number, number] => {
  const half = STRAIGHT / 2;
  const arc = Math.PI * r;
  let d = share * (2 * STRAIGHT + 2 * arc);
  if (d <= half) return [d, -r];
  d -= half;
  if (d <= arc) return [half + Math.sin(d / r) * r, -Math.cos(d / r) * r];
  d -= arc;
  if (d <= STRAIGHT) return [half - d, r];
  d -= STRAIGHT;
  if (d <= arc) return [-half - Math.sin(d / r) * r, Math.cos(d / r) * r];
  return [-half + (d - arc), -r];
};

/** `count` seats in rows around the counter: as many rows as fit with the same gap along and between them. */
const stadium = (count: number): { dots: Dot[]; radius: number; rows: number } => {
  const base = 2 * STRAIGHT + 2 * Math.PI * INNER;
  let rows = 1;
  let gap = base / count;
  for (let k = 2; k <= 9; k++) {
    const left = count - Math.PI * k * (k - 1);
    const g = left > 0 ? (k * base) / left : Infinity;
    if (g <= 96 && INNER + (k - 1) * g <= 425) {
      rows = k;
      gap = g;
    }
  }
  const sizes = Array.from({ length: rows }, (_, i) => base + 2 * Math.PI * i * gap);
  const sum = sizes.reduce((a, b) => a + b, 0);
  const dots: Dot[] = [];
  let used = 0;
  sizes.forEach((size, row) => {
    const n = row === rows - 1 ? count - used : Math.round((count * size) / sum);
    used += n;
    for (let i = 0; i < n; i++) {
      const share = i / n;
      const [x, y] = onTrack(share, INNER + row * gap);
      dots.push({ x, y, row, order: Math.min(share, 1 - share) + row * 0.004 });
    }
  });
  return { dots, radius: Math.min(26, gap * 0.34), rows };
};

/** Few things (up to 24): one big dot each, in one or two lines under the counter. */
const line = (count: number): { dots: Dot[]; radius: number; rows: number } => {
  const rows = count > 12 ? 2 : 1;
  const per = Math.ceil(count / rows);
  const gap = Math.min(170, 1500 / per);
  const dots = Array.from({ length: count }, (_, i) => {
    const row = Math.floor(i / per);
    const inRow = row === rows - 1 ? count - row * per : per;
    return { x: ((i % per) - (inRow - 1) / 2) * gap, y: 190 + row * gap, row: 0, order: i };
  });
  return { dots, radius: gap * 0.36, rows: 1 };
};

/** N of M: one dot per thing (seats of a stand when there are many), filling up while the counter runs. The camera
 * starts on the first dots and pulls back until the whole is in view. */
export const Puntos: FC<{ graphic: PuntosGraphic; durationInFrames: number }> = ({ graphic, durationInFrames }) => {
  const frame = useCurrentFrame();
  const { value, total } = graphic;
  const count = Math.min(total, MOST);
  const few = count <= 24;
  const { dots, radius, rows } = few ? line(count) : stadium(count);
  const exact = (value / total) * count;
  const lit = value === total ? count : Math.max(1, Math.min(count - 1, Math.round(exact)));
  const rank = dots.map((_, i) => i).sort((a, b) => dots[a].order - dots[b].order);
  const place: number[] = [];
  rank.forEach((dot, i) => { place[dot] = i; });

  const run = Math.max(20, Math.min(RUN, durationInFrames - START - 24));
  const done = interpolate(frame, [START, START + run], [0, 1], { ...clamp, easing: Easing.inOut(Easing.cubic) });
  const filled = done * lit;
  const pull = interpolate(frame, [0, 34], [0, 1], { ...clamp, easing: Easing.inOut(Easing.cubic) });
  const top = few ? 0 : INNER + 60;
  const zoom = (few ? 1.35 : 2.9) + (1 - (few ? 1.35 : 2.9)) * pull;
  const drift = 1 + 0.03 * (frame / durationInFrames);
  const blur = Math.sin(Math.PI * pull) * 5;
  const text = interpolate(frame, [14, 28], [0, 1], { ...clamp, easing: Easing.out(Easing.cubic) });
  const land = interpolate(frame, [START + run, START + run + 5, START + run + 18], [0, 1, 0], clamp);
  const format = (n: number) => n.toLocaleString(graphic.locale || 'es');
  const cy = few ? 470 : 570;

  return (
    <AbsoluteFill style={{ fontFamily }}>
      <GridBackground />
      <AbsoluteFill
        style={{
          transformOrigin: `${CX}px ${cy}px`, filter: blur > 0.3 ? `blur(${blur}px)` : undefined,
          transform: `scale(${zoom * drift}) translateY(${(1 - pull) * top}px) rotate(${(1 - pull) * -16}deg)`,
        }}
      >
        <svg width={1920} height={1080} style={{ position: 'absolute', overflow: 'visible' }}>
          {dots.map((dot, i) => {
            const on = Math.max(0, Math.min(1, filled - place[i]));
            const fresh = on > 0 && done < 1 ? Math.max(0, 1 - (filled - place[i]) / Math.max(3, lit * 0.06)) : 0;
            const color = !few && dot.row >= rows / 2 ? theme.accent2 : theme.accent;
            const x = CX + dot.x;
            const y = cy + dot.y;
            return (
              <g key={i}>
                <circle cx={x} cy={y} r={radius} fill={alpha(theme.text, 0.17)} />
                {fresh > 0 ? <circle cx={x} cy={y} r={radius * 2.1} fill={alpha(color, 0.28 * fresh)} /> : null}
                {on > 0 ? <circle cx={x} cy={y} r={radius * (0.4 + 0.6 * on + 0.22 * fresh)} fill={color} /> : null}
              </g>
            );
          })}
        </svg>
      </AbsoluteFill>
      <div
        style={{
          position: 'absolute', left: CX - 420, width: 840, top: few ? 230 : cy - 128, textAlign: 'center', opacity: text,
          transform: `translateY(${(1 - text) * 24}px) scale(${1 + 0.07 * land})`, filter: text < 1 ? `blur(${(1 - text) * 10}px)` : undefined,
        }}
      >
        <div style={{ fontWeight: 800, fontSize: few ? 210 : 176, lineHeight: 1, letterSpacing: '-0.04em', color: theme.text, fontVariantNumeric: 'tabular-nums' }}>
          {format(done >= 1 ? value : Math.floor(done * value))}
          {graphic.percent ? <span style={{ fontSize: '0.6em', marginLeft: 10 }}>%</span> : null}
        </div>
        <div style={{ marginTop: 14, fontWeight: 600, fontSize: 40, lineHeight: 1.15, color: alpha(theme.text, 0.72), padding: few ? 0 : '0 60px' }}>
          {graphic.percent ? '' : `/ ${format(total)}`}
          {graphic.label ? `${graphic.percent ? '' : ' '}${graphic.label}` : ''}
        </div>
      </div>
      {graphic.title ? <GraphicTitle text={graphic.title} /> : null}
    </AbsoluteFill>
  );
};
