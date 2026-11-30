import type {MarketplaceTrip} from './types.ts';

const BASE_URL = 'https://nemt.sentryms.com/rest/marketplace/trips.json';
// Сервер отдаёт до ~700 трипов за ~30 с; одна большая страница быстрее пагинации.
const PAGE_SIZE = 1000;
const EXPAND = [
  'leg.service_level',
  'leg.trip_reason',
  'leg.pick_up.location.county',
  'leg.pick_up.location.time_zone',
  'leg.drop_off.location.county',
  'leg.drop_off.location.time_zone',
].join(',');

/** Токен сессии отклонён сервером (401). */
export class UnauthorizedError extends Error {
  constructor() {
    super('sentry: 401 — токен сессии устарел');
  }
}

/** Фильтры запроса к бирже. */
export interface MarketplaceQuery {
  dateMin: string;
  dateMax: string;
  minMileage?: number;
}

/** Загружает все страницы биржи свободных трипов. */
export async function fetchMarketplace(
  auth: string,
  query: MarketplaceQuery,
): Promise<MarketplaceTrip[]> {
  const all: MarketplaceTrip[] = [];
  for (let page = 1; ; page++) {
    const params = new URLSearchParams({
      expand: EXPAND,
      page_size: String(PAGE_SIZE),
      page_count: '1',
      page: String(page),
      date_min: query.dateMin,
      date_max: query.dateMax,
      sort: 'scheduled_pick_up_timestamp',
    });
    if (query.minMileage !== undefined) {
      params.set('leg.mileage_min', query.minMileage.toFixed(2));
    }
    const res = await fetch(`${BASE_URL}?${params}`, {
      headers: {
        'Authorization': `Basic ${auth}`,
        'X-Requested-With': 'XMLHttpRequest',
        'Accept': 'application/json',
      },
    });
    if (res.status === 401) {
      throw new UnauthorizedError();
    }
    if (!res.ok) {
      throw new Error(`sentry ответил ${res.status} ${res.statusText}`);
    }
    const body: unknown = await res.json();
    if (!Array.isArray(body)) {
      throw new Error('sentry вернул не массив трипов');
    }
    const trips: MarketplaceTrip[] = body;
    all.push(...trips);
    if (trips.length < PAGE_SIZE) return all;
  }
}
