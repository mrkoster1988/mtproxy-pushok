#!/usr/bin/env bash
set -Eeuo pipefail
# Диалог читает терминал отдельно от потока загрузки скрипта.
if [[ "$*" == "--help" ]]; then
  echo "sudo bash setup.sh [--plan|--repository-access|--core-plan|--core-tcp-plan] — мастер установки MTProxy Pushok"
  echo "--repository-access: скрытый ввод токена для установки и обновлений из закрытого GitHub."
  echo "--core-plan: только план получения и сборки Pushok Core (без установки)."
  echo "--core-tcp-plan: план TCP и проверки некорректного рукопожатия в Docker без сети."
  exit 0
fi
if [[ "$*" == "--repository-access" ]]; then
  ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
  exec python3 "$ROOT/scripts/repository_access.py"
fi
if [[ "$*" == "--core-plan" ]]; then
  ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
  echo "Pushok Source Core v2.0 — без изменений VPS"
  bash "$ROOT/scripts/fetch_pushok_core.sh" --plan
  bash "$ROOT/scripts/apply_pushok_core_patch.sh" --plan
  bash "$ROOT/scripts/build_pushok_core.sh" --plan
  if command -v python3 >/dev/null 2>&1; then python3 "$ROOT/scripts/core_stage.py" --plan; else echo "Python3 нужен только для последующей диагностики."; fi
  exit 0
fi
if [[ "$*" == "--core-tcp-plan" ]]; then
  ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
  python3 "$ROOT/scripts/core_tcp_smoke.py" --plan
  exit 0
