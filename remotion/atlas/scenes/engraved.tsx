/**
 * atlas-engraved-map (tema «recortes»): mapa grabado en vectores, sin textura. Mercator con cámara por keyframes:
 * mar con rayas horizontales, anillos de agua alrededor de la costa, tierra rayada en diagonal, costa en tinta gruesa
 * algo temblorosa, rejilla discontinua, regiones en mostaza con rayado cruzado, cintas mostaza a máquina, rutas que
 * se trazan y círculos a rotulador. La geografía es Natural Earth (world-atlas) o un GeoJSON de atlas:data.
 */
import type { FC } from 'react';
import { useMemo } from 'react';
import { AbsoluteFill, staticFile } from 'remotion';
import { geoBounds, geoCentroid, geoGraticule, geoInterpolate, geoMercator, geoPath } from 'd3-geo';
import type { GeoPermissibleObjects } from 'd3-geo';
import type { Feature, FeatureCollection, Geometry, MultiLineString } from 'geojson';
import { feature, mesh } from 'topojson-client';
import type { GeometryCollection, Topology } from 'topojson-specification';
import world50 from 'world-atlas/countries-50m.json';
import land50 from 'world-atlas/land-50m.json';
import { drift, ease, progress, reveal } from '../anim';
import { useAtlasTime, useScene, useTheme } from '../context';
import { fonts } from '../fonts';
import { travelOnSphere } from '../geo/sphere';
import { useJsonFiles } from '../geo/useData';
import type { AtlasScene, LonLat } from '../schema';
import { accentOn, RECORTES } from '../theme';
import { sec } from '../time';
import { handEllipse, hashText, MustardTag } from '../overlays/recortes';

type Engraved = Extract<AtlasScene, { type: 'atlas-engraved-map' }>;
type Cam = { center: LonLat; zoom: number };

const W = 1920;
const H = 1080;
const MOVE = 1.8;

const WORLD = world50 as unknown as Topology<{ countries: GeometryCollection<{ name: string }> }>;
const LAND = land50 as unknown as Topology<{ land: GeometryCollection }>;
const landShape = feature(LAND, LAND.objects.land) as unknown as FeatureCollection;
const countries = feature(WORLD, WORLD.objects.countries) as unknown as FeatureCollection<Geometry, { name: string }>;
const borders = mesh(WORLD, WORLD.objects.countries, (a, b) => a !== b) as MultiLineString;

const cameraAt = (keys: { t: number; center: LonLat; zoom: number }[], t: number, start: number, end: number): Cam => {
  let cam: Cam = { center: keys[0].center, zoom: keys[0].zoom };
  for (let i = 1; i < keys.length; i++) {
    if (t <= keys[i].t) break;
    const p = ease(Math.min(1, (t - keys[i].t) / MOVE));
    const to = keys[i];
    cam = {
      center: geoInterpolate(cam.center, to.center)(p) as LonLat,
      zoom: Math.exp(Math.log(cam.zoom) + (Math.log(to.zoom) - Math.log(cam.zoom)) * p),
    };
  }
  return { center: cam.center, zoom: cam.zoom * drift(t - start, end - start, 0.03) };
};

/** Mercator centrado en la cámara: zoom 1 = 360° de longitud a lo ancho del cuadro. */
const projectionFor = (cam: Cam) => {
  const scale = (cam.zoom * W) / (2 * Math.PI);
  const lat = Math.max(-80, Math.min(84, cam.center[1]));
  const y = Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
  return geoMercator()
    .rotate([-cam.center[0], 0])
    .scale(scale)
    .translate([W / 2, H / 2 + y * scale])
    .clipExtent([[-60, -60], [W + 60, H + 60]]);
};

/** Paso de la rejilla según el zoom: siempre 3–6 líneas por pantalla. */
const gridStep = (zoom: number) => {
  const span = 360 / zoom;
  for (const step of [1, 2, 5, 10, 15, 20, 30]) if (span / step <= 7) return step;
  return 30;
};

const RINGS = [34, 23, 13];

/** scripts/atlas-data/build-hillshade.ts: [oeste, sur, este, norte] de la imagen. */
type HillshadeMeta = { bounds: [number, number, number, number]; src: string };

