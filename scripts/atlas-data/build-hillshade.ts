/**
 * Relieve sombreado de cualquier zona del mundo para ponerlo debajo de un mapa de papel (mapa grabado, mapa entre
 * clips): las montañas se ven como en un atlas impreso y no como un color plano. Sale de las teselas de elevación
 * Terrarium (las mismas de build-region), con la luz de siempre (noroeste, 45°).
 *
 *   npm run atlas:data -- hillshade <id> <lonMin,latMin,lonMax,latMax> [zoom]
 *     → public/atlas-data/hillshade/<id>.png  (gris: blanco = llano o mar, más oscuro = ladera en sombra)
 *       public/atlas-data/hillshade/<id>.json {bounds: [oeste, sur, este, norte], z, source}
 *
 * La imagen está en Mercator web (filas de tesela), así que sus esquinas se colocan proyectando `bounds` con la
 * misma proyección del mapa. Se mezcla en «multiply»: donde es blanca no cambia nada.
 */
import { join } from 'node:path';
import sharp from 'sharp';
import { buildMosaic, ensureDir, lonToTileX, latToTileY, OUT, run, TERRARIUM_SOURCE, writeJson } from './lib';

const MAX_SIDE = 2400;        // píxeles del lado mayor como mucho (zoom automático)

const tileLon = (x: number, z: number) => (x / 2 ** z) * 360 - 180;
const tileLat = (y: number, z: number) => {
  const n = Math.PI - (2 * Math.PI * y) / 2 ** z;
  return (180 / Math.PI) * Math.atan(Math.sinh(n));
};

export const autoZoom = (lonMin: number, latMin: number, lonMax: number, latMax: number) => {
  for (let z = 12; z >= 1; z--) {
    const w = (lonToTileX(lonMax, z) - lonToTileX(lonMin, z) + 1) * 256;
    const h = (latToTileY(latMin, z) - latToTileY(latMax, z) + 1) * 256;
    if (Math.max(w, h) <= MAX_SIDE) return z;
  }
  return 1;
};

run(async () => {
  const [id, bboxArg, zoomArg] = process.argv.slice(2);
  if (!id || !bboxArg || !/^[a-z0-9-]+$/.test(id)) throw new Error('Uso: atlas:data hillshade <id> <lonMin,latMin,lonMax,latMax> [zoom]');
  const bbox = bboxArg.split(',').map(Number);
  if (bbox.length !== 4 || bbox.some((v) => !Number.isFinite(v))) throw new Error(`bbox mal escrito: "${bboxArg}"`);
  const [lonMin, latMin, lonMax, latMax] = bbox;
  if (!(lonMin < lonMax && latMin < latMax && lonMin >= -180 && lonMax <= 180 && latMin >= -85 && latMax <= 85)) {
    throw new Error(`bbox fuera de rango o al revés: ${bboxArg} (oeste,sur,este,norte; latitud ±85)`);
  }
  const z = zoomArg ? Number(zoomArg) : autoZoom(lonMin, latMin, lonMax, latMax);
  if (!Number.isInteger(z) || z < 1 || z > 12) throw new Error(`zoom ${zoomArg}: entre 1 y 12`);
  console.log(`Relieve ${id}: zoom ${z}`);
  const m = await buildMosaic(z, lonMin, lonMax, latMin, latMax);
  const { width: W, height: H, data } = m;

  // metros por píxel de cada fila (Mercator: se encoge con el coseno de la latitud)
  const rowMeters = new Float32Array(H);
  for (let y = 0; y < H; y++) {
    const lat = tileLat(m.y0 + (y + 0.5) / 256, z);
    rowMeters[y] = (40075016 * Math.cos((lat * Math.PI) / 180)) / (256 * 2 ** z);
  }
  const az = (315 * Math.PI) / 180;
  const alt = (45 * Math.PI) / 180;
  const ex = 2.2;                                   // la misma exageración que build-region
  const flat = Math.cos(Math.PI / 4);
  const shadeAt = (step: number) => {
    const out = new Float32Array(W * H);
    for (let y = 0; y < H; y++) {
      const ya = Math.max(0, y - step);
      const yb = Math.min(H - 1, y + step);
      for (let x = 0; x < W; x++) {
        const xa = Math.max(0, x - step);
        const xb = Math.min(W - 1, x + step);
        const dzdx = ((Math.max(0, data[y * W + xb]) - Math.max(0, data[y * W + xa])) * ex) / ((xb - xa) * rowMeters[y]);
        const dzdy = ((Math.max(0, data[yb * W + x]) - Math.max(0, data[ya * W + x])) * ex) / ((yb - ya) * rowMeters[y]);
        const slope = Math.atan(Math.hypot(dzdx, dzdy));
        const aspect = Math.atan2(dzdy, -dzdx);
        out[y * W + x] = Math.cos(Math.PI / 2 - alt) * Math.cos(slope) + Math.sin(Math.PI / 2 - alt) * Math.sin(slope) * Math.cos(az - aspect);
      }
    }
    return out;
  };
  const fine = shadeAt(1);
  const broad = shadeAt(4);
  const gray = Buffer.alloc(W * H);
  const fade = Math.round(Math.min(W, H) * 0.08);  // bordes difuminados a blanco: no se ve el rectángulo de la imagen
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = y * W + x;
      const s = 0.6 * fine[i] + 0.4 * broad[i];
      // sólo la sombra (multiply no aclara): llano y laderas al sol = blanco; lo casi llano también
      const shadow = data[i] <= 0 ? 0 : Math.max(0, Math.min(0.8, (flat - s) * 2.6 - 0.04));
      const edge = Math.min(1, Math.min(x, y, W - 1 - x, H - 1 - y) / fade);
      gray[i] = Math.round(255 * (1 - shadow * edge * edge));
    }
  }
  const dir = join(OUT, 'hillshade');
  ensureDir(dir);
  await sharp(gray, { raw: { width: W, height: H, channels: 1 } }).png({ compressionLevel: 9 }).toFile(join(dir, `${id}.png`));
  const bounds = [tileLon(m.x0, z), tileLat(m.y0 + m.rows, z), tileLon(m.x0 + m.cols, z), tileLat(m.y0, z)].map((v) => Math.round(v * 1e5) / 1e5);
  writeJson(join(dir, `${id}.json`), { id, bounds, z, width: W, height: H, src: `atlas-data/hillshade/${id}.png`, source: TERRARIUM_SOURCE });
  console.log(`→ public/atlas-data/hillshade/${id}.png (${W}×${H}) · límites ${bounds.join(', ')}`);
});
