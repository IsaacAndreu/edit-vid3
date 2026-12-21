import type { FC, ReactNode } from 'react';
import type { Graphic } from '../../graphics';
import { Afirmacion, Circulo, Ficha, Lista, Prueba } from './Argument';
import { Chart } from './Chart';
import { Compare } from './Compare';
import { Kinetic } from './Kinetic';
import { MapScene } from './MapScene';
import { RankCard } from './RankCard';
import { SpecCard } from './SpecCard';
import { TimelineScene } from './Timeline';
import { BannedCard } from './BannedCard';
import { Press } from './Press';
import { Article } from './Article';
import { SatelliteZoom } from './SatelliteZoom';
import { QuoteOverlay } from './QuoteOverlay';
import { RulePage } from './RulePage';
import { Cita } from './Cita';
import { Score } from './Score';
import { Split } from './Split';
import { Spotlight } from './Spotlight';
import { Replay } from './Replay';
import { Standings } from './Standings';
import { Strobe } from './Strobe';
import { PlayerCard } from './PlayerCard';
import { Podium } from './Podium';
import { Plazo } from './Plazo';
import { Puntos } from './Puntos';
import { Calendar } from './Calendar';
import { Lineup } from './Lineup';
import { Cambio } from './Cambio';
import { Race } from './Race';
import { Scale } from './Scale';
import { Iceberg } from './Iceberg';
import { Receipt } from './Receipt';
import { TierList } from './TierList';
import { Search } from './Search';
import { Marker } from './Marker';
import { Lens } from './Lens';
import { Scroll } from './Scroll';
import { News } from './News';
import { Poster } from './Poster';
import { PinMap } from './PinMap';
import { Earth3D } from './Earth3D';
import { Bars3D } from './Bars3D';
import { Board } from './Board';
import { Stickman } from './Stickman';
import { CineScene } from './CineScene';
import { Atlas } from './Atlas';
import { Recortes } from './Recortes';
import { MapStory } from './MapStory';
import { SimScene } from './SimScene';
import { Post } from './Post';
import { Gps, Phone, Wanted } from './Game';
import { GraphicFrame } from './GraphicFrame';
import { ClipInsert, SceneInsert } from './Insert';
import { Grain } from './Paper';
import { AbsoluteFill, interpolate, useCurrentFrame } from 'remotion';

// The paper graphics bring their own look (texture, light, camera): a plain fade instead of the channel's pack
const PAPER = new Set(['search', 'marker', 'lens', 'scroll', 'news', 'poster', 'board', 'post']);

const Fade: FC<{ durationInFrames: number; children: ReactNode }> = ({ durationInFrames, children }) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 6, durationInFrames - 6, durationInFrames], [0, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  return <AbsoluteFill style={{ opacity }}>{children}</AbsoluteFill>;
};

/** Full-screen animated graphic of any kind, brought in and out the channel's way (GraphicFrame). */
export const GraphicScene: FC<{ graphic: Graphic; durationInFrames: number; seed?: string }> = ({ graphic, durationInFrames, seed }) =>
  graphic.type === 'scene' ? (
    // a ready-made scene of templates/ (the editor's «Recursos»): it brings its own entrance
    <SceneInsert graphic={graphic} durationInFrames={durationInFrames} />
  ) : graphic.type === 'clip' ? (
    <ClipInsert graphic={graphic} durationInFrames={durationInFrames} />
  ) : graphic.type === 'cine' ? (
    <CineScene graphic={graphic} durationInFrames={durationInFrames} />
  ) : graphic.type === 'atlas' ? (
    <Atlas graphic={graphic} durationInFrames={durationInFrames} />
  ) : graphic.type === 'recortes' ? (
    // el mapa grabado entre los clips: trae su propio fundido y su papel
    <Recortes graphic={graphic} durationInFrames={durationInFrames} />
  ) : graphic.type === 'mapa' ? (
    <MapStory graphic={graphic} durationInFrames={durationInFrames} />
  ) : graphic.type === 'stickman' ? (
    // a drawn scene per shot: hard cuts from one to the next, like footage
    <Stickman graphic={graphic} durationInFrames={durationInFrames} />
  ) : graphic.type === 'sim' ? (
    // one continuous simulation under the shots of a world: no entrance, the camera and panels change with the voice
    <SimScene graphic={graphic} durationInFrames={durationInFrames} />
  ) : graphic.type === 'quote' ? (
    // subtitles over a real statement: no entrance, the clip itself is the picture
    <QuoteOverlay graphic={graphic} durationInFrames={durationInFrames} />
  ) : PAPER.has(graphic.type) || (graphic.type === 'map' && graphic.style === 'pins') ? (
    <Fade durationInFrames={durationInFrames}>
      <GraphicBody graphic={graphic} durationInFrames={durationInFrames} />
    </Fade>
  ) : (
    <GraphicFrame durationInFrames={durationInFrames} seed={seed || graphic.type} over={graphic.type === 'kinetic' && !graphic.board}>
      <GraphicBody graphic={graphic} durationInFrames={durationInFrames} />
      {/* a little film grain on every graphic: flat vector screens read as cheap next to the footage */}
      <Grain opacity={0.07} id={`grain-${seed || graphic.type}`} />
    </GraphicFrame>
  );

