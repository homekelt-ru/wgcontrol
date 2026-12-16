#!/usr/bin/env bash
# WG Control — установка одним скриптом (Docker Compose).
# Можно запускать из каталога проекта или из любого места:
#   sudo bash install.sh
#   curl -fsSL https://raw.githubusercontent.com/homekelt-ru/wgcontrol/main/install.sh | sudo bash
set -euo pipefail

SCRIPT_PATH="${BASH_SOURCE[0]:-}"
SCRIPT_DIR=""
if [[ -n "$SCRIPT_PATH" && -f "$SCRIPT_PATH" ]]; then
  SCRIPT_DIR="$(cd "$(dirname "$SCRIPT_PATH")" && pwd)"
fi

REPO_URL="${WGCTL_REPO_URL:-https://github.com/homekelt-ru/wgcontrol.git}"
REPO_TARBALL="${WGCTL_REPO_TARBALL:-https://github.com/homekelt-ru/wgcontrol/archive/refs/heads/main.tar.gz}"
INSTALL_DIR="${WGCTL_DIR:-/opt/wgcontrol}"
BIND="${APP_BIND:-127.0.0.1}"
PORT="${APP_PORT:-8000}"
ADMIN_USER="${ADMIN_USERNAME:-admin}"
ADMIN_PASS_OVERRIDE="${ADMIN_PASSWORD:-}"
ENV_ONLY=0
SKIP_DOCKER_INSTALL=0

usage() {
  cat <<'EOF'
WG Control — установка одним скриптом (Docker Compose).

Запуск из каталога проекта:
  sudo ./install.sh
Запуск из любого места (скрипт сам скачает проект в /opt/wgcontrol):
  curl -fsSL https://raw.githubusercontent.com/homekelt-ru/wgcontrol/main/install.sh | sudo bash

Опции:
  --dir PATH            Каталог установки при автозагрузке (по умолчанию /opt/wgcontrol)
  --bind ADDR           Адрес публикации API (по умолчанию 127.0.0.1; 0.0.0.0 — только в доверенной сети/за proxy)
  --port PORT           Порт веб-интерфейса (по умолчанию 8000)
  --admin-user NAME     Логин администратора (по умолчанию admin)
  --admin-password PASS Пароль администратора (иначе будет сгенерирован)
  --env-only            Только создать .env с секретами и выйти (без Docker)
  --skip-docker-install Не устанавливать Docker автоматически, если его нет
  -h, --help            Показать эту справку

Скрипт идемпотентен: существующий .env и каталог установки не перезаписываются.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) INSTALL_DIR="${2:?--dir требует значение}"; shift 2 ;;
    --bind) BIND="${2:?--bind требует значение}"; shift 2 ;;
    --port) PORT="${2:?--port требует значение}"; shift 2 ;;
    --admin-user) ADMIN_USER="${2:?--admin-user требует значение}"; shift 2 ;;
    --admin-password) ADMIN_PASS_OVERRIDE="${2:?--admin-password требует значение}"; shift 2 ;;
    --env-only) ENV_ONLY=1; shift ;;
    --skip-docker-install) SKIP_DOCKER_INSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Неизвестная опция: $1 (см. --help)" >&2; exit 1 ;;
  esac
done

have_project_files() {
  [[ -f docker-compose.yml && -f Dockerfile && -f .env.example ]]
}

# --- Определяем каталог проекта; при запуске «из ниоткуда» скачиваем репозиторий ---
if [[ -n "$SCRIPT_DIR" ]] && (cd "$SCRIPT_DIR" && have_project_files); then
  cd "$SCRIPT_DIR"
