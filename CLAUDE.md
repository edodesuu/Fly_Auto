# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Что это

Автоматизация диспетчерской NEMT (медицинские перевозки, Нью-Йорк, компания Lets Fly). Telegram-бот:
- опрашивает биржу свободных трипов nemt.sentryms.com (официального API нет — недокументированный REST из HAR);
- ищет даблы/триплы/мульти и выгодные трипы;
- читает водителей, их локации и назначения из ASM (Access Service Manager) и строит/чинит им расписание (`/driver`, `/fix`).

Брать трипы бот не умеет — запрос Take Trip не найден (нужен HAR с нажатием кнопки).

## Команды

Python 3.14 + aiogram 3, окружение `.venv` (`python -m venv .venv`, `pip install -r requirements.txt`; `tzdata` нужен на Windows для `ZoneInfo`).

- `.venv/Scripts/python -m bot` — запуск бота (polling + фоновый скан каждые `POLL_SECONDS`)
- `.venv/Scripts/python -m pytest` — тесты; один: `-k <имя>`
- `.venv/Scripts/python -m pyflakes bot tests` — линт

`src/`, `test/`, `package.json` — старый консольный монитор на TypeScript, предшественник бота; не развивается.

## Архитектура

Данные: **биржа sentry** (свободные трипы) + **трипы компании в sentry** (плановые PU/DO и координаты взятых) + **ASM** (водители, GPS машин, назначения, статусы, цены `COST`). Связь sentry↔ASM — по `trip_id` вида `STY-9315789-B`.

- `sentry.py` — `SentryClient`: вход, перелогин при истёкшей сессии (`_is_session_lost`), `fetch_marketplace`, `fetch_own_trips` → `models.parse_trip`.
- `scanner.py` — `Scanner`: предстоящие трипы биржи, виденные ID, кэш трипов компании; `groups()` фильтрует районы/окно **до** поиска групп.
- `scoring.py` — `find_groups(min,max)`: жадно от трипа-якоря добирает попутные по `GroupRules` (pickup-ы ≤1.5 mi и 30 мин, drop-off-ы ≤3 mi, ≤4 пассажира), затем непересекающиеся группы — крупнее/дороже первыми. Даблы/триплы/мульти — один алгоритм с разными размерами.
- `travel.py` + `travel_model.json` — **фактическое** время в пути: медианы «час × мили» по реальным PU/DO 71 тыс. одиночных трипов архива, поправка на пару районов, ожидание на pickup. Перегоны (`drive_minutes`) — по прямой дистанции, блоки групп (`block_minutes`) — pickup-ы по расписанию + drop-off-ы ближайшим. Пересборка: `.venv/Scripts/python scripts/build_travel_model.py`. План брокера ошибается в среднем на ~10 мин, модель — на ~6.
- `rules.py` — «хороший» одиночный трип от $50/ч занятости (и не дешевле минимума по милям), группа — от $70/ч на весь блок, `/big` от $50, ранжирование по $/час. Цель смены 10–12 ч — $400+.
- `planner.py` — `/driver`: жадная цепочка блоков (группы + одиночные) от стартовой точки в окне по $/минуту занятости (порожняк + ожидание + блок); время — из `travel`. План показывает $/ч и прогноз смены.
- `fixer.py` — `/fix`: для каждого назначенного трипа после якоря (статус `PU`) ищет блок биржи, влезающий в тот же слот и начинающийся не дальше ±45 мин от убираемого трипа; замена при выигрыше ≥ max($5, 10%).
- `finder.py` — `/find`: «здесь и сейчас» — от GPS (или DO трипа в пути) блоки биржи с pickup в ближайший час, успевающие к следующему назначенному, топ-5 по $/мин (`planner.reach`).
- `day.py` — `/calc` (доход за день: выполнено + в пути + впереди в смене, Route Cost из ASM), `/find` и `/reimagine` (новое расписание `plan_route` от конца трипа OR/PU, назначенные трипы — кандидаты наравне с биржей; что снять, что взять).
- `dispatch.py` — склейка ASM + sentry + planner/fixer: `route_start` (план от DO последнего активного назначенного трипа, иначе от GPS), `build_fix`, тексты.
- `notifier.py` — фон каждого скана: уведомления биржи (новые триплы/мульти от $70/ч, даблы — только по `/doubles`; хорошие трипы — только чатам из `/alerts on`), `replan_watches` (замена плана при уходе трипа или выигрыше ≥10%), `watch_cancellations` (новые отмены в ASM). Первая проверка после старта всегда «тихая».
- `steal.py`, `steal_handlers.py` — `/steal [HH[:MM]]`: свободные (status AVAILABLE) трипы triplink с pickup от «сейчас» NY (или от времени) на час — PU/DO, мили, адреса, пассажир, телефон; каждый скан сверяет окно и пишет «уже забрали» о трипах, ушедших из свободных.
- `handlers.py`, `driver_handlers.py` — команды; `__main__.py` — сборка и `scan_loop`.
- DI через `Dispatcher(scanner=..., bot_state=..., asm=..., provider_id=...)`. Имя параметра `state` нельзя — занято FSMContext aiogram (есть тест).
- `access.py` — allow-list по `ALLOWED_USER_IDS`: в трипах данные пациентов.
- `BotState` (паузы, окна `/time`, слежения `/driver`, `/alerts`, снимок отмен) только в памяти.

## API sentry