fi
[[ $# -eq 0 || "$*" == "--plan" ]] || { echo "Неизвестный параметр. Используйте bash setup.sh --help." >&2; exit 2; }
PLAN=false
[[ "$*" != "--plan" ]] || PLAN=true
ROOT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
if ! { exec 3</dev/tty; } 2>/dev/null; then exec 3<&0; fi
INSTALL_STAGE="диалог настройки"
trap 'echo "Установка остановлена: $INSTALL_STAGE. Не удаляйте тома; порядок повторного запуска описан в docs/INSTALL_RECOVERY.md." >&2' ERR
runtime() { python3 "$ROOT_DIR/scripts/installer_runtime.py" --root "$ROOT_DIR" "$@"; }
compose() { runtime compose "$@"; }
choose() {
  local target="$1" title="$2" fallback="$3" answer
  shift 3
  echo >&2
  echo "$title" >&2
  local number=1
  for item in "$@"; do echo "  $number) $item" >&2; number=$((number+1)); done
  while true; do
    read -r -u 3 -p "Выберите номер [$fallback]: " answer
    answer="$(printf '%s' "$answer" | tr -d '\r')"
    [[ -n "$answer" ]] || answer="$fallback"
    if [[ "$answer" =~ ^[1-9]$ ]] && ((answer>=1 && answer<number)); then
      printf -v "$target" '%s' "$answer"; return
    fi
    echo "Введите номер из списка." >&2
  done
}
ask() {
  local target="$1" title="$2" fallback="$3" input_value
  read -r -u 3 -p "$title [$fallback]: " input_value
  [[ -n "$input_value" ]] || input_value="$fallback"
  printf -v "$target" '%s' "$input_value"
}
valid_cabinet_domain() {
  local domain="$1" label
  local -a labels
  (( ${#domain} <= 253 )) || return 1
  [[ "$domain" =~ \.[A-Za-z]{2,63}$ ]] || return 1
  [[ "$domain" != *..* ]] || return 1
  IFS='.' read -r -a labels <<< "$domain"
  for label in "${labels[@]}"; do
    [[ "$label" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]] || return 1
  done
}
valid_bot_token() {
  [[ "$1" =~ ^[1-9][0-9]{0,15}:[A-Za-z0-9_-]{10,256}$ ]]
}
domain_input() {
  local target="$1" answer
  while true; do
    read -r -u 3 -p "Введите действующий домен кабинета без https:// и пути: " answer
    if valid_cabinet_domain "$answer"; then
      printf -v "$target" '%s' "${answer,,}"; return
    fi
    echo "Введите DNS-домен, например ads.example.ru: без https://, пути, порта и IP; части до 63 символов без дефиса по краям." >&2
  done
}
install_docker() {
  if command -v docker >/dev/null; then
    docker compose version >/dev/null || { echo "В существующем Docker отсутствует Compose plugin. Установите его и повторите запуск."; exit 1; }
    docker info >/dev/null
    return
  fi
  . /etc/os-release
  [[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]] || { echo "Автоустановка Docker поддерживает Ubuntu 24.04."; exit 1; }
  for pkg in docker.io podman-docker containerd runc; do
    if dpkg-query -W -f='$Status' "$pkg" 2>/dev/null | grep -q 'install ok installed'; then
      echo "Обнаружен $pkg. Разрешите конфликт пакетов Docker перед установкой."; exit 1
    fi
  done
  apt-get update
  apt-get -o DPkg::Lock::Timeout=600 install -y ca-certificates curl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  arch="$(dpkg --print-architecture)"
  printf 'Types: deb\nURIs: https://download.docker.com/linux/ubuntu\nSuites: noble\nComponents: stable\nArchitectures: %s\nSigned-By: /etc/apt/keyrings/docker.asc\n' "$arch" > /etc/apt/sources.list.d/docker.sources
  apt-get update
  apt-get -o DPkg::Lock::Timeout=600 install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
}

configure_payments() {
  PAYMENT_B64=""
  choose PAYMENT_MODE "Реквизиты для ручной оплаты" 1 "Указать инструкцию и получателя сейчас" "Настроить позже / отключить показ реквизитов"
  if [[ "$PAYMENT_MODE" == 1 ]]; then
    while true; do
      ask PAYMENT_TEXT "Реквизиты, получатель и инструкция (одной строкой, без суммы)" ""
      if [[ -n "$PAYMENT_TEXT" ]] && (( $(printf '%s' "$PAYMENT_TEXT" | wc -m) <= 4000 )); then break; fi
      echo "Введите от 1 до 4000 символов." >&2
    done
    PAYMENT_B64="$(printf '%s' "$PAYMENT_TEXT" | base64 -w0)"
    unset PAYMENT_TEXT
  fi
  PAYMENT_CHANGED=true
}

echo "MTProxy Pushok v2.0.61 — мастер настройки" >&2
echo "Чистый трафик · ИИ-модерация · спонсорские кампании" >&2
choose COMPONENTS "Что установить?" 3 "Только MTProxy" "Только спонсорский кабинет" "MTProxy и кабинет"
# Выбор движка не меняет существующий прокси автоматически.
PROXY_ENGINE=""
if [[ "$COMPONENTS" != 2 ]]; then
  choose PROXY_ENGINE "Какой движок установить для MTProxy?" 3     "Официальный MTProxy (Docker; только тестовый стенд)"     "Классический MTProxy (сборка из исходников + systemd)"     "Автоматически: Classic (предпочтительно, без Telemt до проверки)"
fi
NEW_CONFIG=true
HTTPS=1
ADMIN_ID=""
PAYMENT_CHANGED=false
PAYMENT_B64=""
BOT_LAUNCH=false
TELEGRAM_TEST_ENVIRONMENT=0
MINIAPP_ENABLED=0
MINIAPP_URL=""
STARS_ENABLED=0
if [[ "$COMPONENTS" != 1 ]]; then
  [[ ! -L "$ROOT_DIR/.env" ]] || { echo ".env не должен быть символьной ссылкой." >&2; exit 1; }
  if [[ -f "$ROOT_DIR/.env" ]]; then
    choose EXISTING "Найдена существующая настройка" 1 "Сохранить настройки и обновить сервисы" "Изменить инструкцию оплаты и обновить" "Завершить без изменений" "Запустить Telegram-бота из сохранённых настроек"
    [[ "$EXISTING" != 3 ]] || exit 0
    NEW_CONFIG=false
    if [[ "$EXISTING" == 2 ]]; then configure_payments; fi
    if [[ "$EXISTING" == 4 ]]; then
      saved_token="$(sed -n 's/^TELEGRAM_BOT_TOKEN=//p' "$ROOT_DIR/.env" | head -n 1)"
      saved_username="$(sed -n 's/^TELEGRAM_BOT_USERNAME=//p' "$ROOT_DIR/.env" | head -n 1)"
      saved_secret="$(sed -n 's/^BOT_INTERNAL_SECRET=//p' "$ROOT_DIR/.env" | head -n 1)"
      if ! valid_bot_token "$saved_token" ||
         [[ ! "$saved_username" =~ ^[A-Za-z0-9_]{5,32}$ ]] ||
         [[ ! "$saved_secret" =~ ^[0-9a-f]{64}$ ]]; then
        echo "Для запуска бота в .env нужны TELEGRAM_BOT_TOKEN, TELEGRAM_BOT_USERNAME и 64-значный BOT_INTERNAL_SECRET. Файл не изменён." >&2
        exit 1
      fi
      unset saved_token saved_username saved_secret
      BOT_LAUNCH=true
    fi
  else
    choose INSTALL_MODE "Назначение установки" 1 "Основная установка" "Приватный staging (только localhost)"
    PROJECT_DEFAULT=mtproxy-pushok
    PORT_DEFAULT=8000
    if [[ "$INSTALL_MODE" == 2 ]]; then PROJECT_DEFAULT=mtproxy-pushok-staging; PORT_DEFAULT=8010; fi
    while true; do
      ask PROJECT_NAME "Уникальное имя Compose-проекта" "$PROJECT_DEFAULT"
      [[ "$PROJECT_NAME" =~ ^[a-z0-9][a-z0-9_-]{0,39}$ ]] && break
      echo "Используйте строчные латинские буквы, цифры, дефис или подчёркивание." >&2
    done
    if [[ "$INSTALL_MODE" == 2 ]]; then
      HTTPS=3
      echo "Приватный staging: API будет доступен только на localhost." >&2
    else
      choose HTTPS "Как открыть кабинет?" 1 "Через существующий Nginx/Caddy (API на localhost)" "Новый Caddy с автоматическим HTTPS (свободные 80/443)" "Только локально, без домена"
    fi
    if [[ "$HTTPS" != 3 ]]; then domain_input CABINET_DOMAIN; fi
    while true; do
      ask API_PORT "Локальный порт API" "$PORT_DEFAULT"
      if [[ "$API_PORT" =~ ^[1-9][0-9]{0,4}$ ]] && ((API_PORT>=1024 && API_PORT<=65535)); then break; fi
      echo "Порт должен быть от 1024 до 65535." >&2
    done
    choose TELEGRAM "Настроить Telegram-вход?" 1 "Настроить сейчас" "Позже (вход временно недоступен)"
    BOT_TOKEN=""
    BOT_USERNAME=""
    if [[ "$TELEGRAM" == 1 ]]; then
      choose TELEGRAM_ENV "Среда Telegram (нужны разные боты и базы)" 1 "Основная среда" "Тестовый Telegram: отдельный аккаунт и BotFather"
      if [[ "$TELEGRAM_ENV" == 2 ]]; then
        if [[ "$COMPONENTS" != 2 ]]; then
          echo "Тестовый Telegram настраивается только с вариантом «Только спонсорский кабинет». Запустите мастер заново; рабочий прокси не изменён." >&2
          exit 1
        fi
        TELEGRAM_TEST_ENVIRONMENT=1
        echo "Нужен новый бот из BotFather тестовой среды. Отдельные каталог, Compose-проект, БД и домен обязательны; не используйте рабочий токен." >&2
      fi
      while true; do
        read -r -s -u 3 -p "Токен бота из BotFather (скрыт): " BOT_TOKEN; echo >&2
        valid_bot_token "$BOT_TOKEN" && break
        echo "Ожидается токен вида 123456:ABC..." >&2
      done
      while true; do
        ask BOT_USERNAME "Имя бота без @" ""
        [[ "$BOT_USERNAME" =~ ^[a-zA-Z0-9_]{5,32}$ ]] && break
      done
      choose ADMIN_SETUP "Назначить владельца кабинета?" 1 "Указать Telegram ID" "Настроить позже"
      if [[ "$ADMIN_SETUP" == 1 ]]; then
        while true; do
          ask ADMIN_ID "Числовой Telegram ID владельца" ""
          [[ "$ADMIN_ID" =~ ^[1-9][0-9]{0,15}$ ]] && ((ADMIN_ID < 4503599627370496)) && break
          echo "Нужен числовой Telegram ID от 1 до 4503599627370495, а не @username или телефон." >&2
        done
      fi
    fi
    if [[ "$TELEGRAM" == 1 ]]; then
      BOT_LAUNCH=true
      if [[ "$HTTPS" != 3 ]]; then
        choose MINIAPP_SETUP "Telegram Mini App" 2 "Подготовить запуск по HTTPS-домену кабинета" "Позже (кнопка Mini App скрыта)"
        if [[ "$MINIAPP_SETUP" == 1 ]]; then
          MINIAPP_ENABLED=1
          MINIAPP_URL="https://$CABINET_DOMAIN/miniapp"
          echo "Mini App: $MINIAPP_URL. DNS, HTTPS и доступ из Telegram проверяются после запуска." >&2
          if [[ "$TELEGRAM_TEST_ENVIRONMENT" == 1 ]]; then
            choose STARS_SETUP "Stars в изолированном тестовом Telegram" 2 "Разрешить тестовые счета (цену XTR настрою в кабинете)" "Позже: выдача счетов выключена"
            if [[ "$STARS_SETUP" == 1 ]]; then STARS_ENABLED=1; fi
          else
            echo "Основная среда: выдача Stars-счетов останется выключенной до отдельной приёмки." >&2
          fi
        fi
      else
        echo "Mini App выключена: нужен HTTPS-домен, доступный из Telegram. Локальный staging подходит для проверки API; настройка Mini App описана в docs/MINIAPP.md." >&2
      fi
    fi
    configure_payments
  fi
fi
if [[ "$COMPONENTS" != 2 ]]; then
  INSTALL_STAGE="установка MTProxy"
  if [[ "$PROXY_ENGINE" == 1 ]]; then
    echo "Движок: telegrammessenger/proxy:latest (Docker, изолированный проект)." >&2
    echo "После подтверждения будут дополнительные вопросы о порте и TAG." >&2
  else
    if [[ "$PROXY_ENGINE" == 3 ]]; then
      echo "Автовыбор Pushok: Classic/native (без изменений работающих сервисов до подтверждения)." >&2
    fi
    echo "Движок: классический Telegram MTProxy, systemd (текущий способ)." >&2
  fi
fi
case "$COMPONENTS" in
  1) echo "Будет установлен MTProxy." >&2 ;;
  2) echo "Будет установлен кабинет." >&2 ;;
  3) echo "Будут установлены MTProxy и кабинет." >&2 ;;
esac
if [[ "$COMPONENTS" != 1 ]]; then
  if "$NEW_CONFIG"; then
    echo "Compose-проект: $PROJECT_NAME" >&2
    echo "Локальный порт API: $API_PORT" >&2
    if [[ "$HTTPS" != 3 ]]; then echo "Домен кабинета: $CABINET_DOMAIN" >&2; fi
    case "$HTTPS" in
      1) echo "Доступ: через существующий reverse proxy (его настройка вручную)." >&2 ;;
      2) echo "Доступ: новый Caddy, порты 80/443; DNS должен указывать на сервер." >&2 ;;
      3) echo "Доступ: только локальный." >&2 ;;
    esac
    echo "PUSHOK_TELEGRAM_TEST_ENVIRONMENT=$TELEGRAM_TEST_ENVIRONMENT (0 — основная, 1 — тестовая среда)" >&2
    echo "PUSHOK_MINIAPP_ENABLED=$MINIAPP_ENABLED; PUSHOK_STARS_PAYMENTS_ENABLED=$STARS_ENABLED" >&2
    [[ -z "$MINIAPP_URL" ]] || echo "Адрес Mini App: $MINIAPP_URL" >&2
    echo "СБП выключена; автоматический приём включается отдельно после настройки и проверки." >&2
    [[ -z "$ADMIN_ID" ]] || echo "Telegram ID владельца: $ADMIN_ID" >&2
  else
    echo "Существующие настройки и секреты будут сохранены." >&2
  fi
  if "$BOT_LAUNCH"; then
    echo "Telegram-бот: запуск polling вместе с кабинетом (Compose-профиль bot)." >&2
  else
    echo "Telegram-бот: новый запуск не запланирован; уже запущенный бот не останавливается." >&2
  fi
