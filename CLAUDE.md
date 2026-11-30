# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Что это

Автоматизация диспетчерской NEMT (медицинские перевозки, Нью-Йорк). Монитор опрашивает биржу свободных трипов
nemt.sentryms.com, ищет дабл трипы и выгодные по $/миле. Официального API у sentry нет — используется
недокументированный REST, найденный в HAR-файлах DevTools. ACM (Access Service Manager, локальное приложение
с расписанием и локациями водителей) закрыт, интеграции с ним пока нет.

## Команды

Node 22 запускает `.ts` напрямую (type stripping), сборки нет.

- `npm run monitor` — бесконечный опрос (интервал `POLL_SECONDS`, по умолчанию 20 с)
- `npm run once` — один прогон, удобно для живой проверки
- `npm run typecheck` — `tsc` (только проверка, `noEmit`)
- `npm test` — `node:test`; один файл: `node --test test/scoring.test.ts`, один тест: добавить `--test-name-pattern "<имя>"`

Из-за type stripping (`erasableSyntaxOnly`) нельзя `enum`, `namespace`, parameter properties — константы делать union-типами. Импорты — с расширением `.ts`.

## Архитектура

Поток: `sentry-client.ts` (загрузка) → `monitor.ts` (фильтр прошедших и уже виденных) → `scoring.ts` (дабл трипы, $/миля) → `format.ts` (строки консоли со ссылками Google Maps).

## API sentry (из HAR)

- Авторизация: заголовок `Authorization: Basic <SENTRY_AUTH>` + `X-Requested-With: XMLHttpRequest`. Значение берётся из DevTools, хранится в `.env` (см. `.env.example`).
- Биржа: `GET /rest/marketplace/trips.json` — фильтры `date_min`, `date_max`, `leg.mileage_min`, `leg.pick_up.location.county.name=*Kings*`, `page`, `page_size`. Цена в `prices.delivery_cost`, координаты в `leg.pick_up/drop_off.location.coordinates`.
- `sort` передавать без знака `+`: `URLSearchParams` кодирует его в `%2B`, сервер отвечает 400.
- Ответ на ~700 трипов идёт ~27 с, поэтому `page_size=1000` одним запросом вместо пагинации.
- Трипы своей компании: `GET /rest/view/transportation_provider_trips_data_active.json?transportation_provider.id=1150`.
- Маршрут трипа: `GET /rest/trips/{id}/route.json?encode_polyline=true` (пробег, `duration` в секундах).
- Время в ответах — нью-йоркское, строкой `YYYY-MM-DD HH:MM:SS`; сравнивается строкой с «сейчас» в `America/New_York`.
- Вход (из JS сайта): `GET /auth/csrf-token` → `POST /auth/start-session` {username,password} (cookie PHPSESSID) → `GET /auth/user` → `access_token`, он и идёт в `Basic`. Реализовано в `sentry-auth.ts`; при 401 монитор перелогинивается. Возможны captcha (`captcha_required`) и MFA (409 `MultiFactorAuthRequired`) — не поддержаны.
- Запрос Take Trip ещё не найден — нужен HAR с нажатием кнопки.

## Данные

`*.har` и `.env` в `.gitignore`: HAR содержат авторизацию и персональные данные пациентов (HIPAA) — не коммитить и не выводить их содержимое целиком. `context/` — скриншоты ACM.
