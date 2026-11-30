/** Точка с координатами. */
export interface LatLng {
  lat: number;
  lng: number;
}

/** Адрес pickup/drop-off из ответа marketplace. */
export interface TripStop {
  location: {
    street_address: string | null;
    city: string | null;
    county: {name: string} | null;
    coordinates: LatLng | null;
  };
  time: string;
}

/** Цены трипа на бирже. */
export interface TripPrices {
  delivery_cost: number | null;
  driver_incentives: number | null;
  gross_price: number | null;
}

/** Трип с биржи sentry (только используемые поля). */
export interface MarketplaceTrip {
  id: number;
  trip_id: string;
  date: string;
  scheduled_pick_up_timestamp: string;
  scheduled_drop_off_timestamp: string | null;
  leg: {
    mileage: number;
    passenger_count?: number;
    service_level: {code: string} | null;
    required_vehicle_capacity: {wc_seat_count: number} | null;
    pick_up: TripStop;
    drop_off: TripStop;
  };
  prices: TripPrices | null;
}

/** Пара трипов, которую можно везти одной машиной. */
export interface DoubleTrip {
  first: MarketplaceTrip;
  second: MarketplaceTrip;
  pickupGapMiles: number;
  pickupGapMinutes: number;
  dropoffGapMiles: number;
  totalPay: number;
}
