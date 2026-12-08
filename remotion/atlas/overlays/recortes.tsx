/**
 * Superposiciones del tema «recortes» (referencia del 8-12): tarjeta «FIG. NN» que se escribe a máquina, letras
 * recortadas de revista, anotaciones a rotulador, pegatinas (reloj, documento con pluma, chincheta, foto) y recorte
 * de periódico. Todo el texto y las posiciones llegan del storyboard; los colores, de theme.ts (RECORTES).
 */
import type { CSSProperties, FC, ReactNode } from 'react';
import { Img, staticFile } from 'remotion';
import { ease, progress } from '../anim';
import { useAtlasTime, useScene } from '../context';
import { fonts } from '../fonts';
import type { Accent, Overlay } from '../schema';
import { RECORTES, themes } from '../theme';
import { sec } from '../time';

type OverlayOf<K extends Overlay['kind']> = Extract<Overlay, { kind: K }>;

const W = 1920;
const H = 1080;

/** Azar repetible (mulberry32): la misma semilla, las mismas letras en cada fotograma. */
export const seeded = (seed: number) => {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
};

export const hashText = (text: string) => {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
};

/** Borde de papel rasgado como clip-path: cada lado con dientes pequeños (más en `torn`). */
export const ragged = (seed: number, amp = 0.6, torn: ('top' | 'right' | 'bottom' | 'left')[] = []) => {
  const rnd = seeded(seed);
  const pts: string[] = [];
  const side = (n: number, f: (t: number, j: number) => string, big: boolean) => {
    for (let i = 0; i < n; i++) pts.push(f(i / n, (rnd() - 0.5) * 2 * (big ? amp * 3.2 : amp)));
  };
  side(14, (t, j) => `${(t * 100).toFixed(2)}% ${Math.max(0, j + (torn.includes('top') ? 1.6 : 0.4)).toFixed(2)}%`, torn.includes('top'));
  side(8, (t, j) => `${(100 - Math.max(0, j + (torn.includes('right') ? 1.6 : 0.3))).toFixed(2)}% ${(t * 100).toFixed(2)}%`, torn.includes('right'));
  side(14, (t, j) => `${(100 - t * 100).toFixed(2)}% ${(100 - Math.max(0, j + (torn.includes('bottom') ? 1.6 : 0.4))).toFixed(2)}%`, torn.includes('bottom'));
  side(8, (t, j) => `${Math.max(0, j + (torn.includes('left') ? 1.6 : 0.3)).toFixed(2)}% ${(100 - t * 100).toFixed(2)}%`, torn.includes('left'));
  return `polygon(${pts.join(',')})`;
};

/** Entrada y salida comunes: [0–1] de visibilidad. */
const useShown = (at: Parameters<typeof sec>[0], until?: Parameters<typeof sec>[0], fade = 0.35) => {
  const time = useAtlasTime();
  const start = sec(at);
  const enter = progress(time, start, fade);
  const exit = until ? 1 - progress(time, sec(until), fade) : 1;
  return { time, start, shown: enter * exit, enter };
};

/** Golpe de pegatina: crece un poco por encima y se asienta (0,35 s). */
const pop = (time: number, start: number) => {
  const t = (time - start) / 0.35;
  if (t <= 0) return { scale: 0.6, opacity: 0 };
  if (t >= 1) return { scale: 1, opacity: 1 };
  const s = t < 0.6 ? 0.6 + (1.06 - 0.6) * ease(t / 0.6) : 1.06 - 0.06 * ease((t - 0.6) / 0.4);
  return { scale: s, opacity: Math.min(1, t * 2.5) };
};

