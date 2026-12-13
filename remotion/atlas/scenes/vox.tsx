/**
 * Escenas de los explicadores de mapas (10-12, todas opcionales):
 * - atlas-archive-photo: foto de archivo a pantalla completa que se acerca despacio, con una frase del guion que
 *   entra palabra a palabra y la cifra clave resaltada con un trazo del acento.
 * - atlas-climax: la cifra final gigante sobre la escena anterior, con un círculo que late donde importa.
 * El contenido (foto, frase, cifra, posición) llega del storyboard; los colores, de theme.ts.
 */
import type { FC } from 'react';
import { AbsoluteFill, Img, staticFile } from 'remotion';
import { progress, reveal, stampHit } from '../anim';
import { useAtlasTime, useScene, useTheme } from '../context';
import { fonts } from '../fonts';
import { accentOn, PHOTO } from '../theme';
import { sec } from '../time';
import { Mono } from '../ui';
import { useSceneOf } from './text';

/** Las palabras de `text` y cuáles forman `highlight` (la primera aparición, sin distinguir mayúsculas). */
export const phraseWords = (text: string, highlight?: string): { word: string; mark: boolean }[] => {
  const words = text.split(/\s+/).filter(Boolean);
  const target = (highlight ?? '').split(/\s+/).filter(Boolean).map((w) => w.toLowerCase());
  const norm = (w: string) => w.toLowerCase().replace(/[.,;:!?«»"“”()]+$/u, '').replace(/^[«"“(]+/u, '');
  let from = -1;
  if (target.length) {
    for (let i = 0; i + target.length <= words.length && from < 0; i++) {
      if (target.every((t, j) => norm(words[i + j]) === norm(t))) from = i;
    }
  }
  return words.map((word, i) => ({ word, mark: from >= 0 && i >= from && i < from + target.length }));
};

/* ── atlas-archive-photo ─────────────────────────────────────────────────── */

export const ArchivePhotoScene: FC = () => {
  const scene = useSceneOf('atlas-archive-photo');
  const { start, end } = useScene();
  const { name } = useTheme();
  const time = useAtlasTime();
  const [fx, fy] = scene.photo.focus ?? [0.5, 0.45];
  const push = 1 + 0.09 * progress(time, start, Math.max(1, end - start), (t) => t);
  const treatment = scene.photo.treatment ?? (name === 'paper' ? 'sepia' : 'mono');
  const filter = { mono: 'grayscale(1) contrast(1.08)', sepia: 'grayscale(1) sepia(0.45) contrast(1.05)', color: 'none' }[treatment];
  const words = phraseWords(scene.phrase.text, scene.phrase.highlight);
  const t0 = sec(scene.phrase.at);
  const step = scene.phrase.wordSeconds ?? 0.22;
  const mark = accentOn(name, scene.phrase.accent ?? 'amber');
  const markIndex = words.findIndex((w) => w.mark);
  const markDone = markIndex >= 0 ? t0 + (words.filter((w) => w.mark).length + markIndex) * step : 0;
  const credit = reveal(time, start + 0.4);
  return (
    <AbsoluteFill style={{ overflow: 'hidden' }}>
      <Img
        src={staticFile(scene.photo.src)}
        style={{
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          objectFit: 'cover',
          objectPosition: `${fx * 100}% ${fy * 100}%`,
          transform: `scale(${push.toFixed(4)})`,
          transformOrigin: `${fx * 100}% ${fy * 100}%`,
          filter,
        }}
      />
      <AbsoluteFill style={{ background: `linear-gradient(to top, ${PHOTO.shade} 0%, transparent 55%)` }} />
      <div
        style={{
          position: 'absolute',
          left: 120,
          right: 120,
          bottom: 150,
          fontFamily: fonts.serif,
          fontWeight: 600,
          fontSize: scene.phrase.size ?? 76,
          lineHeight: 1.18,
          color: PHOTO.text,
          display: 'flex',
          flexWrap: 'wrap',
          columnGap: '0.28em',
        }}
      >
        {words.map((w, i) => {
          const r = reveal(time, t0 + i * step, 0.28);
          const swipe = w.mark ? progress(time, markDone - 0.1, 0.45) : 0;
          return (
            <span key={i} style={{ ...r.style, position: 'relative', color: w.mark && swipe > 0.5 ? PHOTO.markInk : undefined }}>
              {w.mark ? (
                <span
                  style={{
                    position: 'absolute',
                    left: '-0.15em',
                    right: '-0.15em',
                    top: '0.12em',
                    bottom: '0.02em',
                    background: mark,
                    transform: `scaleX(${swipe.toFixed(3)}) rotate(-1deg)`,
                    transformOrigin: 'left center',
                    zIndex: -1,
                  }}
                />
              ) : null}
              <span style={{ position: 'relative' }}>{w.word}</span>
            </span>
          );
        })}
      </div>
      {scene.photo.credit ? (
        <div style={{ position: 'absolute', right: 72, bottom: 64, ...credit.style }}>
          <Mono size={18} color={PHOTO.credit}>
            {scene.photo.credit}
          </Mono>
        </div>
      ) : null}
    </AbsoluteFill>
  );
};

/* ── atlas-climax ────────────────────────────────────────────────────────── */

export const ClimaxScene: FC = () => {
  const scene = useSceneOf('atlas-climax');
  const { name, tokens } = useTheme();
  const time = useAtlasTime();
  const at = sec(scene.at);
  const hit = stampHit(time, at);
  const [rx, ry] = scene.ring?.pos ?? [0.5, 0.5];
  const ringColor = accentOn(name, scene.accent ?? 'danger');
  const since = time - at;
  // tres latidos de un segundo; cada uno es un anillo que crece y se apaga
  const rings = [0, 1, 2].map((k) => {
    const t = since - 0.15 - k * 1.0;
    if (t < 0 || t > 1.2) return null;
    const p = t / 1.2;
    return { r: (scene.ring?.size ?? 140) * (0.6 + 1.4 * p), o: 0.9 * (1 - p) };
  });
  const kicker = reveal(time, at - 0.35);
  const sub = reveal(time, at + 0.5);
  return (
    <AbsoluteFill>
      {scene.ring ? (
        <svg width={1920} height={1080} style={{ position: 'absolute', inset: 0 }}>
          <circle
            cx={rx * 1920}
            cy={ry * 1080}
            r={(scene.ring.size ?? 140) * 0.35}
            fill="none"
            stroke={ringColor}
            strokeWidth={6}
            opacity={progress(time, at, 0.3)}
          />
          {rings.map((g, k) =>
            g ? <circle key={k} cx={rx * 1920} cy={ry * 1080} r={g.r} fill="none" stroke={ringColor} strokeWidth={5} opacity={g.o} /> : null,
          )}
        </svg>
      ) : null}
      <AbsoluteFill style={{ justifyContent: 'center', alignItems: 'center', flexDirection: 'column' }}>
        {scene.kicker ? (
          <div style={kicker.style}>
            <Mono size={30} color={tokens.ink} tracking="0.22em" style={{ background: tokens.bg, padding: '6px 16px' }}>
              {scene.kicker}
            </Mono>
          </div>
        ) : null}
        <div
          style={{
            opacity: hit.opacity,
            transform: `scale(${hit.scale.toFixed(3)})`,
            fontFamily: fonts.serif,
            fontWeight: 700,
            fontSize: scene.size ?? 300,
            lineHeight: 1,
            color: accentOn(name, scene.accent ?? 'danger'),
            WebkitTextStroke: `14px ${tokens.bg}`,
            paintOrder: 'stroke fill',
            textShadow: `0 8px 40px ${tokens.bg}`,
            whiteSpace: 'nowrap',
          }}
        >
          {scene.value}
        </div>
        {scene.sub ? (
          <div style={{ ...sub.style, marginTop: 18 }}>
            <Mono size={34} color={tokens.ink} tracking="0.16em" style={{ background: tokens.bg, padding: '6px 16px' }}>
              {scene.sub}
            </Mono>
          </div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
