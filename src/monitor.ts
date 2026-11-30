import {formatDouble, formatTrip} from './format.ts';
import {findDoubles, payPerMile} from './scoring.ts';
import {loginSentry} from './sentry-auth.ts';
import {UnauthorizedError, fetchMarketplace} from './sentry-client.ts';

const DAY_MS = 86_400_000;
const seen = new Set<number>();

function nyDate(d: Date): string {
  return d.toLocaleDateString('en-CA', {timeZone: 'America/New_York'});
}

async function tick(auth: string): Promise<void> {
  const now = new Date();
  const trips = await fetchMarketplace(auth, {
    dateMin: nyDate(now),
    dateMax: nyDate(new Date(now.getTime() + DAY_MS)),
  });
  // Время в sentry — нью-йоркское строкой; прошедшие трипы не показываем.
  const nowNy = now.toLocaleString('sv-SE', {timeZone: 'America/New_York'});
  const upcoming = trips.filter((t) => t.scheduled_pick_up_timestamp >= nowNy);
  const fresh = upcoming.filter((t) => !seen.has(t.id));
  fresh.forEach((t) => seen.add(t.id));
  const stamp = now.toLocaleTimeString('ru-RU');
  if (fresh.length === 0) {
    console.log(`[${stamp}] на бирже ${trips.length}, новых нет`);
    return;
  }
  console.log(`\n[${stamp}] на бирже ${trips.length}, новых ${fresh.length}`);

  const freshIds = new Set(fresh.map((t) => t.id));
  const doubles = findDoubles(upcoming).filter(
    (d) => freshIds.has(d.first.id) || freshIds.has(d.second.id),
  );
  if (doubles.length > 0) {
    console.log(`\n=== Дабл трипы (${doubles.length}) ===`);
    doubles.slice(0, 10).forEach((d) => console.log(formatDouble(d)));
  }
  console.log('\n=== Топ новых по $/миле ===');
  [...fresh]
    .sort((a, b) => payPerMile(b) - payPerMile(a))
    .slice(0, 15)
    .forEach((t) => console.log(formatTrip(t)));
}

/** Получает токен: входом по логину/паролю, если они заданы, иначе из SENTRY_AUTH. */
async function obtainToken(): Promise<string | null> {
  const login = process.env['SENTRY_LOGIN'];
  const password = process.env['SENTRY_PASSWORD'];
  if (login && password) {
    const token = await loginSentry(login, password);
    console.log('Вошёл в sentry, получен новый токен');
    return token;
  }
  return process.env['SENTRY_AUTH'] || null;
}

async function main(): Promise<void> {
  let auth = await obtainToken();
  if (!auth) {
    console.error('Нет SENTRY_LOGIN/SENTRY_PASSWORD или SENTRY_AUTH в .env (см. .env.example)');
    process.exitCode = 1;
    return;
  }
  const pollMs = Number(process.env['POLL_SECONDS'] ?? 20) * 1000;
  const once = process.argv.includes('--once');
  for (;;) {
    try {
      try {
        await tick(auth);
      } catch (err) {
        if (!(err instanceof UnauthorizedError) || !process.env['SENTRY_PASSWORD']) throw err;
        auth = (await obtainToken()) ?? auth;
        await tick(auth);
      }
    } catch (err) {
      const hint = err instanceof UnauthorizedError
        ? '. Задай SENTRY_LOGIN и SENTRY_PASSWORD в .env для автовхода'
        : '';
      console.error(`Ошибка опроса: ${err instanceof Error ? err.message : String(err)}${hint}`);
    }
    if (once) return;
    await new Promise((r) => setTimeout(r, pollMs));
  }
}

await main();
