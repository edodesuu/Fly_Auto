import assert from 'node:assert/strict';
import {test} from 'node:test';

import {haversineMiles} from '../src/geo.ts';
import {findDoubles, payPerMile} from '../src/scoring.ts';
import type {LatLng, MarketplaceTrip} from '../src/types.ts';

function trip(id: number, at: string, pick: LatLng, drop: LatLng, cost: number, miles: number): MarketplaceTrip {
  const stop = (c: LatLng) => ({
    location: {street_address: null, city: null, county: {name: 'Kings'}, coordinates: c},
    time: at.slice(11),
  });
  return {
    id,
    trip_id: `T-${id}`,
    date: at.slice(0, 10),
    scheduled_pick_up_timestamp: at,
    scheduled_drop_off_timestamp: null,
    leg: {mileage: miles, service_level: null, required_vehicle_capacity: null, pick_up: stop(pick), drop_off: stop(drop)},
    prices: {delivery_cost: cost, driver_incentives: 5, gross_price: null},
  };
}

const BROOKLYN = {lat: 40.69521, lng: -73.91033};
const NEAR_BROOKLYN = {lat: 40.699, lng: -73.915};
const BRONX = {lat: 40.86368, lng: -73.82185};
const NEAR_BRONX = {lat: 40.87, lng: -73.83};
const STATEN = {lat: 40.58, lng: -74.15};

test('haversineMiles: Бруклин–Бронкс около 12 миль', () => {
  const d = haversineMiles(BROOKLYN, BRONX);
  assert.ok(d > 11 && d < 13, `получили ${d}`);
});

test('payPerMile делит цену на мили и не падает на нуле', () => {
  assert.equal(payPerMile(trip(1, '2026-11-30 08:00:00', BROOKLYN, BRONX, 40, 10)), 4);
  assert.equal(payPerMile(trip(2, '2026-11-30 08:00:00', BROOKLYN, BRONX, 40, 0)), 0);
});

test('findDoubles склеивает близкие трипы и отбрасывает далёкие', () => {
  const a = trip(1, '2026-11-30 08:00:00', BROOKLYN, BRONX, 30, 12);
  const b = trip(2, '2026-11-30 08:15:00', NEAR_BROOKLYN, NEAR_BRONX, 35, 12);
  const otherWay = trip(3, '2026-11-30 08:10:00', NEAR_BROOKLYN, STATEN, 50, 15);
  const tooLate = trip(4, '2026-11-30 10:00:00', NEAR_BROOKLYN, NEAR_BRONX, 50, 12);
  const doubles = findDoubles([tooLate, otherWay, b, a]);
  assert.equal(doubles.length, 1);
  assert.equal(doubles[0].first.id, 1);
  assert.equal(doubles[0].second.id, 2);
  assert.equal(doubles[0].totalPay, 65);
});
