# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Что это

Автоматизация диспетчерской NEMT (медицинские перевозки, Нью-Йорк). Монитор опрашивает биржу свободных трипов
nemt.sentryms.com, ищет дабл трипы и выгодные по $/миле. Официального API у sentry нет — используется
недокументированный REST, найденный в HAR-файлах DevTools. ACM (Access Service Manager, локальное приложение
с расписанием и локациями водителей) закрыт, интеграции с ним пока нет.

## Команды

Основное — Telegram-бот на Python 3.14 + aiogram 3 в `bot/`. Окружение: `.venv` (`python -m venv .venv`, `pip install -r requirements.txt`; `tzdata` нужен на Windows для `ZoneInfo`).

- `.venv/Scripts/python -m bot` — запуск бота (polling + фоновый скан биржи каждые `POLL_SECONDS`)
- `.venv/Scripts/python -m pytest` — тесты; один тест: `-k <имя>`

Старый консольный монитор на TypeScript (`src/`, `npm run monitor`) — предшественник бота, логика та же.

## Архитектура бота

- `sentry.py` — `SentryClient`: вход и перелогин при истёкшей сессии (`_is_session_lost`: 401/403/419/440, «expired», HTML вместо JSON), загрузка биржи → `models.parse_trip`.
- `scanner.py` — `Scanner` держит предстоящие трипы и множество виденных ID; `scan()` возвращает новые трипы и даблы, где участвует новый трип.
- `scoring.py` — `find_groups(min,max)`: для каждого трипа-якоря жадно добирает попутные (`GroupRules`: pickup-ы ≤1.5 mi и 30 мин, drop-off-ы ≤3 mi, ≤4 пассажира), затем непересекающиеся группы — крупнее и дороже первыми. Даблы/триплы/мульти — это `find_groups` с разными размерами; фильтр районов и окна применяется к трипам до поиска (`Scanner.groups`).
- `__main__.py` — `scan_loop` рассылает уведомления всем из `ALLOWED_USER_IDS`, кто не на `/pause`; первый скан только запоминает трипы, без спама.
- `rules.py` — правила «хорошего» трипа (мин. цена по милям; до 20 mi не дольше 30 мин PU→DO), `/big` от $50, ранжирование по $/час.
- `timefilter.py` — окно времени pickup (`/time 8-12` на чат в `BotState.windows`, или в аргументах команды); применяется к уведомлениям и всем командам. Все списки выводятся по времени pickup (`by_time`).
- `counties.py` — сокращения районов (bk, qn, mn, bx, si) для `/top bk qn`.
- `handlers.py` — команды `/help`, `/top`, `/big`, `/time`, `/doubles`, `/status`, `/pause`, `/resume`; `Scanner` и `BotState` приходят через DI диспетчера (`Dispatcher(scanner=..., bot_state=...)`; имя `state` занято FSMContext aiogram).
- `access.py` — allow-list по `ALLOWED_USER_IDS`: в трипах данные пациентов.

Состояние (виденные трипы, паузы) только в памяти: после перезапуска первый скан снова «тихий».

## API sentry (из HAR)

- **Одна сессия на аккаунт**: новый вход тем же логином сразу делает прежний токен недействительным (проверено). Бот и браузер диспетчера под одним логином выбивают друг друга; `RELOGIN_COOLDOWN_SECONDS` не даёт боту перезаходить по кругу. Нужен отдельный логин для бота. Любой живой вход при отладке выбивает запущенного бота.

