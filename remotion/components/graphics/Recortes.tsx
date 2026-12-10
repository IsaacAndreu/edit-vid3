/**
 * Una escena del Atlas entre los clips: el mapa grabado (pipeline/recortes.py, graphics.map_style: recortes) o la foto
 * de archivo con la frase (pipeline/frase_foto.py, graphics.photo_phrase), a pantalla completa, con el papel arrugado encima y un fundido corto
 * de entrada y salida para que no corte en seco con el metraje.
 */
import type { FC } from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { EmbeddedAtlasScene } from '../../atlas/embed';
import { PaperTexture } from '../../atlas/layers';
import { themes, type ThemeName } from '../../atlas/theme';
import type { RecortesGraphic } from '../../graphics';

export const Recortes: FC<{ graphic: RecortesGraphic; durationInFrames: number }> = ({ graphic, durationInFrames }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const fade = Math.min(8, Math.floor(durationInFrames / 4));
  const theme: ThemeName = graphic.scene.theme === 'paper' || graphic.scene.theme === 'night' ? graphic.scene.theme : 'recortes';
  const opacity = interpolate(frame, [0, fade, durationInFrames - fade, durationInFrames], [0, 1, 1, 0], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  return (
    <AbsoluteFill style={{ opacity, backgroundColor: themes[theme].bg }}>
      <EmbeddedAtlasScene scene={graphic.scene} durationInFrames={durationInFrames} fps={fps} />
      <PaperTexture theme={theme} />
    </AbsoluteFill>
  );
};