/** Tira de cinta mostaza con texto a máquina («WASHINGTON», «4 A.M.», «FIG. 06»). */
export const MustardTag: FC<{ text: string; size?: number; seed?: number; style?: CSSProperties }> = ({ text, size = 24, seed, style }) => (
  <div
    style={{
      display: 'inline-block',
      backgroundColor: RECORTES.mustard,
      clipPath: ragged(seed ?? hashText(text), 1.2, ['left', 'right']),
      padding: `${size * 0.18}px ${size * 0.42}px ${size * 0.12}px`,
      fontFamily: fonts.typewriter,
      fontSize: size,
      letterSpacing: '0.08em',
      color: RECORTES.coast,
      whiteSpace: 'nowrap',
      lineHeight: 1.1,
      ...style,
    }}
  >
    {text}
  </div>
);

/* ── FIG. NN ──────────────────────────────────────────────────────────────── */

const TYPE_RATE = 18; // letras por segundo

const FigCard: FC<{ overlay: OverlayOf<'fig-card'> }> = ({ overlay }) => {
  const { storyboard, index } = useScene();
  const { time, start, shown } = useShown(overlay.at, overlay.until, 0.3);
  if (shown <= 0) return null;
  // sin número: el orden de esta escena entre las que llevan tarjeta, empezando en 1
  const fig =
    overlay.fig ??
    storyboard.scenes.slice(0, index + 1).filter((s) => (s.overlays ?? []).some((o) => o.kind === 'fig-card')).length;
  const lines = overlay.lines.map((line, i) => {
    const at = line.at ? sec(line.at) : i === 0 ? start + 0.25 : start + 0.25 + i * 1.2;
    const chars = Math.max(0, Math.floor((time - at) * TYPE_RATE));
    return line.text.slice(0, chars);
  });
  return (
    <div style={{ position: 'absolute', left: 48, top: 44, opacity: shown, filter: `drop-shadow(0 6px 10px ${RECORTES.shadow})` }}>
      <div
        style={{
          backgroundColor: RECORTES.paper,
          clipPath: ragged(hashText(String(fig)) + 7, 0.5, ['bottom']),
          minWidth: 560,
          maxWidth: 900,
          minHeight: 150,
          padding: '62px 70px 46px 30px',
          position: 'relative',
        }}
      >
        <div style={{ position: 'absolute', left: 0, top: 12 }}>
          <MustardTag text={`FIG. ${String(fig).padStart(2, '0')}`} size={21} />
        </div>
        {lines.map((text, i) => (
          <div
            key={i}
            style={{ fontFamily: fonts.serif, fontWeight: 400, fontSize: 66, lineHeight: 1.08, color: RECORTES.coast, minHeight: i === 0 ? 72 : 0, whiteSpace: 'pre' }}
          >
            {text}
          </div>
        ))}
      </div>
    </div>
  );
};

/* ── Letras recortadas ───────────────────────────────────────────────────── */

const RANSOM_FONTS: { family: string; weight: number; style?: 'italic' }[] = [
  { family: fonts.display, weight: 400 },
  { family: fonts.condensed, weight: 700 },
  { family: fonts.typewriter, weight: 400 },
  { family: fonts.serif, weight: 700 },
  { family: fonts.serif, weight: 600, style: 'italic' },
  { family: fonts.mono, weight: 600 },
];

/** Una letra de revista: su papel, su fuente, su giro y su golpe al pegarse. */
const Letter: FC<{ ch: string; rnd: () => number; size: number; time: number; at: number }> = ({ ch, rnd, size, time, at }) => {
  const paper = RECORTES.ransom[Math.floor(rnd() * RECORTES.ransom.length)];
  const font = RANSOM_FONTS[Math.floor(rnd() * RANSOM_FONTS.length)];
  const scale = 0.82 + rnd() * 0.36;
  const rot = (rnd() - 0.5) * 14;
  const dy = (rnd() - 0.5) * size * 0.16;
  const lower = rnd() < 0.22;
  const seed = Math.floor(rnd() * 1e6);
  const hit = pop(time, at);
  if (hit.opacity <= 0) return <span style={{ display: 'inline-block', width: size * 0.62 * scale }} />;
  return (
    <span
      style={{
        display: 'inline-block',
        transform: `translateY(${dy}px) rotate(${rot}deg) scale(${hit.scale})`,
        opacity: hit.opacity,
        margin: `0 ${size * 0.02}px`,
      }}
    >
      <span
        style={{
          display: 'inline-block',
          backgroundColor: paper.bg,
          color: paper.ink,
          clipPath: ragged(seed, 1.8),
          fontFamily: font.family,
          fontWeight: font.weight,
          fontStyle: font.style ?? 'normal',
          fontSize: size * scale,
          lineHeight: 1,
          padding: `${size * 0.1}px ${size * 0.12}px ${size * 0.06}px`,
          minWidth: size * 0.5,
          textAlign: 'center',
        }}
      >
        {lower ? ch.toLowerCase() : ch.toUpperCase()}
      </span>
    </span>
  );
};

