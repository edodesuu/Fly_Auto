import {mapsLink} from './geo.ts';
import {payPerMile, tripPay} from './scoring.ts';
import type {DoubleTrip, LatLng, MarketplaceTrip} from './types.ts';

type StopKey = 'pick_up' | 'drop_off';

function county(trip: MarketplaceTrip, end: StopKey): string {
  return trip.leg[end].location.county?.name ?? '?';
}

function points(...pts: Array<LatLng | null>): LatLng[] {
  return pts.filter((p): p is LatLng => p !== null);
}

function coords(trip: MarketplaceTrip, end: StopKey): LatLng | null {
  return trip.leg[end].location.coordinates;
}

/** Одна строка трипа: ID, время, районы, мили, цена, $/миля, ссылка на маршрут. */
export function formatTrip(trip: MarketplaceTrip): string {
  return [
    trip.trip_id.padEnd(14),
    trip.scheduled_pick_up_timestamp.slice(5, 16),
    `${county(trip, 'pick_up')} → ${county(trip, 'drop_off')}`.padEnd(22),
    `${trip.leg.mileage.toFixed(1)} mi`.padStart(8),
    `$${tripPay(trip).toFixed(2)}`.padStart(8),
    `$${payPerMile(trip).toFixed(2)}/mi`.padStart(10),
    mapsLink(points(coords(trip, 'pick_up'), coords(trip, 'drop_off'))),
  ].join('  ');
}

/** Блок дабл трипа: обе строки и общий маршрут pickup → pickup → drop → drop. */
export function formatDouble(d: DoubleTrip): string {
  const route = points(
    coords(d.first, 'pick_up'),
    coords(d.second, 'pick_up'),
    coords(d.first, 'drop_off'),
    coords(d.second, 'drop_off'),
  );
  return [
    `ДАБЛ $${d.totalPay.toFixed(2)} | pickup-ы ${d.pickupGapMiles.toFixed(1)} mi и ` +
      `${Math.round(d.pickupGapMinutes)} мин, drop-off-ы ${d.dropoffGapMiles.toFixed(1)} mi`,
    '  ' + formatTrip(d.first),
    '  ' + formatTrip(d.second),
    '  общий маршрут: ' + mapsLink(route),
  ].join('\n');
}
