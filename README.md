# WG Control — управление WireGuard-пирами на MikroTik

Веб-система для управления WireGuard-пирами на роутерах MikroTik RouterOS v7 через бинарный API: импорт существующих пиров, онлайн-мониторинг, создание/отзыв пиров с выдачей конфига и QR, статистика и графики за 24 часа.

## Возможности

- **Мультироутерность**: роутеры независимы, переключатель в шапке; у каждого свои подключение, интерфейсы импорта, целевой интерфейс создания, пул и параметры клиентского конфига.
- **Импорт существующих пиров** с выбранных интерфейсов (`import_interfaces`) как `imported`; адреса резервируются, чтобы новые пиры не получили занятый IP. Есть постоянная синхронизация (reconcile) и обработка дрейфа.
- **Онлайн-статус**: по `last-handshake` (порог настраивается, по умолчанию 180 с) или по приросту счётчиков `rx`/`tx`; в таблице статус, последний handshake, текущая скорость, накопленные «скачано/отправлено», спарклайн за час.
- **Создание пиров** только на `create_interface`: имя пира (`name`) и комментарий задаются вручную; если поле пустое, имя генерируется как `peer1`, `peer2`, … (свободное на роутере), а комментарий — `auto:<имя>`. Генерация X25519 (+ PSK), адрес из IP pool RouterOS через собственную аллокацию в БД, идемпотентная метка `wgctl:<id>` в `comment`, конфиг + QR показываются один раз, приватный ключ после выдачи не хранится.
- **Пресеты AllowedIPs при создании пира**: галочками выбираются готовые наборы IPv4-сетей (AI, YouTube, мессенджеры, соцсети, видео, музыка, игры, Discord, аниме, торренты и др.) или «Весь трафик» (`0.0.0.0/0, ::/0`). CIDR-списки загружаются с [iplist.opencck.org](https://iplist.opencck.org/), кэшируются на сервере (TTL 24 ч; при недоступности источника используется устаревший кэш с предупреждением и коротким backoff), объединяются с ручным вводом, а ручные сети не удаляются при снятии галочки. Для больших списков QR не формируется — конфиг доступен для копирования и скачивания в `.conf`.
- **Отзыв, отключение, включение, ротация ключей**; операции при недоступном роутере ставятся в очередь и применяются при следующей синхронизации.
- **Статистика**: сырые точки и минутные свёртки хранятся 24 часа, итоги «скачано/отправлено» копятся бессрочно; графики 1 ч / 6 ч / 24 ч, обзор роутера, очистка статистики пира/роутера/всех.
- **Журнал действий** (аудит) и простая авторизация администратора.

## Стек

- Backend: Python 3.12, FastAPI, SQLAlchemy 2 + Alembic, PostgreSQL 16, собственный минимальный клиент RouterOS API, `cryptography`, `qrcode`.
- Frontend: React 19 + TypeScript + Vite, `uPlot`.
- Docker Compose: `db`, `migrate`, `api`, `worker`.

## Установка одним скриптом

Из каталога проекта:

```bash
sudo ./install.sh
```

Или из любого места одной командой (скрипт сам скачает проект в `/opt/wgcontrol`):

```bash
curl -fsSL https://raw.githubusercontent.com/homekelt-ru/wgcontrol/main/install.sh | sudo bash
```

Скрипт `install.sh`:
- если рядом нет файлов проекта — клонирует `https://github.com/homekelt-ru/wgcontrol.git` в `/opt/wgcontrol` (или каталог из `--dir`); существующий каталог с проектом используется повторно;
- при отсутствии Docker на Linux устанавливает Docker Engine (get.docker.com);
- создаёт `.env` со случайными `APP_SECRET_KEY`, `POSTGRES_PASSWORD` и `ADMIN_PASSWORD` (права `600`; существующий `.env` не перезаписывается);
- собирает образ и поднимает `db`, `migrate`, `api`, `worker`;
- ждёт готовности `/api/health` и печатает логин/пароль и адрес.

Опции: `--dir /opt/wgcontrol`, `--bind 0.0.0.0`, `--port 8000`, `--admin-user admin`, `--admin-password '...'`, `--env-only` (только подготовить `.env`), `--skip-docker-install`, `--help`.

## Быстрый старт (Docker Compose вручную)

1. Создайте `.env` из примера и задайте свои секреты:

   ```bash
   cp .env.example .env
   openssl rand -hex 32   # в APP_SECRET_KEY
   ```

   Приложение **не запустится** с шаблонными/пустыми `APP_SECRET_KEY` или стандартным `ADMIN_PASSWORD` (`admin`, `password`, `change-me-...`) — это сделано намеренно. Пароль PostgreSQL (`POSTGRES_PASSWORD`) обязателен и должен быть URL-безопасным (буквы/цифры/`-`/`_`), т.к. из него собирается `DATABASE_URL`.

2. Запустите:

   ```bash
   docker compose up -d --build
   ```

   Поднимутся PostgreSQL, одноразовый сервис миграций, API с раздачей фронтенда и фоновый worker. По умолчанию API публикуется только на `127.0.0.1:${APP_PORT:-8000}` — для доступа извне используйте HTTPS reverse proxy (Caddy/nginx) или явно задайте `APP_BIND=0.0.0.0` в доверенной сети. Для HTTPS включите `SESSION_COOKIE_SECURE=true`. Логин/пароль — `ADMIN_USERNAME` / `ADMIN_PASSWORD` из `.env` (смена `ADMIN_PASSWORD` автоматически инвалидирует все выданные сессии).

3. В интерфейсе нажмите **«+ Роутер»**, укажите хост/порт/пользователя/пароль API, нажмите **«Проверить подключение»**, выберите интерфейсы импорта, интерфейс создания и пул, заполните DNS/Endpoint и сохраните.

## Подготовка MikroTik (RouterOS v7)

```
# Предпочтительно api-ssl (8729) с сертификатом, которому доверяет сервер;
# обычный api (8728) передаёт пароль и PSK открытым текстом — только в доверенной сети.
/ip service enable api-ssl
/ip service set api-ssl certificate=<cert>
/user group add name=wgctl policy=api,read,write,test
/user add name=wgctl group=wgctl password="<надёжный-пароль>"
/ip firewall filter add chain=input protocol=tcp dst-port=8729 src-address=<адрес-сервера> action=accept place-before=0
```

В настройках роутера в системе включите TLS и проверку сертификата (`tls_verify`); отключайте проверку только для самоподписанного сертификата в контролируемой сети. При изменении host/порта/TLS/пользователя система требует ввести пароль заново и никогда не отправляет сохранённый пароль на новый адрес.

Создайте WireGuard-интерфейс и пул адресов:

```
/interface wireguard add name=wg-peers listen-port=51820 mtu=1420
/ip address add address=10.20.0.1/24 interface=wg-peers
/ip pool add name=wg-pool ranges=10.20.0.2-10.20.0.52
```

Пул в RouterOS используется только как источник диапазонов: занятость адресов ведёт система (WireGuard-пиры не отражаются в `/ip/pool/used`). В настройках роутера укажите имя пула (`wg-pool`), DNS для клиентских конфигов, публичный `host:port` для `Endpoint` (например, `203.0.113.10:51820`), AllowedIPs и PersistentKeepalive.

## Как это работает

### Роутер и интерфейсы

- `import_interfaces` — откуда импортируем и мониторим пиров.
- `create_interface` — единственный интерфейс, куда система добавляет новых пиров (может быть не задан — роутер только для чтения).
- Poller опрашивает объединение `import_interfaces ∪ {create_interface}` через `/interface/wireguard/peers/print` с `.proplist`.
- При сохранении настроек и синхронизации интерфейсы и пул проверяются по живому роутеру; при недоступности роутера настройки сохраняются со статусом ошибки.

### Импорт и reconcile

- Неизвестные пиры на наблюдаемых интерфейсах создаются как `imported`; `allowed-address` парсится (IPv4/IPv6, списки), IPv4-адреса резервируются в пуле.
- Пиры, созданные системой (`managed`), помечаются в `comment` тегом `wgctl:<uuid>`.
- `managed` с желаемым состоянием `active`/`disabled` приводятся к нему (включая пересоздание пропавшего пира по сохранённому публичному ключу и PSK); `revoked` удаляются с роутера, адрес освобождается.
- Импортированным пирам нельзя выдать исходный конфиг (роутер не хранит приватный ключ) — доступны отключение, удаление и ротация ключей (старый конфиг перестаёт работать).

### Адреса

- Диапазоны читаются из `/ip/pool/print` по имени пула и кэшируются; выдача идёт в транзакции под advisory-lock на роутер (PostgreSQL).
- Исключаются уже занятые адреса (включая импортированные), адреса интерфейсов, `.0`/`.255` внутри диапазона.
- При сжатии/изменении пула выданные адреса не трогаются, новые выдаются только из актуальных диапазонов.

### Онлайн и статистика

- Worker опрашивает каждый включённый роутер с его `poll_interval_s` (по умолчанию 20 с), при ошибках — экспоненциальный backoff, остальные роутеры продолжают работать.
- Онлайн = handshake моложе `online_threshold_s` или прирост `rx`/`tx` с прошлого опроса; сброс счётчиков на роутере трактуется как новые байты и не ломает накопленные итоги.
- В API поля `rx`/`tx` — как в RouterOS (глазами роутера: `rx` получено от клиента, `tx` отправлено клиенту). В интерфейсе трафик показан глазами клиента: **скачано ↓ = tx роутера**, **отправлено ↑ = rx роутера**.
- Сырые точки (`peer_samples`) и минутные свёртки (`peer_samples_1m`) хранятся **24 часа**, затем удаляются; `peers.total_rx_bytes`/`total_tx_bytes` копятся бессрочно.
- Очистка статистики: кнопка в карточке пира / обзоре роутера или API — удаляет временные ряды и (по умолчанию) сбрасывает итоги; сырые счётчики-базис сохраняются, чтобы следующий опрос не дал всплеск.

## Разработка без Docker

Требуется Python 3.12+ и Node 22+.

```bash
# backend
cd backend
uv sync --dev
uv run alembic upgrade head          # по умолчанию SQLite: backend/dev.db
uv run uvicorn app.main:app --reload --port 8000

# worker (в отдельном терминале)
cd backend && uv run python -m app.workers.worker

# frontend (в отдельном терминале)
cd frontend
npm install
npm run dev                          # http://localhost:5173, проксирует /api на :8000
```

Переменные окружения backend: `DATABASE_URL` (по умолчанию `sqlite:///./dev.db`), `APP_SECRET_KEY`, `ADMIN_USERNAME`, `ADMIN_PASSWORD`. Для локального запуска можно скопировать `backend/.env.example` в `backend/.env`. Источник CIDR-пресетов AllowedIPs настраивается через `IPLIST_BASE_URL` (по умолчанию `https://iplist.opencck.org/`), `IPLIST_CACHE_TTL_S` (по умолчанию 86400) и `IPLIST_TIMEOUT_S` (по умолчанию 15).

## Тесты

```bash
cd backend
uv run pytest -q
```

Покрыты парсеры RouterOS, криптография/конфиг, аллокация пула, импорт/reconcile/телеметрия (с подменой RouterOS), свёртки/retention/очистка статистики, API (авторизация, CSRF, CRUD, действия с пирами при недоступном роутере).

Опциональный live-тест (только чтение) против реального роутера:

```bash
cd backend
WGCTL_TEST_HOST=203.0.113.10 WGCTL_TEST_USER=wgctl WGCTL_TEST_PASSWORD=... \
  uv run pytest tests/test_live_router.py -q
```

## Структура

```text
docker-compose.yml, Dockerfile, .env.example
backend/
  app/
    core/        конфиг, БД, шифрование секретов, время
    models/      SQLAlchemy-модели
    schemas/     Pydantic-схемы запросов
    services/    routeros, inventory, pool, peers, sync, stats, config_gen, audit, locks
    workers/     worker.py (poller + reconcile + свёртки)
    api/         auth, routers_api, peers_api, audit_api, сериализаторы
    main.py      FastAPI, сессии, CSRF, статика SPA
  alembic/       миграции
  tests/
frontend/
  src/           React-приложение (Login, PeersView, PeerDetail, OverviewView, AuditView, RouterForm, ...)
```

## API

Интерактивная документация: `/docs` (после логина сессия хранится в cookie, для запросов из UI/скриптов нужен заголовок `X-Requested-With: wgctl` на изменяющих методах).

- `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
- `GET/POST /api/routers`, `GET/PUT/DELETE /api/routers/{id}`, `POST /api/routers/test`, `POST /api/routers/{id}/test`, `GET /api/routers/{id}/interfaces|pools`, `POST /api/routers/{id}/sync`
- `GET/POST /api/routers/{id}/peers`, `GET /api/routers/{id}/peers/sparklines`, `GET /api/routers/{id}/stats/overview`, `POST /api/routers/{id}/stats/clear`
- `GET /api/peers/{id}`, `POST /api/peers/{id}/disable|enable|revoke|rotate`, `DELETE /api/peers/{id}`, `GET /api/peers/{id}/stats`, `POST /api/peers/{id}/stats/clear`
- `GET /api/allowed-ips/presets`, `GET /api/allowed-ips/presets/{id}` — каталог и CIDR-состав пресетов AllowedIPs
- `POST /api/stats/clear`
- `GET /api/audit`

## Безопасность

- `APP_SECRET_KEY` и `ADMIN_PASSWORD` обязательны, шаблонные значения отклоняются при старте. Ключ подписи сессий — отдельный (производный от `APP_SECRET_KEY` + `ADMIN_PASSWORD` или `SESSION_SECRET_KEY`), поэтому смена пароля администратора инвалидирует все старые cookie.
- Пароли API роутеров, PSK и временные приватные ключи шифруются Fernet-ключом, производным от `APP_SECRET_KEY`; в логи не попадают. Приватный ключ нового пира удаляется сразу после формирования ответа с конфигом (TTL 15 минут для брошенных операций). Намерение создания пира фиксируется в БД до обращения к роутеру, а конфиг/QR строятся заранее — сбой на роутере не оставляет «бесхозных» пиров.
- Сессия — HttpOnly/SameSite=Lax cookie; изменяющие запросы требуют заголовок `X-Requested-With: wgctl`; ответы API отдаются с `Cache-Control: no-store`. Есть ограничение попыток входа (10 за 5 минут на IP+логин).
- Параметры клиентского конфига (DNS, AllowedIPs, Endpoint, имена, комментарии) строго валидируются: запрещены переводы строк и управляющие символы, DNS — только IP-адреса, AllowedIPs — только подсети, Endpoint — только `host:port`.
- Импортированные отключённые пиры не включаются автоматически; их состояние следует за роутером, а явные операции (disable/enable/revoke) ставятся в очередь и применяются при синхронизации. Конфликт тега/публичного ключа управляемого пира переводит его в статус «Конфликт ключа» без автоматических изменений. Отзыв освобождает адрес только после фактического удаления с роутера.
- Для HTTPS выставьте `SESSION_COOKIE_SECURE=true` и поместите приложение за reverse proxy с TLS. Для боевого роутера используйте отдельного API-пользователя с минимальными правами и ограничение по IP в firewall.

## Ограничения MVP

- Один целевой интерфейс создания на роутер.
- Транспорт — бинарный RouterOS API (8728/8729 TLS); REST не используется. Для TLS можно отключить проверку сертификата (для самоподписанных), но по умолчанию она включена.
- Нет самообслуживания пользователей и OIDC/много пользователей.
- Нет WireGuard-sidecar для роутеров за NAT: API-порт роутера должен быть доступен с хоста, где запущен backend/worker.