const Ransom: FC<{ overlay: OverlayOf<'ransom'> }> = ({ overlay }) => {
  const { time, start, shown } = useShown(overlay.at, overlay.until, 0.2);
  if (time < start || shown <= 0) return null;
  const size = overlay.size ?? 64;
  const rnd = seeded((overlay.seed ?? 0) + hashText(overlay.text));
  const words = overlay.text.split(/\s+/).filter(Boolean);
  const kickerTime = overlay.kicker ? 0.35 : 0;
  let n = 0;
  const total = overlay.text.replace(/\s/g, '').length;
  const lineDone = start + kickerTime + total * 0.055 + 0.3;
  const under = overlay.underline ? progress(time, lineDone, 0.5) : 0;
  return (
    <div
      style={{
        position: 'absolute',
        left: overlay.x * W,
        top: overlay.y * H,
        transform: 'translate(-50%, -50%)',
        opacity: shown,
        textAlign: 'center',
        filter: `drop-shadow(0 4px 5px ${RECORTES.shadow})`,
        width: 'max-content',
        maxWidth: 1500,
      }}
    >
      {overlay.kicker ? (
        <div
          style={{
            fontFamily: fonts.serif,
            fontWeight: 700,
            fontSize: size * 0.5,
            letterSpacing: '0.02em',
            textTransform: 'uppercase',
            color: RECORTES.coast,
            marginBottom: size * 0.12,
            opacity: progress(time, start, 0.3),
          }}
        >
          {overlay.kicker}
        </div>
      ) : null}
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', columnGap: size * 0.4, rowGap: size * 0.12, position: 'relative' }}>
        {words.map((word, w) => (
          <span key={w} style={{ display: 'inline-flex', whiteSpace: 'nowrap' }}>
            {[...word].map((ch, i) => {
              const at = start + kickerTime + n++ * 0.055;
              return <Letter key={i} ch={ch} rnd={rnd} size={size} time={time} at={at} />;
            })}
          </span>
        ))}
        {under > 0 ? (
          <svg
            width="100%"
            height={size * 0.4}
            viewBox="0 0 100 10"
            preserveAspectRatio="none"
            style={{ position: 'absolute', left: 0, bottom: -size * 0.32, zIndex: -1, overflow: 'visible' }}
          >
            <path d="M1 6 C 25 3, 60 8, 99 4" pathLength={1} stroke={RECORTES.mustard} strokeWidth={3.2} strokeLinecap="round" fill="none"
                  strokeDasharray={1} strokeDashoffset={1 - under} vectorEffect="non-scaling-stroke" style={{ strokeWidth: size * 0.12 }} />
          </svg>
        ) : null}
      </div>
    </div>
  );
};

/* ── Rotulador ───────────────────────────────────────────────────────────── */

/** Contorno de un óvalo dibujado a mano: algo más de una vuelta, radio que respira, sin cerrar exacto. */
export const handEllipse = (cx: number, cy: number, rx: number, ry: number, seed: number) => {
  const rnd = seeded(seed);
  const turns = 1.12;
  const steps = 64;
  const a0 = -2.2 + rnd() * 0.4;
  const pts: string[] = [];
  const wob = [rnd() * 6, rnd() * 6];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const a = a0 + t * turns * Math.PI * 2;
    const k = 1 + 0.045 * Math.sin(a * 2 + wob[0]) + 0.03 * Math.sin(a * 3 + wob[1]) + t * 0.06;
    pts.push(`${i ? 'L' : 'M'}${(cx + Math.cos(a) * rx * k).toFixed(1)},${(cy + Math.sin(a) * ry * k).toFixed(1)}`);
  }
  return pts.join('');
};