fi
choose CONFIRM "Начать установку пакетов и запуск сервисов?" 2 "Начать" "Выйти без изменений"
[[ "$CONFIRM" == 1 ]] || exit 0
if "$PLAN"; then echo "План собран. Режим --plan: изменения не выполнялись."; exit 0; fi
[[ "$(id -u)" == 0 ]] || { echo "Запустите: sudo bash setup.sh"; exit 1; }
command -v apt-get >/dev/null || { echo "Требуется Ubuntu/Debian с apt."; exit 1; }
cd "$ROOT_DIR"
INSTALL_STAGE="блокировка установщика"
command -v flock >/dev/null || { echo "Нужен flock из пакета util-linux." >&2; exit 1; }
exec 9<"$ROOT_DIR"
flock -n 9 || { echo "В этом каталоге уже работает установщик. Дождитесь его завершения." >&2; exit 1; }
if [[ "$COMPONENTS" != 1 ]]; then
  INSTALL_STAGE="проверка существующей конфигурации"
  command -v python3 >/dev/null || { echo "Для кабинета нужен python3 (Ubuntu: apt-get -o DPkg::Lock::Timeout=600 install python3)." >&2; exit 1; }
  preflight_args=()
  "$BOT_LAUNCH" || preflight_args+=(--allow-telegram-deferred)
  if ! "$NEW_CONFIG"; then
    bash scripts/staging_preflight.sh --config-only "${preflight_args[@]}"
  fi
  INSTALL_STAGE="подготовка пакетов и Docker"
  if "$NEW_CONFIG"; then
    apt-get update
    apt-get -o DPkg::Lock::Timeout=600 install -y openssl curl iproute2
    if ss -lntH "( sport = :$API_PORT )" | grep -q .; then echo "Локальный порт $API_PORT занят."; exit 1; fi
    if [[ "$HTTPS" == 2 ]] && ss -lntH '( sport = :80 or sport = :443 )' | grep -q .; then
      echo "80/443 заняты. Выберите вариант с существующим reverse proxy."; exit 1
    fi
  fi
  install_docker
  if "$NEW_CONFIG"; then
    if [[ -n "$(docker ps -a -q --filter "label=com.docker.compose.project=$PROJECT_NAME")" ]] || [[ -n "$(docker volume ls -q --filter "label=com.docker.compose.project=$PROJECT_NAME")" ]]; then
      echo "Compose-проект $PROJECT_NAME уже содержит ресурсы. Выберите другое имя; существующие данные не изменены."
      exit 1
    fi
  fi
  if "$NEW_CONFIG"; then
    umask 077
    DB_PASSWORD="$(openssl rand -hex 32)"
    SESSION_KEY="$(openssl rand -hex 32)"
    BOT_INTERNAL_SECRET="$(openssl rand -hex 32)"
    INSTALL_STAGE="создание приватной конфигурации"
    runtime write-env <<EOF
