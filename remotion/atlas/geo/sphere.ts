/** Mover siluetas por la esfera conservando su tamaño real (comparaciones «a la misma latitud»). */
import { geoCentroid, geoInterpolate, geoRotation } from 'd3-geo';
import type { GeoPermissibleObjects } from 'd3-geo';
import type { Feature, FeatureCollection, Geometry } from 'geojson';
import type { LonLat } from '../schema';

/** Mueve una geometría por la esfera para que su centroide caiga en `to`: conserva el tamaño real. */
export const moveOnSphere = (geom: Geometry, from: LonLat, to: LonLat): Geometry => {
  const toOrigin = geoRotation([-from[0], -from[1]]);
  const toTarget = geoRotation([-to[0], -to[1]]).invert;
  const mapCoords = (c: unknown): unknown =>
    typeof (c as number[])[0] === 'number' ? toTarget(toOrigin(c as [number, number])) : (c as unknown[]).map(mapCoords);
  return { ...geom, coordinates: mapCoords((geom as { coordinates: unknown }).coordinates) } as Geometry;
};

type Movable = Geometry | Feature | FeatureCollection;

/**
 * El objeto (geometría, Feature o FeatureCollection) a mitad de viaje (0-1) desde donde está hasta que su centroide
 * cae en `to`, sin cambiar su tamaño real.
 */
export const travelOnSphere = <T extends Movable>(obj: T, to: LonLat, travel: number): T => {
  const from = geoCentroid(obj as GeoPermissibleObjects) as LonLat;
  const at = geoInterpolate(from, to)(travel) as LonLat;
  const move = (o: Movable): Movable => {
    if (o.type === 'FeatureCollection') return { ...o, features: o.features.map((f) => move(f) as Feature) };
    if (o.type === 'Feature') return { ...o, geometry: o.geometry ? (move(o.geometry) as Geometry) : o.geometry };
    if (o.type === 'GeometryCollection') return { ...o, geometries: o.geometries.map((g) => move(g) as Geometry) };
    return moveOnSphere(o, from, at);
  };
  return move(obj) as T;
};