const inkOf = (accent: Accent | undefined) => (accent ? themes.recortes.accents[accent] : RECORTES.coast);

const Scribble: FC<{ overlay: OverlayOf<'scribble'> }> = ({ overlay }) => {
  const { time, start, shown } = useShown(overlay.at, overlay.until, 0.2);
  if (time < start || shown <= 0) return null;
  const ink = inkOf(overlay.accent);
  const x = overlay.x * W;
  const y = overlay.y * H;
  const draw = progress(time, start, overlay.shape === 'text' ? 0.45 : 0.6, (v) => v);
  const seed = hashText(`${overlay.shape}${overlay.x}${overlay.y}${overlay.text ?? ''}`);
  if (overlay.shape === 'text') {
    const size = overlay.size ?? 54;
    return (
      <div
        style={{
          position: 'absolute',
          left: x,
          top: y,
          transform: 'translate(-50%, -50%) rotate(-3deg)',
          opacity: shown,
          fontFamily: fonts.marker,
          fontSize: size,
          color: ink,
          whiteSpace: 'nowrap',
          clipPath: `inset(-20% ${(100 - draw * 100).toFixed(1)}% -20% -5%)`,
        }}
      >
        {overlay.text}
      </div>
    );
  }
  const w = (overlay.w ?? 0.15) * W;
  const h = (overlay.h ?? 0.1) * H;
  let d = '';
  let head = '';
  if (overlay.shape === 'circle') d = handEllipse(x, y, w / 2, h / 2, seed);
  else if (overlay.shape === 'underline') d = `M${x - w / 2},${y} C${x - w / 6},${y + 6} ${x + w / 6},${y - 7} ${x + w / 2},${y + 2}`;
  else {
    const sx = x + w;
    const sy = y + h;
    const mx = (sx + x) / 2 + (y - sy) * 0.25;
    const my = (sy + y) / 2 + (sx - x) * 0.25;
    d = `M${sx},${sy} Q${mx},${my} ${x},${y}`;
    const ang = Math.atan2(y - my, x - mx);
    const L = 26;
    head = `M${x - L * Math.cos(ang - 0.5)},${y - L * Math.sin(ang - 0.5)} L${x},${y} L${x - L * Math.cos(ang + 0.5)},${y - L * Math.sin(ang + 0.5)}`;
  }
  return (
    <svg width={W} height={H} style={{ position: 'absolute', inset: 0, opacity: shown, overflow: 'visible' }}>
      <path d={d} pathLength={1} fill="none" stroke={ink} strokeWidth={overlay.size ? overlay.size / 10 : 5.5} strokeLinecap="round"
            strokeLinejoin="round" strokeDasharray={1} strokeDashoffset={1 - draw} />
      {head && draw >= 1 ? <path d={head} fill="none" stroke={ink} strokeWidth={5.5} strokeLinecap="round" strokeLinejoin="round" /> : null}
    </svg>
  );
};

/* ── Pegatinas ───────────────────────────────────────────────────────────── */