COMPOSE_PROJECT_NAME=$PROJECT_NAME
POSTGRES_DB=mtproxy_pushok
POSTGRES_USER=mtproxy_pushok
POSTGRES_PASSWORD=$DB_PASSWORD
DATABASE_URL=postgresql://mtproxy_pushok:$DB_PASSWORD@db:5432/mtproxy_pushok
SESSION_SIGNING_KEY=$SESSION_KEY
BOT_INTERNAL_SECRET=$BOT_INTERNAL_SECRET
TELEGRAM_BOT_TOKEN=$BOT_TOKEN
TELEGRAM_BOT_USERNAME=$BOT_USERNAME
PUSHOK_TELEGRAM_TEST_ENVIRONMENT=$TELEGRAM_TEST_ENVIRONMENT
PUSHOK_MINIAPP_ENABLED=$MINIAPP_ENABLED
PUSHOK_MINIAPP_URL=$MINIAPP_URL
PUSHOK_STARS_PAYMENTS_ENABLED=$STARS_ENABLED
PUSHOK_LICENSE_MODE=disabled
PUSHOK_LICENSE_SERVER=
PUSHOK_LICENSE_PUBLIC_KEY=
PUSHOK_SBP_PAYMENTS_ENABLED=0
PUSHOK_SBP_RECONCILIATION_ENABLED=0
PUSHOK_SBP_WEBHOOK_ENABLED=0
API_BIND_PORT=$API_PORT
PAYMENT_INSTRUCTIONS_B64=$PAYMENT_B64
EOF
    if [[ "$HTTPS" == 2 ]]; then
      printf '%s {\n reverse_proxy api:8000\n}\n' "$CABINET_DOMAIN" > Caddyfile
      cat > compose.override.yaml <<'EOF'
