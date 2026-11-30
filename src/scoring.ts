import {haversineMiles} from './geo.ts';
import type {DoubleTrip, LatLng, MarketplaceTrip} from './types.ts';

/** Пороги поиска дабл трипов. */
export interface DoubleRules {
  maxPickupMiles: number;
  maxPickupMinutes: number;
  maxDropoffMiles: number;
}

/** Пороги по умолчанию: pickup-ы рядом, в пределах получаса, едут в одну сторону. */
export const DEFAULT_DOUBLE_RULES: DoubleRules = {
  maxPickupMiles: 1.5,
  maxPickupMinutes: 30,
  maxDropoffMiles: 3,
};

/** Оплата трипа в долларах (0, если цены нет). */
export function tripPay(trip: MarketplaceTrip): number {
  return trip.prices?.delivery_cost ?? 0;
}

/** Доллары за милю; 0 при нулевом пробеге. */
export function payPerMile(trip: MarketplaceTrip): number {
  return trip.leg.mileage > 0 ? tripPay(trip) / trip.leg.mileage : 0;
}

function pickupMs(trip: MarketplaceTrip): number {
  return Date.parse(trip.scheduled_pick_up_timestamp.replace(' ', 'T'));
}

interface Located {
  trip: MarketplaceTrip;
  pick: LatLng;
  drop: LatLng;
  at: number;
}

function locate(trip: MarketplaceTrip): Located | null {
  const pick = trip.leg.pick_up.location.coordinates;
  const drop = trip.leg.drop_off.location.coordinates;
  return pick && drop ? {trip, pick, drop, at: pickupMs(trip)} : null;
}

/** Находит пары трипов с близкими pickup по месту и времени и близкими drop-off. */
export function findDoubles(
  trips: MarketplaceTrip[],
  rules: DoubleRules = DEFAULT_DOUBLE_RULES,
): DoubleTrip[] {
  const usable = trips
    .map(locate)
    .filter((x): x is Located => x !== null)
    .sort((a, b) => a.at - b.at);
  const result: DoubleTrip[] = [];
  for (let i = 0; i < usable.length; i++) {
    for (let j = i + 1; j < usable.length; j++) {
      const a = usable[i];
      const b = usable[j];
      const minutes = (b.at - a.at) / 60000;
      if (minutes > rules.maxPickupMinutes) break;
      const pickGap = haversineMiles(a.pick, b.pick);
      if (pickGap > rules.maxPickupMiles) continue;
      const dropGap = haversineMiles(a.drop, b.drop);
      if (dropGap > rules.maxDropoffMiles) continue;
      result.push({
        first: a.trip,
        second: b.trip,
        pickupGapMiles: pickGap,
        pickupGapMinutes: minutes,
        dropoffGapMiles: dropGap,
        totalPay: tripPay(a.trip) + tripPay(b.trip),
      });
    }
  }
  return result.sort((x, y) => y.totalPay - x.totalPay);
}