const ClockFace: FC<{ size: number; time?: string }> = ({ size, time }) => {
  const [h, m] = (time ?? '10:10').split(':').map(Number);
  const r = 50;
  const ma = (m / 60) * 360;
  const ha = ((h % 12) / 12) * 360 + (m / 60) * 30;
  return (
    <svg width={size} height={size} viewBox="-60 -60 120 120">
      <circle r={57} fill={RECORTES.paper} />
      <circle r={r} fill="#FAF9F6" stroke="#4A4743" strokeWidth={7} />
      <circle r={r - 4} fill="none" stroke="#8C8880" strokeWidth={1.5} />
      {Array.from({ length: 12 }, (_, i) => (
        <line key={i} x1={0} y1={-38} x2={0} y2={i % 3 === 0 ? -31 : -34} stroke="#2A2724" strokeWidth={i % 3 === 0 ? 3 : 1.6}
              transform={`rotate(${i * 30})`} />
      ))}
      <line x1={0} y1={4} x2={0} y2={-22} stroke="#1F1D1A" strokeWidth={4.2} strokeLinecap="round" transform={`rotate(${ha})`} />
      <line x1={0} y1={6} x2={0} y2={-34} stroke="#1F1D1A" strokeWidth={2.8} strokeLinecap="round" transform={`rotate(${ma})`} />
      <circle r={3.4} fill="#1F1D1A" />
    </svg>
  );
};

/** Hoja manuscrita con su firma y una pluma encima: «se firmó». */
const DocumentQuill: FC<{ size: number; seed: number }> = ({ size, seed }) => {
  const rnd = seeded(seed);
  const rows = Array.from({ length: 15 }, (_, i) => {
    const y = 34 + i * 7.5;
    const x2 = 18 + 82 - rnd() * 14;
    let d = `M18,${y}`;
    for (let x = 18; x < x2; x += 3) d += ` L${x + 3},${(y + (rnd() - 0.5) * 2.2).toFixed(1)}`;
    return <path key={i} d={d} stroke="#6E6A62" strokeWidth={0.9} fill="none" />;
  });
  return (
    <svg width={size} height={size * 1.25} viewBox="0 0 120 150" style={{ overflow: 'visible' }}>
      <rect x={4} y={4} width={108} height={138} fill="#E9E4D8" stroke="#BDB6A8" strokeWidth={1.5} />
      <path d="M20,18 q6,-6 10,0 t10,0 t10,0 t10,0 t10,0 M24,26 q6,-6 10,0 t10,0 t10,0 t10,0" stroke="#4B4740" strokeWidth={1.4} fill="none" />
      {rows}
      <path d="M34,130 q5,-8 9,0 t9,0 t9,0 t9,0" stroke="#2A2724" strokeWidth={2} fill="none" />
      <g transform="translate(78 146) rotate(-42)">
        <path d="M0,0 C 18,-6 52,-14 92,-8 C 60,-2 26,4 0,0 Z" fill="#D9D6CF" stroke="#5A5650" strokeWidth={1.6} />
        <path d="M2,0 L 90,-8" stroke="#5A5650" strokeWidth={1.2} />
        {Array.from({ length: 9 }, (_, i) => (
          <path key={i} d={`M${16 + i * 8},${-1 - i * 0.7} l6,-5`} stroke="#8D8981" strokeWidth={0.9} />
        ))}
      </g>
    </svg>
  );
};

const Pin: FC<{ size: number }> = ({ size }) => (
  <svg width={size} height={size * 1.3} viewBox="0 0 100 130">
    <path d="M50 124 C 46 96 16 78 16 48 A 34 34 0 1 1 84 48 C 84 78 54 96 50 124 Z" fill={RECORTES.mustard} stroke={RECORTES.coast} strokeWidth={6} />
    <circle cx={50} cy={48} r={13} fill={RECORTES.paper} stroke={RECORTES.coast} strokeWidth={5} />
  </svg>
);

