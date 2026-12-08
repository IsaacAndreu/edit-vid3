/**
 * Silueta de una región de primer nivel (estado, provincia, comunidad) de Natural Earth admin-1, para pintarla en un
 * mapa (tema «recortes»: Alaska, Texas, Andalucía…). Se baja una vez a .cache.
 *
 *   npm run atlas:data -- state <país en inglés> <región> [id]   → public/atlas-data/shapes/<id>.geojson
 */
import { join } from 'node:path';
import { geoArea } from 'd3-geo';
import { cachedFetch, CACHE, OUT, roundCoords, run, writeJson } from './lib';

const URL = 'https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_1_states_provinces.geojson';
const SOURCE = 'Regiones: Natural Earth admin-1 10m (dominio público), github.com/nvkelso/natural-earth-vector';

type Feature = { type: 'Feature'; properties: Record<string, unknown>; geometry: unknown };

const plain = (s: unknown) => String(s ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();

run(async () => {
  const [country, region, idArg] = process.argv.slice(2);
  if (!country || !region) throw new Error('Uso: atlas:data state <país en inglés> <región> [id]');
  const buf = await cachedFetch(URL, join(CACHE, 'natural-earth', 'ne_10m_admin_1.geojson'));
  const all = (JSON.parse(buf.toString('utf8')) as { features: Feature[] }).features;
  const inCountry = all.filter((f) => plain(f.properties.admin) === plain(country) || plain(f.properties.geonunit) === plain(country));
  if (!inCountry.length) throw new Error(`"${country}" no está en Natural Earth admin-1 (nombre del país en inglés: "United States of America", "Spain"…)`);
  const names = (f: Feature) => [f.properties.name, f.properties.name_en, f.properties.name_es, f.properties.name_alt].map(plain);
  const found = inCountry.find((f) => names(f).includes(plain(region)));
  if (!found) {
    const list = inCountry.map((f) => String(f.properties.name)).sort().join(', ');
    throw new Error(`"${region}" no está en ${country}. Regiones: ${list}`);
  }
  const id = idArg ?? plain(region).replace(/[^a-z0-9]+/g, '-');
  const file = join(OUT, 'shapes', `${id}.geojson`);
  writeJson(file, { type: 'Feature', properties: { name: found.properties.name, source: SOURCE }, geometry: roundCoords(found.geometry, 3) });
  console.log(`${file}: ${String(found.properties.name)}, ≈${(geoArea(found as never) * 6371 ** 2).toFixed(0)} km²`);
});