services:
  caddy:
    image: caddy:2
    restart: unless-stopped
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - mtproxy-pushok-caddy-data:/data
      - mtproxy-pushok-caddy-config:/config
    networks:
      - internal
      - edge
volumes:
  mtproxy-pushok-caddy-data:
  mtproxy-pushok-caddy-config:
networks:
  edge:
EOF
    fi
  fi
  python3 scripts/update_screen.py
  command -v curl >/dev/null || { apt-get update; apt-get -o DPkg::Lock::Timeout=600 install -y curl; }
  if "$PAYMENT_CHANGED" && ! "$NEW_CONFIG"; then
    INSTALL_STAGE="обновление инструкции оплаты"
    printf '%s' "$PAYMENT_B64" | runtime set-payment
  fi
  install -d -o 10001 -g 10001 -m 0700 .control
  INSTALL_STAGE="проверка итогового Compose"
  bash scripts/staging_preflight.sh "${preflight_args[@]}"
  INSTALL_STAGE="ожидание PostgreSQL"
  compose up -d db
  ready=false
  for attempt in $(seq 1 60); do
    if compose exec -T db sh -c 'pg_isready -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null; then ready=true; break; fi
    sleep 2
  done
  "$ready" || { echo "PostgreSQL не готов. Проверьте docker compose logs db."; exit 1; }
  INSTALL_STAGE="резервная копия PostgreSQL перед миграциями"
  runtime backup
  INSTALL_STAGE="миграции базы данных"
  migrations=(
    database/002_telegram_auth.sql
    database/003_bot_draft_idempotency.sql
    database/004_operator_bot_subscriptions.sql
    database/005_operator_notice_outbox.sql
    database/006_advertiser_notice_outbox.sql
    database/007_proxy_sponsor_registration.sql
    database/008_official_docker_engine.sql
    database/009_unified_engine_selection.sql
    database/010_slot_holds.sql
    database/011_placement_observations.sql
    database/012_placement_evidence.sql
    database/013_payment_attempts.sql
    database/014_flexible_tariff_prices.sql
    database/015_stars_checkout.sql
    database/016_sbp_web_checkout.sql
    database/017_sbp_background.sql
    database/018_sbp_webhook.sql
    database/019_sbp_review_revision.sql
    database/020_stars_invoice_link.sql
    database/021_telegram_test_environment.sql
    database/022_free_tariffs.sql
    database/023_admin_free_tariff.sql
    database/024_order_submissions.sql
    database/025_management_archive.sql
    database/026_auto_schedule.sql \
    database/027_promotion_runtime.sql
    database/028_promotion_revision.sql
    database/029_moderation_notifications.sql
    database/030_agent_activation_audit.sql
    database/031_agent_completion_audit.sql
    database/032_default_sponsor.sql
    database/033_campaign_lifecycle_notices.sql
    database/034_completed_campaign_archive.sql
    database/035_growth.sql
    database/036_wallet.sql
    database/037_referral_balance.sql
    database/038_wallet_controls_gifts.sql
    database/039_personal_gifts.sql \
    database/040_ruble_wallet_policy.sql
    database/041_short_referrals.sql
    database/042_campaign_admin_pricing.sql
    database/043_users_bonus_management.sql
    database/044_user_access.sql
    database/045_application_licenses.sql
    database/046_wallet_invoice_visibility.sql
    database/047_automatic_tag_selection.sql
    database/048_telegram_binding_jobs.sql
    database/049_campaign_analytics.sql
    database/050_verified_profiles.sql
    database/051_birthday_profile_sync.sql
    database/052_campaign_topics.sql
    database/053_hall_of_fame.sql
    database/054_hall_history_start.sql
    database/055_adult_channel_topic.sql
    database/056_owner_status.sql
    database/057_proxy_provisioning.sql
    database/058_community_profiles.sql
    database/059_ai_agent_profile.sql
    database/060_proxy_gateway.sql
    database/061_proxy_reserve.sql
    database/062_owner_migration_recovery.sql
    database/063_campaign_refunds.sql
    database/064_ai_moderation_rejection.sql
    database/065_telegram_launch_window.sql
    database/066_cabinet_rewards_and_reviews.sql
    database/067_wallet_bonus_spending.sql
    database/068_developer_profile.sql
    database/069_campaign_work.sql
    database/070_channel_moderation_blocks.sql
    database/071_fallback_notice_scope.sql
    database/072_moderator_and_friends.sql
    database/073_operator_decision_review.sql
    database/074_developer_grants.sql
    database/075_flow_account.sql
    database/076_flow_shop_rate_window.sql
    database/077_flow_phone_notifications.sql
    database/078_cabinet_passkeys.sql
    database/079_vpn_settings.sql
    database/080_pushok_ai_support.sql
    database/081_support_bot_actions.sql
    database/082_vpn_notice_copy.sql
    database/083_vpn_notice_chat_resume.sql
    database/084_direct_registrations.sql
    database/085_attribute_existing_registrations.sql
    database/086_support_languages.sql
    database/087_cabinet_notice_sender.sql
    database/088_recipient_messages.sql
    database/089_wallet_acquirers.sql
    database/090_telegram_tools.sql
    database/091_phone_verification.sql
    database/092_hall_flow_gifts.sql
    database/093_contest_gifts.sql
    database/094_tamada_events.sql
    database/095_contest_audit.sql
    database/096_flow_inline_login.sql
  )
  runtime migrate "${migrations[@]}"
  INSTALL_STAGE="назначение владельца"
  if [[ -n "$ADMIN_ID" ]]; then
    printf "BEGIN; UPDATE users SET is_owner=false WHERE is_owner; INSERT INTO users (telegram_user_id, role, is_owner) VALUES (%s, 'admin', true) ON CONFLICT (telegram_user_id) DO UPDATE SET role='admin',is_owner=true; COMMIT;\n" "$ADMIN_ID" |
      compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
  fi
  INSTALL_STAGE="сборка и запуск сервисов"
  if "$BOT_LAUNCH"; then
    compose --profile bot up --build -d
  else
    compose up --build -d
  fi
  INSTALL_STAGE="проверка ответа API и соединения с БД"
  port="$(runtime port)"
  runtime wait-api
  echo "Кабинет отвечает: http://127.0.0.1:$port"
  if "$BOT_LAUNCH"; then
    if [[ -z "$(compose --profile bot ps -q --status running bot)" ]]; then
      echo "Бот не работает. Проверьте: docker compose --profile bot ps bot; docker compose --profile bot logs --tail=50 bot. Не публикуйте секреты." >&2
      exit 1
    fi
    echo "Контейнер Telegram-бота запущен. Проверьте /start в Telegram; связь с реальным Telegram и доставка сообщений ещё не подтверждены."
  fi
  if [[ "$HTTPS" == 2 ]]; then echo "HTTPS: https://$CABINET_DOMAIN — проверьте DNS и доступ к 80/443."; fi
  if [[ "$HTTPS" == 1 && "$NEW_CONFIG" == true ]]; then echo "В существующем reverse proxy направьте https://$CABINET_DOMAIN на 127.0.0.1:$port."; fi
  echo "Домен входа Telegram зарегистрируйте у бота в BotFather."
fi
if [[ "$COMPONENTS" != 2 ]]; then
  INSTALL_STAGE="установка MTProxy"
  if [[ "$PROXY_ENGINE" == 1 ]]; then
    install_docker
    if ! command -v ss >/dev/null 2>&1; then
      apt-get update
      apt-get -o DPkg::Lock::Timeout=600 install -y iproute2
    fi
    echo "Далее: официальный Docker MTProxy, отдельный проект и подтверждение." >&2
    bash "$ROOT_DIR/install_official_docker.sh" <&3
  else
    echo "Далее: классический MTProxy, домен, порт и необязательный тег." >&2
    bash "$ROOT_DIR/install.sh" <&3
  fi
fi
echo "Настройка завершена. Живые Telegram, платежи и спонсор требуют отдельной проверки."
if [[ "$COMPONENTS" != 1 ]]; then echo ".env: 0600. Копия PostgreSQL перед миграциями: .backups (0700). Это не полная копия установки."; fi

if [[ "$COMPONENTS" != 1 && "$PWD" == /opt/mtproxy-pushok ]]; then bash scripts/install_updater.sh --install-only; fi