const Sticker: FC<{ overlay: OverlayOf<'sticker'> }> = ({ overlay }) => {
  const { time, start, shown } = useShown(overlay.at, overlay.until, 0.25);
  if (time < start || shown <= 0) return null;
  const size = overlay.size ?? 150;
  const hit = pop(time, start);
  const seed = hashText(`${overlay.icon}${overlay.x}${overlay.y}`);
  let body: ReactNode;
  if (overlay.icon === 'clock') body = <ClockFace size={size} time={overlay.time} />;
  else if (overlay.icon === 'document') body = <DocumentQuill size={size} seed={seed} />;
  else if (overlay.icon === 'pin') body = <Pin size={size} />;
  else {
    body = (
      <div style={{ backgroundColor: RECORTES.paper, padding: size * 0.045, clipPath: ragged(seed, 0.35) }}>
        <Img src={staticFile(overlay.src ?? '')} style={{ width: size, display: 'block', filter: 'grayscale(1) contrast(1.12) brightness(1.03)' }} />
      </div>
    );
  }
  return (
    <div
      style={{
        position: 'absolute',
        left: overlay.x * W,
        top: overlay.y * H,
        transform: `translate(-50%, -50%) rotate(${overlay.rotate ?? 0}deg) scale(${hit.scale})`,
        opacity: hit.opacity * shown,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 18,
      }}
    >
      <div style={{ filter: `drop-shadow(0 7px 9px ${RECORTES.shadow})`, lineHeight: 0 }}>{body}</div>
      {overlay.tag ? (
        <div style={{ opacity: progress(time, start + 0.35, 0.3) }}>
          <MustardTag text={overlay.tag} size={30} />
        </div>
      ) : null}
    </div>
  );
};

/* ── Recorte de periódico ────────────────────────────────────────────────── */

const Clipping: FC<{ overlay: OverlayOf<'clipping'> }> = ({ overlay }) => {
  const { time, start, shown } = useShown(overlay.at, overlay.until, 0.25);
  if (time < start || shown <= 0) return null;
  const width = overlay.width ?? 420;
  const hit = pop(time, start);
  const seed = hashText(overlay.headline);
  const rnd = seeded(seed);
  const bodyStyle: CSSProperties = {
    fontFamily: fonts.serif,
    fontSize: Math.max(10, width / 34),
    lineHeight: 1.25,
    color: '#3A3732',
    // un cuerpo corto en tres columnas justificadas queda lleno de huecos: dos columnas, alineado a la izquierda
    textAlign: (overlay.body?.length ?? 400) > 260 ? 'justify' : 'left',
    columnCount: width > 360 && (overlay.body?.length ?? 400) > 260 ? 3 : 2,
    columnGap: 14,
    hyphens: 'auto',
  };
  return (
    <div
      style={{
        position: 'absolute',
        left: overlay.x * W,
        top: overlay.y * H,
        transform: `translate(-50%, -50%) rotate(${overlay.rotate ?? -2}deg) scale(${hit.scale})`,
        opacity: hit.opacity * shown,
        filter: `drop-shadow(0 7px 9px ${RECORTES.shadow})`,
      }}
    >
      <div style={{ width, backgroundColor: '#ECE9E1', clipPath: ragged(seed, 0.5, ['left', 'bottom']), padding: `${width * 0.05}px ${width * 0.055}px ${width * 0.07}px` }}>
        <div style={{ fontFamily: fonts.serif, fontWeight: 800, fontSize: width / 13, lineHeight: 1, textTransform: 'uppercase', color: RECORTES.coast, letterSpacing: '-0.01em' }}>
          {overlay.headline}
        </div>
        {overlay.sub ? (
          <div style={{ fontFamily: fonts.serif, fontStyle: 'italic', fontSize: width / 26, color: '#3A3732', margin: `${width * 0.012}px 0 ${width * 0.025}px` }}>
            {overlay.sub}
          </div>
        ) : null}
        <div style={{ borderTop: `1px solid #8B867D`, paddingTop: width * 0.02 }}>
          {overlay.body ? (
            <div style={bodyStyle}>{overlay.body}</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: width / 70 }}>
              {Array.from({ length: 6 }, (_, i) => (
                <div key={i} style={{ height: width / 90, width: `${70 + rnd() * 30}%`, backgroundColor: '#B7B2A8' }} />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export const recortesOverlays = {
  'fig-card': FigCard,
  ransom: Ransom,
  scribble: Scribble,
  sticker: Sticker,
  clipping: Clipping,
};