- **Одна сессия на аккаунт**: новый вход тем же логином сразу убивает прежний токен. Бот и браузер диспетчера под одним логином выбивают друг друга (`RELOGIN_COOLDOWN_SECONDS` гасит перезаходы по кругу). **Любой живой вход при отладке выбивает запущенного бота** — не логиниться в sentry без нужды.
- Вход: `GET /auth/csrf-token` → `POST /auth/start-session` {username,password} → токен в cookie `Ambulette-Rest-Authorization`, дальше `Authorization: Basic <токен>` + `X-Requested-With: XMLHttpRequest`. Captcha/MFA бот не проходит: при `captcha_required` 15 мин не пробует входить, шлёт предупреждение, токен из браузера (cookie `Ambulette-Rest-Authorization`) принимает команда `/token` — тогда бот и браузер работают в одной сессии.
- Биржа: `GET /rest/marketplace/trips.json` (`date_min`, `date_max`, `leg.mileage_min`, `leg.pick_up.location.county.name=*Kings*`…). Цена — `prices.delivery_cost`. ~700 трипов отдаются ~27 с, поэтому `page_size=1000` одним запросом.
- Трипы компании: `GET /rest/view/transportation_provider_trips_data_active.json?transportation_provider.id=<SENTRY_PROVIDER_ID>` — цен там нет.
- `sort` без `+`: закодированный `%2B` → 400.
- Время — нью-йоркское строкой `YYYY-MM-DD HH:MM:SS`; сравнивается строкой с «сейчас» в `America/New_York`.

## API triplink

- portal.triplink.ai — React; данные — gRPC-web (`application/grpc-web+proto`, бинарный protobuf) на `https://api-dashboard.triplink.ai/services.v1.<Service>/<Method>`. Схемы — в бандле портала (`super(\`services.v1.…\`,[{no:…,name:…}])`); `bot/protobuf.py` — ручной кодек без сгенерированных классов.
- Вход: `AuthService/SignInSendCode` {1 email, 2 password} → `token` (JWT ~83 дня) сразу, кода нет. Дальше `authorization: Bearer <JWT>` + `fleet_id` из `UserService/GetMyUser` (user.12[].2).
- Трипы: `TripsService/TripGet` (page, per_page=100, start_date/end_date, sort_by=2 PICKUP_TIME, sort_type=1) — время, адреса, имя, `rate`; телефон и мили — только в `TripRetrieve` (customer_phones, trip.distance в милях). Email пассажира API не отдаёт. Статус 1 — AVAILABLE.
- `.env`: `TRIPAI_LOGIN`, `TRIPAI_PASSWD`, необязательный `TRIPAI_TOKEN`.

## ASM

.NET-программа в `C:\Access Service Manager`, ходит напрямую в Oracle разработчика (`asm.transintel.com:1521`, схема `MTF`); хост/сервис/логин — из `ASM.exe.Config`, пароль — `ASM_DB_PASSWORD`.

- Сервер требует Oracle NNE → thick-режим: Oracle Instant Client Basic Light в `vendor/instantclient_*` (не в git, качать с oracle.com).
- Таблиц логину не видно — только пакеты `MTF`; данные — функции-геттеры с REF CURSOR:
  - `PK_DRIVERS.GETDRIVERSLIST(NULL,NULL)` + `PK_CARS.GETCARSLIST(NULL)` по `CAR_ID`; GPS — `LAST_KNOWN_LAT/LON`, `LAST_KNOWN_LAT_LON_UPD_DT`;
  - `PK_DRIVERS.GETDRIVERSWORKINGTIME(дата)` — часы смены водителей компании на день недели (`START_TIME_1/END_TIME_1`, второй интервал; 00:00–00:00 — нет); без `[время]` команды водителя берут окно смены;
  - `PK_ROUTES.GETROUTESONDATE(дата, NULL, COMPANY_ID)` — назначения (TRIP_ID, DRIVER_ID, ROUTE_ST: `OR` едет к пассажиру, `PU` везёт, `DO` высажен, `CN` отмена; также DR, RR, DS — смысл не выяснен; FLAG_CANCEL, COST). **COMPANY_ID обязателен**: без него ~11 тыс. строк всех компаний. Плановых PU/DO и координат нет — берутся из трипов компании в sentry.
- Договорённость с владельцем: **только чтение и без нагрузки**. `bot/asm.py` вызывает лишь геттеры из `ALLOWED_GETTERS`, каждый в `SET TRANSACTION READ ONLY` + rollback, одно соединение, кэш 60 с. Новый геттер — добавлять в белый список осознанно.

## Данные

- `.env`, `*.har`, `data/`, `vendor/` — в `.gitignore`. HAR содержат авторизацию и данные пациентов (HIPAA) — не коммитить и не выводить целиком.
- `data/company_archive/company_archive_all.csv` — архив 213 тыс. трипов компании 2023-06…2026-06 (водитель, PU/DO, районы, мили, цена, статус). Фактические отметки PU/DO водителей и координаты есть в `data/company_archive/raw/*.json` (`pick_up_timestamp`, `drop_off_timestamp`, `pick_up_arrival_timestamp`) — из них строится `bot/travel_model.json`. ~Половина выполненных трипов ехала в группах. ~33% трипов отменяются. Остальное в `data/` — артефакты чужой прежней системы рекомендаций (ML, калибровка трафика), достоверность не проверена.
- `context/` — скриншоты sentry и ASM.
