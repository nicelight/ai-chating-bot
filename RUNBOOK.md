# Production Docker Runbook

Деплой и эксплуатация Telegram-бота **Бригадир**.

## 0. Production на `sergprod`

| Поле | Значение |
| --- | --- |
| Сервер | `sergprod` (текущая машина) |
| Каталог приложения | `/opt/Brigadir` |
| Compose file | `/opt/Brigadir/docker-compose.yml` |
| Compose project / service | `ai-chating-bot` / `bot` |
| Container / image | `ai-chating-bot` / `ai-chating-bot-bot` |
| Container user / restart policy | `aibottg` / `unless-stopped` |
| DB volume | `ai-chating-bot_bot_data` → `/data` |
| DB path в контейнере | `/data/db.sqlite3` |
| Logs volume | `ai-chating-bot_bot_logs` → `/app/logs` |
| Env file | `/opt/Brigadir/.env`, режим `0600` |
| Backups | `/opt/Brigadir/backups/` |

Бригадир уже развёрнут на `sergprod`. На этой машине команды выполняются
локально из production checkout:

```bash
cd /opt/Brigadir
```

Проверка перед обновлением:

```bash
git status --short
git log -1 --format='%h %cs %s'
docker compose -p ai-chating-bot ps
docker compose -p ai-chating-bot config --quiet
```

Для обслуживания нужны права на работу с production checkout и Docker.
Сервер общий: Docker-операции ограничивать этим Compose project и сервисом `bot`.
Серверный `.env` хранится отдельно от кода; не перезаписывать его локальной копией.

## 1. Контекст

Runtime:

- Python 3.10+ в Docker-образе `python:3.11-slim`;
- `aiogram` polling, без входящего HTTP-порта;
- SQLite через `aiosqlite`;
- Native OpenAI chat completions;
- layered monolith, vertical slices в `src/slices/`.

Деплойные файлы:

- `Dockerfile` - сборка runtime-образа;
- `docker-compose.yml` - запуск одного сервиса `bot`;
- `.env.example` - шаблон переменных окружения без секретов;
- `.env` - реальные секреты сервера, не коммитить и не отдавать в чат.

Persisted state:

- Docker volume `bot_data` монтируется в `/data`;
- Docker volume `bot_logs` монтируется в `/app/logs`;
- SQLite по умолчанию: `/data/db.sqlite3`;
- логи и snapshots истории: `/app/logs`.

Важно: не использовать `docker compose -p ai-chating-bot down -v` на production, если не нужно
удалить базу и логи.

Пользователи:

- runtime user внутри Docker-контейнера: `aibottg`;
- Docker/Compose не должны управлять чужими контейнерами, volumes, networks или
  published ports других приложений.

## 2. Предварительная проверка перед деплоем

На машине разработки:

```bash
python -m compileall -q src tests
python -m unittest discover -s tests
pytest
```

Проверить, что деплойные файлы валидны:

```bash
docker compose -p ai-chating-bot config --quiet
```

Проверить, что в репозиторий не попадает `.env`:

```bash
git status --short
git check-ignore .env
```

## 3. Требования к серверу

На сервере должны быть:

- Linux host с outbound HTTPS `TCP/443`;
- доступ к `api.telegram.org`;
- доступ к OpenAI endpoint;
- Docker Engine;
- Docker Compose plugin, проверяется командой `docker compose version`;
- доступ к репозиторию или возможность скопировать проект.

Каталог развёртывания на `sergprod` — `/opt/Brigadir`.

## 4. Первый деплой

На `sergprod` бот уже развёрнут. Для обновления используйте раздел 7.
Эти шаги предназначены для установки с нуля.

На сервере создать каталог и получить проект:

```bash
sudo id aibottg || sudo useradd --create-home --shell /bin/bash aibottg
sudo usermod -aG docker aibottg
sudo mkdir -p /opt/Brigadir
sudo chown aibottg:aibottg /opt/Brigadir
sudo -iu aibottg
cd /opt/Brigadir
git clone <repo-url> .
```

Если репозиторий уже скопирован другим способом, убедиться, что есть файлы:

```bash
ls -la Dockerfile docker-compose.yml requirements.txt src
```

Подготовить `.env` на сервере. Секреты уже должны лежать в этом файле:

```bash
test -f .env
chmod 600 .env
```

Минимально необходимые переменные:

```env
BOT_TOKEN=telegram_bot_token
OPENAI_API_KEY=openai_api_key
BOT_OWNER_USER_IDS=5281851429,242849534
```

Production Compose сам задает:

```env
DATABASE_PATH=/data/db.sqlite3
PYTHONUNBUFFERED=1
```