else
  if (cd "$INSTALL_DIR" 2>/dev/null && have_project_files); then
    echo "==> Используется существующий каталог установки: $INSTALL_DIR"
    cd "$INSTALL_DIR"
  else
    echo "==> Файлы проекта рядом со скриптом не найдены — разворачиваю репозиторий в $INSTALL_DIR..."
    case "$INSTALL_DIR" in
      /opt/*|/usr/*|/srv/*)
        if ! mkdir -p "$INSTALL_DIR" 2>/dev/null; then
          echo "Ошибка: нет прав создать $INSTALL_DIR. Запустите скрипт через sudo (curl ... | sudo bash)." >&2
          exit 1
        fi
        ;;
      *)
        mkdir -p "$INSTALL_DIR" || { echo "Ошибка: не удалось создать $INSTALL_DIR" >&2; exit 1; }
        ;;
    esac
    if [[ -n "$(ls -A "$INSTALL_DIR" 2>/dev/null || true)" ]]; then
      echo "Ошибка: каталог $INSTALL_DIR уже существует и не пуст, но не содержит проекта WG Control." >&2
      echo "Укажите другой каталог: --dir /opt/wgcontrol-new" >&2
      exit 1
    fi
    if command -v git >/dev/null 2>&1; then
      git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
    elif command -v curl >/dev/null 2>&1; then
      curl -fsSL "$REPO_TARBALL" | tar xz -C "$INSTALL_DIR" --strip-components=1
    elif command -v wget >/dev/null 2>&1; then
      wget -qO- "$REPO_TARBALL" | tar xz -C "$INSTALL_DIR" --strip-components=1
    else
      echo "Ошибка: нужен git, curl или wget, чтобы скачать проект с GitHub." >&2
      exit 1
    fi
    cd "$INSTALL_DIR"
    if ! have_project_files; then
      echo "Ошибка: не удалось развернуть проект в $INSTALL_DIR (проверьте доступ к GitHub)." >&2
      exit 1
    fi
    echo "==> Проект развёрнут в $INSTALL_DIR"
  fi
fi

rand_hex() {
  local bytes="$1"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$bytes"
  else
    head -c "$bytes" /dev/urandom | od -An -tx1 | tr -d ' \n'
  fi
}

gen_password() {
  local raw
  raw="$(head -c 64 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
  printf '%s' "${raw:0:22}"
}

GENERATED_ENV=0
if [[ -f .env ]]; then
  echo "==> Используется существующий .env (не изменяется)."
  EXISTING_PORT="$(grep -E '^APP_PORT=' .env | tail -n1 | cut -d= -f2- || true)"
  EXISTING_BIND="$(grep -E '^APP_BIND=' .env | tail -n1 | cut -d= -f2- || true)"
  [[ -n "$EXISTING_PORT" ]] && PORT="$EXISTING_PORT"
  [[ -n "$EXISTING_BIND" ]] && BIND="$EXISTING_BIND"
else
  echo "==> Создаю .env со случайными секретами..."
  DB_PASS="$(rand_hex 16)"
  SECRET="$(rand_hex 32)"
  ADMIN_PASS="${ADMIN_PASS_OVERRIDE:-$(gen_password)}"
  if [[ "$ADMIN_PASS" == "admin" || "$ADMIN_PASS" == "password" || "$ADMIN_PASS" == change-me* || ${#ADMIN_PASS} -lt 8 ]]; then
    echo "Ошибка: ADMIN_PASSWORD слишком простой или короткий (минимум 8 символов, не admin/password/change-me...)." >&2
    exit 1
  fi
  umask 077
  cat > .env <<EOF
POSTGRES_DB=wgctl
POSTGRES_USER=wgctl
POSTGRES_PASSWORD=${DB_PASS}

APP_SECRET_KEY=${SECRET}
ADMIN_USERNAME=${ADMIN_USER}
ADMIN_PASSWORD=${ADMIN_PASS}

SESSION_COOKIE_SECURE=false
APP_BIND=${BIND}
APP_PORT=${PORT}
EOF
  GENERATED_ENV=1
  echo "==> .env создан (права 600)."
fi

if [[ "$ENV_ONLY" -eq 1 ]]; then
  echo "Готово: .env подготовлен в $(pwd). Запуск: docker compose up -d --build"
  exit 0
fi

# --- Docker / Compose -------------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  if [[ "$SKIP_DOCKER_INSTALL" -eq 1 ]]; then
    echo "Ошибка: Docker не установлен. Установите Docker Engine и Compose v2 вручную." >&2
    exit 1
  fi
  if [[ "$(uname -s)" != "Linux" ]]; then
    echo "Ошибка: Docker не найден. Установите Docker Desktop для вашей ОС и повторите запуск." >&2
    exit 1
  fi
  echo "==> Docker не найден — устанавливаю через get.docker.com..."
  if [[ "$(id -u)" -eq 0 ]]; then
    curl -fsSL https://get.docker.com | sh
    systemctl enable --now docker >/dev/null 2>&1 || true
  else
    if ! command -v sudo >/dev/null 2>&1; then
      echo "Ошибка: нужны права root или sudo для установки Docker." >&2
      exit 1
    fi
    curl -fsSL https://get.docker.com | sudo sh
    sudo systemctl enable --now docker >/dev/null 2>&1 || true
  fi
fi

DOCKER=(docker)
if ! docker info >/dev/null 2>&1; then
  if [[ "$(id -u)" -ne 0 ]] && command -v sudo >/dev/null 2>&1 && sudo docker info >/dev/null 2>&1; then
    DOCKER=(sudo docker)
  else
    echo "Ошибка: нет доступа к Docker daemon. Запустите скрипт через sudo или добавьте пользователя в группу docker." >&2
    exit 1
  fi
fi

COMPOSE=("${DOCKER[@]}" compose)
if ! "${COMPOSE[@]}" version >/dev/null 2>&1; then
  echo "Ошибка: не найден Docker Compose v2 (плагин 'docker compose'). Установите docker-compose-plugin." >&2
  exit 1
fi

# --- Запуск ------------------------------------------------------------------
echo "==> Сборка образов и запуск контейнеров..."
"${COMPOSE[@]}" up -d --build

echo "==> Ожидание готовности API..."
HEALTH_URL="http://127.0.0.1:${PORT}/api/health"
HEALTHY=0
for _ in $(seq 1 60); do
  if command -v curl >/dev/null 2>&1; then
    if curl -fsS --max-time 2 "$HEALTH_URL" >/dev/null 2>&1; then HEALTHY=1; break; fi
  elif command -v wget >/dev/null 2>&1; then
    if wget -q -T 2 -O /dev/null "$HEALTH_URL" 2>/dev/null; then HEALTHY=1; break; fi
  else
    # Нет curl/wget: проверяем статус контейнера api
    if "${COMPOSE[@]}" ps --status running --services 2>/dev/null | grep -qx api; then HEALTHY=1; break; fi
  fi
  sleep 2
done

if [[ "$HEALTHY" -ne 1 ]]; then
  echo "Ошибка: API не поднялся за отведённое время. Последние логи:" >&2
  "${COMPOSE[@]}" logs --tail 80 api worker migrate >&2 || true
  exit 1
fi

echo
echo "============================================================"
echo " WG Control установлен и запущен"
echo " Каталог: $(pwd)"
echo "============================================================"
if [[ "$GENERATED_ENV" -eq 1 ]]; then
  echo " Логин:  ${ADMIN_USER}"
  echo " Пароль: ${ADMIN_PASS}"
  echo " (сохранён в .env; измените при необходимости)"
else
  echo " Логин/пароль администратора: см. ADMIN_USERNAME / ADMIN_PASSWORD в .env"
fi
if [[ "$BIND" == "127.0.0.1" ]]; then
  echo " URL:    http://127.0.0.1:${PORT}  (порт доступен только локально)"
  echo " С другого компьютера: ssh -L ${PORT}:127.0.0.1:${PORT} user@server"
  echo " Для публикации наружу настройте HTTPS reverse proxy (Caddy/nginx)"
  echo " и выставьте SESSION_COOKIE_SECURE=true в .env."
else
  echo " URL:    http://<IP-сервера>:${PORT}  (слушается на ${BIND}; порт публичен!)"
  echo " Для HTTPS: reverse proxy + SESSION_COOKIE_SECURE=true в .env."
fi
echo
echo " Полезные команды (выполнять в каталоге $(pwd)):"
echo "   ${COMPOSE[*]} ps"
echo "   ${COMPOSE[*]} logs -f api worker"
echo "   ${COMPOSE[*]} up -d --build   # обновление"
echo "   ${COMPOSE[*]} down            # остановка (данные сохраняются)"
echo
echo " Дальше: откройте интерфейс, нажмите «+ Роутер», укажите API MikroTik"
echo " и выберите интерфейсы/пул (подробно — в README.md)."