- Авторизация: заголовок `Authorization: Basic <SENTRY_AUTH>` + `X-Requested-With: XMLHttpRequest`. Значение берётся из DevTools, хранится в `.env` (см. `.env.example`).
- Биржа: `GET /rest/marketplace/trips.json` — фильтры `date_min`, `date_max`, `leg.mileage_min`, `leg.pick_up.location.county.name=*Kings*`, `page`, `page_size`. Цена в `prices.delivery_cost`, координаты в `leg.pick_up/drop_off.location.coordinates`.
- `sort` передавать без знака `+`: `URLSearchParams` кодирует его в `%2B`, сервер отвечает 400.
- Ответ на ~700 трипов идёт ~27 с, поэтому `page_size=1000` одним запросом вместо пагинации.
- Трипы своей компании: `GET /rest/view/transportation_provider_trips_data_active.json?transportation_provider.id=1150`.
- Маршрут трипа: `GET /rest/trips/{id}/route.json?encode_polyline=true` (пробег, `duration` в секундах).
- Время в ответах — нью-йоркское, строкой `YYYY-MM-DD HH:MM:SS`; сравнивается строкой с «сейчас» в `America/New_York`.
- Вход (из JS сайта): `GET /auth/csrf-token` → `POST /auth/start-session` {username,password} → токен в cookie `Ambulette-Rest-Authorization`, он и идёт в `Basic`. Реализовано в `sentry-auth.ts`; при 401 монитор перелогинивается. Возможны captcha (`captcha_required`) и MFA (409 `MultiFactorAuthRequired`) — не поддержаны.
- Запрос Take Trip ещё не найден — нужен HAR с нажатием кнопки.

## ASM (локации водителей)

ASM — .NET-программа в `C:\Access Service Manager`, ходит напрямую в Oracle разработчика (`asm.transintel.com:1521`, схема `MTF`); хост/сервис/логин — из `ASM.exe.Config`, пароль — `ASM_DB_PASSWORD`. Сервер требует Oracle NNE → нужен thick-режим: Oracle Instant Client Basic Light распакован в `vendor/instantclient_*` (не в git; ставить с oracle.com). Логину видны только пакеты схемы `MTF`, таблиц нет — данные читаются функциями-геттерами с REF CURSOR: `PK_DRIVERS.GETDRIVERSLIST(NULL,NULL)` + `PK_CARS.GETCARSLIST(NULL)`, связь по `CAR_ID`, локация — `LAST_KNOWN_LAT/LON`, `LAST_KNOWN_LAT_LON_UPD_DT`. Договорённость с владельцем: **только чтение и без нагрузки** — `bot/asm.py` вызывает лишь геттеры из `ALLOWED_GETTERS` внутри `SET TRANSACTION READ ONLY` + rollback, одно соединение, кэш 60 с.

Назначения водителей — `PK_ROUTES.GETROUTESONDATE(дата, NULL, COMPANY_ID)` (**компанию передавать обязательно**: без неё ~11 тыс. строк всех компаний); там TRIP_ID, DRIVER_ID, ROUTE_ST (DO — высажен), FLAG_CANCEL, но плановых PU/DO и координат нет — они берутся из sentry `transportation_provider_trips_data_active.json` (`SentryClient.fetch_own_trips`) по TRIP_ID. План стартует от DO последнего активного назначенного трипа (`dispatch.route_start`), иначе от локации машины.

`planner.py` — жадная цепочка блоков (группы из `find_groups` + одиночные) от локации водителя в окне времени; время в пути по прямой ×1.3 при 15 mph. `dispatch.py`/`driver_handlers.py` — `/driver`, слежения в `BotState.watches`, пересчёт каждый скан в `replan_watches` (замена при уходе трипа или выигрыше ≥10%); трипы одного плана не предлагаются другим водителям.

`fixer.py` + `dispatch.build_fix` — `/fix`: расписание водителя (активные назначения ASM ∩ трипы компании sentry, цена — `COST` из ASM, т.к. у трипов компании в sentry цены нет), якорь — трип в статусе `PU`; для каждого следующего трипа в окне ищется блок биржи, влезающий в тот же слот (успевает от конца предыдущего и к pickup следующего), замена при выигрыше ≥ max($5, 10%).

`notifier.py` — фоновые задачи скана: уведомления биржи (хорошие трипы — только чатам из `/alerts on`), `replan_watches`, `watch_cancellations` (новые `FLAG_CANCEL=Y` в назначениях ASM; первая проверка тихая).

## Данные

`*.har` и `.env` в `.gitignore`: HAR содержат авторизацию и персональные данные пациентов (HIPAA) — не коммитить и не выводить их содержимое целиком. `context/` — скриншоты ACM.