const GraphicBody: FC<{ graphic: Graphic; durationInFrames: number }> = ({ graphic, durationInFrames }) => {
  switch (graphic.type) {
    case 'map':
      return graphic.globe && graphic.earth ? (
        <Earth3D graphic={graphic} durationInFrames={durationInFrames} />
      ) : graphic.style === 'pins' && (graphic.points || []).length ? (
        <PinMap graphic={graphic} durationInFrames={durationInFrames} />
      ) : (
        <MapScene graphic={graphic} durationInFrames={durationInFrames} />
      );
    case 'search':
      return <Search graphic={graphic} durationInFrames={durationInFrames} />;
    case 'marker':
      return <Marker graphic={graphic} durationInFrames={durationInFrames} />;
    case 'lens':
      return <Lens graphic={graphic} durationInFrames={durationInFrames} />;
    case 'scroll':
      return <Scroll graphic={graphic} durationInFrames={durationInFrames} />;
    case 'news':
      return <News graphic={graphic} durationInFrames={durationInFrames} />;
    case 'poster':
      return <Poster graphic={graphic} durationInFrames={durationInFrames} />;
    case 'board':
      return <Board graphic={graphic} durationInFrames={durationInFrames} />;
    case 'post':
      return <Post graphic={graphic} durationInFrames={durationInFrames} />;
    case 'circulo':
      return <Circulo graphic={graphic} durationInFrames={durationInFrames} />;
    case 'ficha':
      return <Ficha graphic={graphic} durationInFrames={durationInFrames} />;
    case 'prueba':
      return <Prueba graphic={graphic} durationInFrames={durationInFrames} />;
    case 'afirmacion':
      return <Afirmacion graphic={graphic} durationInFrames={durationInFrames} />;
    case 'lista':
      return <Lista graphic={graphic} durationInFrames={durationInFrames} />;
    case 'wanted':
      return <Wanted graphic={graphic} durationInFrames={durationInFrames} />;
    case 'phone':
      return <Phone graphic={graphic} durationInFrames={durationInFrames} />;
    case 'gps':
      return <Gps graphic={graphic} durationInFrames={durationInFrames} />;
    case 'rank':
      return <RankCard graphic={graphic} durationInFrames={durationInFrames} />;
    case 'compare':
      return <Compare graphic={graphic} durationInFrames={durationInFrames} />;
    case 'chart':
      return graphic.three && graphic.chart === 'bar' ? (
        <Bars3D graphic={graphic} durationInFrames={durationInFrames} />
      ) : <Chart graphic={graphic} durationInFrames={durationInFrames} />;
    case 'timeline':
      return <TimelineScene graphic={graphic} durationInFrames={durationInFrames} />;
    case 'specs':
      return <SpecCard graphic={graphic} durationInFrames={durationInFrames} />;
    case 'kinetic':
      return <Kinetic graphic={graphic} durationInFrames={durationInFrames} />;
    case 'score':
      return <Score graphic={graphic} durationInFrames={durationInFrames} />;
    case 'satellite':
      return <SatelliteZoom graphic={graphic} durationInFrames={durationInFrames} />;
    case 'article':
      return <Article graphic={graphic} durationInFrames={durationInFrames} />;
    case 'press':
      return <Press graphic={graphic} durationInFrames={durationInFrames} />;
    case 'rule':
      return <RulePage graphic={graphic} durationInFrames={durationInFrames} />;
    case 'cita':
      return <Cita graphic={graphic} durationInFrames={durationInFrames} />;
    case 'split':
      return <Split graphic={graphic} durationInFrames={durationInFrames} />;
    case 'banned':
      return <BannedCard graphic={graphic} durationInFrames={durationInFrames} />;
    case 'spotlight':
      return <Spotlight graphic={graphic} durationInFrames={durationInFrames} />;
    case 'strobe':
      return <Strobe graphic={graphic} durationInFrames={durationInFrames} />;
    case 'replay':
      return <Replay graphic={graphic} durationInFrames={durationInFrames} />;
    case 'standings':
      return <Standings graphic={graphic} durationInFrames={durationInFrames} />;
    case 'podium':
      return <Podium graphic={graphic} durationInFrames={durationInFrames} />;
    case 'plazo':
      return <Plazo graphic={graphic} durationInFrames={durationInFrames} />;
    case 'puntos':
      return <Puntos graphic={graphic} durationInFrames={durationInFrames} />;
    case 'calendar':
      return <Calendar graphic={graphic} durationInFrames={durationInFrames} />;
    case 'lineup':
      return <Lineup graphic={graphic} durationInFrames={durationInFrames} />;
    case 'cambio':
      return <Cambio graphic={graphic} durationInFrames={durationInFrames} />;
    case 'race':
      return <Race graphic={graphic} durationInFrames={durationInFrames} />;
    case 'card':
      return <PlayerCard graphic={graphic} durationInFrames={durationInFrames} />;
    case 'scale':
      return <Scale graphic={graphic} durationInFrames={durationInFrames} />;
    case 'tier':
      return <TierList graphic={graphic} durationInFrames={durationInFrames} />;
    case 'iceberg':
      return <Iceberg graphic={graphic} durationInFrames={durationInFrames} />;
    case 'receipt':
      return <Receipt graphic={graphic} durationInFrames={durationInFrames} />;
    default:
      return null;
  }
};