export const EngravedMapScene: FC = () => {
  const { scene, previous, start, end } = useScene() as unknown as { scene: Engraved; previous: AtlasScene | null; start: number; end: number };
  const { tokens } = useTheme();
  const time = useAtlasTime();
  const files = (scene.regions ?? []).filter((r) => r.source).map((r) => r.source as string);
  const shadeFile = scene.hillshade?.source ? [scene.hillshade.source] : [];
  const data = useJsonFiles<Feature>(files);
  const shadeData = useJsonFiles<HillshadeMeta>(shadeFile);
  const keys = useMemo(() => {
    const own = scene.camera.map((c) => ({ t: sec(c.at), center: c.center, zoom: c.zoom }));
    if (scene.enter === 'continuous' && previous?.type === 'atlas-engraved-map') {
      const last = previous.camera[previous.camera.length - 1];
      return [{ t: start, center: last.center, zoom: last.zoom }, ...own.map((k) => ({ ...k, t: Math.max(k.t, start + 0.01) }))];
    }
    return own;
  }, [scene, previous, start]);
  if (!data || !shadeData) return null;

  const cam = cameraAt(keys, time, start, end);
  const projection = projectionFor(cam);
  const path = geoPath(projection);
  type Region = NonNullable<Engraved['regions']>[number];
  /** La silueta donde está en este momento: en su sitio o viajando por la esfera hasta `moveTo` (tamaño real). */
  const placed = <T extends Geometry | Feature | FeatureCollection>(region: Region, geom: T): T => {
    const to = region.moveTo ?? (region.beside ? besideOf(region, geom) : null);
    if (!to) return geom;
    const t0 = region.moveAt ? sec(region.moveAt) : sec(region.at) + 0.8;
    const travel = ease(Math.min(1, Math.max(0, (time - t0) / (region.moveSeconds ?? 1.8))));
    return travel > 0 ? travelOnSphere(geom, to, travel) : geom;
  };
  const P = (ll: LonLat) => projection(ll) ?? [-999, -999];
  const landD = path(landShape as GeoPermissibleObjects) ?? '';
  const step = scene.grid === 0 ? 0 : scene.grid ?? gridStep(cam.zoom);
  const gridD = step ? path(geoGraticule().step([step, step]).extentMajor([[-180, -85], [180, 85]])() as GeoPermissibleObjects) ?? '' : '';
  const bordersD = path(borders as GeoPermissibleObjects) ?? '';
  const sourced = new Map(files.map((f, i) => [f, data[i]]));
  const geomOf = (region: Region) =>
    region.source ? sourced.get(region.source) : countries.features.find((f) => f.properties.name === region.country);
  /** Junto a otra región a su misma latitud: su centroide a la latitud del de la otra, pegado a su lado oeste o este. */
  const besideOf = (region: Region, geom: Geometry | Feature | FeatureCollection): LonLat | null => {
    const other = (scene.regions ?? []).find((r) => r.id === region.beside?.id);
    const otherGeom = other ? geomOf(other) : undefined;
    if (!otherGeom) return null;
    const [[ow, , ], [oe]] = geoBounds(otherGeom as GeoPermissibleObjects);
    const lat = (geoCentroid(otherGeom as GeoPermissibleObjects) as LonLat)[1];
    const [[w], [e]] = geoBounds(geom as GeoPermissibleObjects);
    const ownLat = (geoCentroid(geom as GeoPermissibleObjects) as LonLat)[1];
    const cos = (deg: number) => Math.max(0.05, Math.cos((deg * Math.PI) / 180));
    const half = (((e - w + 360) % 360) * cos(ownLat)) / cos(lat) / 2;      // medio ancho, ya a la nueva latitud
    return region.beside?.side === 'east' ? [oe + half * 1.25, lat] : [ow - half * 1.25, lat];
  };
  const ink = RECORTES.coast;
  const id = `eng-${scene.id.replace(/\W/g, '')}`;
  // relieve sombreado: la imagen está en Mercator web, así que basta con proyectar sus dos esquinas
  const inline = scene.hillshade?.src && scene.hillshade.bounds ? { src: scene.hillshade.src, bounds: scene.hillshade.bounds } : null;
  const shade: HillshadeMeta | undefined = inline ?? shadeData[0];
  const [sx0, sy0] = shade ? P([shade.bounds[0], shade.bounds[3]]) : [0, 0];
  const [sx1, sy1] = shade ? P([shade.bounds[2], shade.bounds[1]]) : [0, 0];

  return (
    <AbsoluteFill>
      <svg width={W} height={H} style={{ position: 'absolute', inset: 0 }}>
        <defs>
          <pattern id={`${id}-sea`} width={12} height={12} patternUnits="userSpaceOnUse">
            <line x1={0} y1={6} x2={12} y2={6} stroke={RECORTES.hatch} strokeWidth={1.1} />
          </pattern>
          <pattern id={`${id}-land`} width={16} height={16} patternUnits="userSpaceOnUse" patternTransform="rotate(-72)">
            <line x1={0} y1={8} x2={16} y2={8} stroke={RECORTES.hatch} strokeWidth={1.2} />
          </pattern>
          <pattern id={`${id}-cross`} width={9} height={9} patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1={0} y1={4.5} x2={9} y2={4.5} stroke={ink} strokeOpacity={0.42} strokeWidth={1} />
            <line x1={4.5} y1={0} x2={4.5} y2={9} stroke={ink} strokeOpacity={0.42} strokeWidth={1} />
          </pattern>
          {/* trazo de plumilla: la costa tiembla un poco */}
          <clipPath id={`${id}-landclip`}>
            <path d={landD} />
          </clipPath>
          <filter id={`${id}-pen`} x="-5%" y="-5%" width="110%" height="110%">
            <feTurbulence type="fractalNoise" baseFrequency="0.035" numOctaves={2} seed={4} />
            <feDisplacementMap in="SourceGraphic" scale={4} />
          </filter>
        </defs>
        <rect width={W} height={H} fill={tokens.bg} />
        <rect width={W} height={H} fill={`url(#${id}-sea)`} />
        {/* anillos de agua: de fuera adentro, una línea y papel liso hasta la siguiente */}
        {RINGS.map((d) => (
          <g key={d}>
            <path d={landD} fill="none" stroke={RECORTES.rings} strokeWidth={2 * d + 2.2} strokeLinejoin="round" />
            <path d={landD} fill="none" stroke={tokens.bg} strokeWidth={2 * d - 0.4} strokeLinejoin="round" />
          </g>
        ))}
        <path d={landD} fill={tokens.land} />
        <path d={landD} fill={`url(#${id}-land)`} />
        {(scene.regions ?? []).map((region) => {
          const p = progress(time, sec(region.at), 0.7);
          if (p <= 0) return null;
          const geom = geomOf(region);
          if (!geom) {
            // un país mal escrito no tumba el vídeo: se avisa y se dibuja el resto
            console.warn(`atlas-engraved-map: «${region.country ?? region.source}» no está en Natural Earth`);
            return null;
          }
          const moved = placed(region, geom);
          const d = path(moved as GeoPermissibleObjects) ?? '';
          const ghost = region.moveTo || region.beside ? path(geom as GeoPermissibleObjects) ?? '' : '';
          const fill = (region.style ?? 'fill') === 'fill';
          return (
            <g key={region.id} opacity={p}>
              {ghost ? <path d={ghost} fill="none" stroke={ink} strokeWidth={2.6} strokeDasharray="9 7" strokeLinejoin="round" /> : null}
              {fill ? <path d={d} fill={RECORTES.mustard} /> : null}
              {fill ? <path d={d} fill={`url(#${id}-cross)`} /> : null}
              <path d={d} fill="none" stroke={ink} strokeWidth={fill ? 3.4 : 5} strokeLinejoin="round" filter={`url(#${id}-pen)`} />
            </g>
          );
        })}
        {shade && sx1 > sx0 && sy1 > sy0 ? (
          <image
            href={staticFile(shade.src)}
            x={sx0}
            y={sy0}
            width={sx1 - sx0}
            height={sy1 - sy0}
            preserveAspectRatio="none"
            clipPath={`url(#${id}-landclip)`}
            opacity={scene.hillshade?.opacity ?? 0.7}
            style={{ mixBlendMode: 'multiply' }}
          />
        ) : null}
        <path d={bordersD} fill="none" stroke={ink} strokeOpacity={0.75} strokeWidth={2.2} strokeDasharray="10 7" />
        <path d={landD} fill="none" stroke={ink} strokeWidth={3.6} strokeLinejoin="round" filter={`url(#${id}-pen)`} />
        {gridD ? <path d={gridD} fill="none" stroke={tokens.grid} strokeWidth={2.2} strokeDasharray="16 9" /> : null}
        {(scene.routes ?? []).map((route) => {
          const p = progress(time, sec(route.at), route.drawSeconds, (x) => x);
          if (p <= 0) return null;
          const pts: LonLat[] = [];
          route.path.forEach((ll, i) => {
            if (i > 0 && route.greatCircle) {
              const inter = geoInterpolate(route.path[i - 1], ll);
              for (let j = 1; j <= 24; j++) pts.push(inter(j / 24) as LonLat);
            } else pts.push(ll);
          });
          const d = pts.map((ll, i) => `${i ? 'L' : 'M'}${P(ll)[0].toFixed(1)},${P(ll)[1].toFixed(1)}`).join('');
          return (
            <path key={route.id} d={d} pathLength={1} fill="none" stroke={accentOn('recortes', route.accent)} strokeWidth={3.4}
                  strokeLinecap="round" strokeDasharray={route.style === 'solid' ? `${ease(p)} 1` : undefined}
                  style={route.style !== 'solid' ? { strokeDasharray: route.style === 'dotted' ? '0.002 0.008' : '0.012 0.008' } : undefined}
                  opacity={route.style === 'solid' ? 1 : ease(p)} />
          );
        })}
        {(scene.points ?? []).map((pt, i) => {
          const r = reveal(time, sec(pt.at), 0.35);
          if (r.opacity <= 0) return null;
          const [x, y] = P(pt.pos);
          return <circle key={`p${i}`} cx={x} cy={y} r={9} fill={ink} stroke={tokens.bg} strokeWidth={3} opacity={r.opacity} />;
        })}
        {(scene.circles ?? []).map((c, i) => {
          const p = progress(time, sec(c.at), 0.6, (v) => v);
          if (p <= 0) return null;
          const [x, y] = P(c.pos);
          return (
            <path key={`c${i}`} d={handEllipse(x, y, c.size * 0.62, c.size * 0.48, hashText(`${c.pos}`))} pathLength={1} fill="none"
                  stroke={ink} strokeWidth={5} strokeLinecap="round" strokeDasharray={1} strokeDashoffset={1 - p} />
          );
        })}
      </svg>
      {(scene.labels ?? []).map((label, i) => {
        const r = label.at ? reveal(time, sec(label.at), 0.6) : { opacity: 1, style: {} };
        if (r.opacity <= 0) return null;
        const [x, y] = P(label.pos);
        const sea = label.style === 'sea';
        const size = label.size ?? (sea ? 30 : 34);
        return (
          <div key={`l${i}`} style={{ position: 'absolute', left: x - 800, width: 1600, top: y - size * 0.6, textAlign: 'center', ...r.style }}>
            <span
              style={{
                fontFamily: fonts.serif,
                fontWeight: sea ? 400 : 500,
                fontStyle: sea ? 'italic' : 'normal',
                fontSize: size,
                letterSpacing: sea ? '0.14em' : '0.3em',
                textTransform: 'uppercase',
                color: sea ? '#3B3833' : '#34312C',
                whiteSpace: 'nowrap',
              }}
            >
              {label.text}
            </span>
          </div>
        );
      })}
      {(scene.points ?? []).map((pt, i) => {
        const r = reveal(time, sec(pt.at) + 0.15, 0.35);
        if (r.opacity <= 0) return null;
        const [x, y] = P(pt.pos);
        return (
          <div key={`pt${i}`} style={{ position: 'absolute', left: x + 18, top: y - 6, ...r.style }}>
            <MustardTag text={pt.name} size={22} />
          </div>
        );
      })}
      {(scene.tags ?? []).map((tag, i) => {
        const r = reveal(time, sec(tag.at), 0.35);
        if (r.opacity <= 0) return null;
        const [x, y] = P(tag.pos);
        return (
          <div key={`t${i}`} style={{ position: 'absolute', left: x, top: y, transform: 'translate(-50%, -50%)' }}>
            <div style={r.style}>
              <MustardTag text={tag.text} size={28} />
            </div>
          </div>
        );
      })}
      {(scene.regions ?? []).map((region) => {
        if (!region.label) return null;
        const r = reveal(time, sec(region.at) + 0.4, 0.6);
        if (r.opacity <= 0) return null;
        const geom = geomOf(region);
        if (!geom) return null;
        const moved = placed(region, geom) as GeoPermissibleObjects;
        const [[x0, y0], [x1, y1]] = path.bounds(moved);
        // el centro de su caja suele caer en tierra para siluetas compactas; para Alaska, el interior
        const [x, y] = path.centroid(moved);
        const cx = Number.isFinite(x) ? x : (x0 + x1) / 2;
        const cy = Number.isFinite(y) ? y : (y0 + y1) / 2;
        const size = Math.max(16, Math.min(40, (x1 - x0) / 14));
        return (
          <div key={`rl${region.id}`} style={{ position: 'absolute', left: cx - 600, width: 1200, top: cy - size * 0.6, textAlign: 'center', ...r.style }}>
            <span style={{ fontFamily: fonts.serif, fontWeight: 500, fontSize: size, letterSpacing: '0.24em', textTransform: 'uppercase', color: RECORTES.coast }}>
              {region.label}
            </span>
          </div>
        );
      })}
    </AbsoluteFill>
  );
};
