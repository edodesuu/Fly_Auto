import type {LatLng} from './types.ts';

const EARTH_RADIUS_MILES = 3958.8;

function toRad(deg: number): number {
  return (deg * Math.PI) / 180;
}

/** Расстояние по прямой между точками, в милях. */
export function haversineMiles(a: LatLng, b: LatLng): number {
  const dLat = toRad(b.lat - a.lat);
  const dLng = toRad(b.lng - a.lng);
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLng / 2) ** 2;
  return 2 * EARTH_RADIUS_MILES * Math.asin(Math.sqrt(h));
}

/** Ссылка на маршрут в Google Maps через все точки по порядку. */
export function mapsLink(points: LatLng[]): string {
  return 'https://www.google.com/maps/dir/' + points.map((p) => `${p.lat},${p.lng}`).join('/');
}