Значение `DATABASE_PATH` в `docker-compose.yml` имеет приоритет над `env_file`.
Для production не менять его без отдельного решения по persisted storage.

Собрать и запустить:

```bash
docker compose -p ai-chating-bot up -d --build
```

Проверить статус:

```bash
docker compose -p ai-chating-bot ps
docker compose -p ai-chating-bot logs --tail=100 bot
```

Ожидаемое поведение первого старта:

- контейнер `ai-chating-bot` в статусе `Up`;
- база создается или мигрируется автоматически;
- в логах есть `Starting bot runtime`;
- бот запускает Telegram polling;
- входящий порт не публикуется.

## 5. Проверка Telegram после первого старта

Минимум:

- бот добавлен в группу;
- privacy mode у BotFather соответствует сценарию использования;
- группа разрешена владельцем через `/addclientgroup <group_id>`.

Для модерации нужны Telegram-права администратора:

- удаление спама: право удалять сообщения;
- автобан: право банить участников;
- мут за мат: право ограничивать участников.

Быстрые smoke checks:

```text
/start
/help
/addclientgroup <group_id>
```

Для групповых сценариев проверить, что бот отвечает только в разрешенных
группах и что логи не содержат fatal errors.

## 6. Обычная эксплуатация

Статус:

```bash
docker compose -p ai-chating-bot ps
```

Логи:

```bash
docker compose -p ai-chating-bot logs --tail=100 bot
```

Перезапуск без пересборки:

```bash
docker compose -p ai-chating-bot restart bot
```

Остановить:

```bash
docker compose -p ai-chating-bot stop bot
```

Запустить остановленный сервис:

```bash
docker compose -p ai-chating-bot up -d bot
```

Зайти в контейнер:

```bash
docker exec -it ai-chating-bot sh
```

Проверить persisted paths внутри контейнера:

```bash
ls -la /data
ls -la /app/logs
```

## 7. Последующие обновления на production

На `sergprod` перейти в каталог действующего развёртывания:

```bash
cd /opt/Brigadir
```

Перед обновлением проверить `git status --short`. Если checkout содержит правки,
сохранить и сопоставить их с релизом до `git pull` или копирования файлов.

Зафиксировать текущую версию:

```bash
git status --short
git rev-parse HEAD
docker compose -p ai-chating-bot ps
```

Сделать backup данных перед обновлением:

```bash
backup_dir="./backups/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup_dir"
docker compose -p ai-chating-bot stop bot
docker compose -p ai-chating-bot cp bot:/data "$backup_dir/data"
test -s "$backup_dir/data/db.sqlite3"
```

Получить новую версию (только для чистого checkout):

```bash
git pull --ff-only
```

Проверить конфигурацию:

```bash
docker compose -p ai-chating-bot config --quiet
```

Пересобрать и запустить:

```bash
docker compose -p ai-chating-bot up -d --build bot
```

Проверить после обновления:

```bash
docker compose -p ai-chating-bot ps
docker compose -p ai-chating-bot logs --tail=100 bot
```

Acceptance для обновления:

- контейнер остается `Up`;
- в логах нет `Fatal error during bot runtime`;
- база открывается без ошибок миграции;
- Telegram polling восстановился;
- smoke command в Telegram проходит.

## 8. Быстрый hotfix без изменения секретов

Если нужно доставить локально подготовленные файлы без `git pull`, скопировать
файлы на `sergprod`, сохранив серверный `.env`, затем:

```bash
cd /opt/Brigadir
docker compose -p ai-chating-bot config --quiet
docker compose -p ai-chating-bot up -d --build bot
docker compose -p ai-chating-bot logs --tail=100 bot
```

Использовать список файлов релиза. До копирования сделать backup по разделу 7 и
сравнить одноимённые серверные файлы. Исключить `.env*`, `.git/`, `.venv/`,
`backups/`, `logs/`, `data/`, `*.sqlite3*`, `__pycache__/`. Не использовать `--delete`.


## 10. Debug checklist

Контейнер не стартует или перезапускается:

При ошибке запуска бот завершает процесс; Docker с `restart: unless-stopped`
запускает его заново. Внутри работающего polling сетевые сбои обрабатывает
aiogram. При прямом запуске Python без supervisor автоматического перезапуска
нет. После перезапуска возможны пропущенные сообщения.

```bash
docker compose -p ai-chating-bot ps
docker compose -p ai-chating-bot logs --tail=200 bot
```

Частые причины:

- нет `BOT_TOKEN` или `OPENAI_API_KEY`;
- `.env` содержит неверный формат;
- `DATABASE_PATH` изменен на несуществующий путь;
- сервер не имеет outbound HTTPS к Telegram или OpenAI;
- у бота нет нужных Telegram admin rights.

Проблемы OpenAI:

- проверить `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_SPAM_MODEL`, `QUIZ_MODEL`;
- смотреть `bot.log` и `final_prompt.md` внутри `/app/logs`;
- при provider errors проверить статус HTTP и безопасные метаданные в логах.

Проблемы с контекстом после рестарта:

- проверить volume `bot_logs`;
- проверить наличие snapshots в `/app/logs/chats_history/`;
- убедиться, что не выполнялся `docker compose -p ai-chating-bot down -v`.

## 11. Env reference

Обязательные:

```env
BOT_TOKEN=telegram_bot_token
OPENAI_API_KEY=openai_api_key
```

Рекомендуемые:

```env
BOT_OWNER_USER_IDS=5281851429,242849534
OPENAI_MODEL=gpt-6.2-sol
OPENAI_SPAM_MODEL=gpt-6-luna
QUIZ_MODEL=gpt-6.2-sol
COUNT_NEW_MSG=5
INACTIVE_TIME_SEC=30
DEBUG=false
```

Антиспам:

```env
SPAM_VOTE_THRESHOLD=0.4
SPAM_AUTO_BAN_THRESHOLD=0.8
SPAM_VOTE_TIMEOUT_MINUTES=120
SPAM_VOTE_CHECK_INTERVAL_SECONDS=60
SPAM_AUDIT_RETENTION_DAYS=90
```

Daily quiz:

```env
QUIZ_VOTE_DURATION_MINUTES=10
QUIZ_CHECK_INTERVAL_SECONDS=60
```

## 12. Переход с VoidAI на OpenAI

1. Создать project API key в API-организации, на которую начислены кредиты.
2. В существующем `.env` заменить настройки провайдера, сохранив Telegram token,
   пути и остальные настройки:

   ```env
   OPENAI_API_KEY=your_openai_project_key
   OPENAI_MODEL=gpt-6.2-sol
   OPENAI_SPAM_MODEL=gpt-6-luna
   ```

3. Удалить устаревшие `VOIDAI_API_KEY`, `VOIDAI_MODEL`, `VOIDAI_SPAM_MODEL`.
   Они больше не используются и не заменяют OpenAI credentials.
4. Удалить старый `QUIZ_MODEL`, чтобы викторина наследовала основную модель, либо
   явно задать доступную OpenAI-модель. Пустые model-настройки используют defaults.
5. Пересобрать и перезапустить бот по обычной процедуре обновления выше.

Нативный endpoint: `https://api.openai.com/v1/chat/completions`.
Новые записи аудита содержат provider `openai`; исторические `voidai` читаются
без изменения базы. Само редактирование кода не переключает запущенный сервер.

### DeepSeek для /multiagent

В серверном `/opt/Brigadir/.env`:

```env
DEEPSEEK_API_KEY=your_deepseek_key
DEEPSEEK_MODEL=deepseek-flash
```

Ключ необязателен для запуска бота. Без него работает обычный OpenAI-режим,
включение `/multiagent` отклоняется. После изменения `.env` пересоздать контейнер:
`docker compose -p ai-chating-bot up -d --force-recreate bot`. Админ разрешённой группы включает
`/multiagent on`; настройка сохраняется в SQLite. Второй провайдер оплачивается
отдельно в DeepSeek, кредиты OpenAI на него не распространяются.

### Кредиты и остановка AI

В API Platform Billing оставить **Auto-reload OFF**, если автоматическая покупка
кредитов не нужна. Бот не настраивает автопополнение и не покупает кредиты.
Бесплатные кредиты расходуются раньше купленных; их срок действия виден в
**Credit grants**.

При HTTP 429 с billing/quota-кодом (`credit_balance_exhausted`,
`organization_spend_limit_exceeded`, `project_spend_limit_exceeded`,
`organization_usage_limit_exceeded`, `insufficient_quota`) бот останавливает
последующие AI-запросы до перезапуска процесса. При обычном rate limit или
временной сетевой ошибке постоянная блокировка не включается. Остаются команды,
карма, обычная модерация и завершение уже начатых викторин/голосований.

Для восстановления сначала проверить кредиты и ограничения в API Platform,
затем перезапустить бот. Остановка реагирует на ответ провайдера; это не контроль
остатка кошелька и не гарантия строго нулевого перерасхода при задержке биллинга.

## 13. Связанные spec-layer артефакты

- `spec/README.md` - индекс spec-layer и ссылки на runbook;
- `spec/architecture.md` - архитектурная модель;
- `spec/l1-scope.md` - L1 scope;
- `spec/api/telegram-interface.yaml` - Telegram interface;
- `spec/policies/runtime-resilience-policy.md` - восстановление polling и перезапуск процесса через Docker;
- `spec/policies/observability-policy.md` - logging/observability правила.
