# Production Docker Runbook

Хендофф по первому деплою, проверке, последующим обновлениям и аварийному
откату Telegram-бота **Бригадир** на production-сервере.

## 1. Контекст

Runtime:

- Python 3.10+ в Docker-образе `python:3.11-slim`;
- `aiogram` polling, без входящего HTTP-порта;
- SQLite через `aiosqlite`;
- VoidAI-compatible chat completions;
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

Важно: не использовать `docker compose down -v` на production, если не нужно
удалить базу и логи.

Пользователи:

- host deploy user на production: `aibottg`;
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
docker compose config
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
- доступ к VoidAI endpoint;
- Docker Engine;
- Docker Compose plugin, проверяется командой `docker compose version`;
- доступ к репозиторию или возможность скопировать проект.

Рекомендуемый каталог:

```bash
/opt/ai-chating-bot
```

## 4. Первый деплой

Создать каталог и положить туда проект:

```bash
sudo id aibottg || sudo useradd --create-home --shell /bin/bash aibottg
sudo mkdir -p /opt/ai-chating-bot
sudo chown aibottg:aibottg /opt/ai-chating-bot
sudo -iu aibottg
cd /opt/ai-chating-bot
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
VOIDAI_API_KEY=voidai_api_key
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
docker compose up -d --build
```

Проверить статус:

```bash
docker compose ps
docker compose logs -f --tail=200 bot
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
docker compose ps
```

Логи:

```bash
docker compose logs -f --tail=200 bot
```

Перезапуск без пересборки:

```bash
docker compose restart bot
```

Остановить:

```bash
docker compose stop bot
```

Запустить остановленный сервис:

```bash
docker compose up -d bot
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

Все команды выполнять из deploy-каталога:

```bash
cd /opt/ai-chating-bot
```

Зафиксировать текущую версию:

```bash
git rev-parse --short HEAD
docker compose ps
```

Сделать остановку и backup SQLite перед изменениями:

```bash
mkdir -p backups
docker compose stop bot
docker compose cp bot:/data/db.sqlite3 "./backups/db.sqlite3.$(date -u +%Y%m%dT%H%M%SZ)"
```

Получить новую версию:

```bash
git pull --ff-only
```

Проверить конфигурацию:

```bash
docker compose config
```

Пересобрать и запустить:

```bash
docker compose up -d --build bot
```

Проверить после обновления:

```bash
docker compose ps
docker compose logs -f --tail=200 bot
```

Acceptance для обновления:

- контейнер остается `Up`;
- в логах нет `Fatal error during bot runtime`;
- база открывается без ошибок миграции;
- Telegram polling восстановился;
- smoke command в Telegram проходит.

## 8. Быстрый hotfix без изменения секретов

Если нужно доставить локально подготовленные файлы без `git pull`, скопировать
проект на сервер, не перезаписывая `.env`, затем:

```bash
cd /opt/ai-chating-bot
docker compose config
docker compose up -d --build bot
docker compose logs -f --tail=200 bot
```

Перед копированием убедиться, что `.env`, `backups/`, локальные базы и логи не
попадают в архив или rsync.

## 9. Откат

Откат к предыдущему commit:

```bash
cd /opt/ai-chating-bot
docker compose stop bot
git log --oneline -5
git checkout <previous_good_commit>
docker compose up -d --build bot
docker compose logs -f --tail=200 bot
```

Если нужно откатить SQLite из backup:

```bash
docker compose stop bot
docker compose cp ./backups/<backup-file> bot:/data/db.sqlite3
docker compose run --rm --user root --entrypoint sh bot -c "chown aibottg:aibottg /data/db.sqlite3"
docker compose up -d bot
docker compose logs -f --tail=200 bot
```

После аварийного отката вернуть рабочую ветку в нормальное состояние:

```bash
git switch <production_branch>
```

## 10. Debug checklist

Контейнер не стартует или перезапускается:

```bash
docker compose ps
docker compose logs --tail=200 bot
```

Частые причины:

- нет `BOT_TOKEN` или `VOIDAI_API_KEY`;
- `.env` содержит неверный формат;
- `DATABASE_PATH` изменен на несуществующий путь;
- сервер не имеет outbound HTTPS к Telegram или VoidAI;
- у бота нет нужных Telegram admin rights.

Проблемы VoidAI:

- проверить `VOIDAI_API_KEY`, `VOIDAI_MODEL`, `VOIDAI_SPAM_MODEL`, `QUIZ_MODEL`;
- смотреть `bot.log` и `final_prompt.md` внутри `/app/logs`;
- при provider errors проверить статус и тело ответа в логах.

Проблемы с контекстом после рестарта:

- проверить volume `bot_logs`;
- проверить наличие snapshots в `/app/logs/chats_history/`;
- убедиться, что не выполнялся `docker compose down -v`.

## 11. Env reference

Обязательные:

```env
BOT_TOKEN=telegram_bot_token
VOIDAI_API_KEY=voidai_api_key
```

Рекомендуемые:

```env
BOT_OWNER_USER_IDS=5281851429,242849534
VOIDAI_MODEL=gpt-4o-mini
VOIDAI_SPAM_MODEL=gpt-4o-mini
QUIZ_MODEL=gpt-4o-mini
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

## 12. Связанные spec-layer артефакты

- `spec/README.md` - индекс spec-layer и ссылки на runbook;
- `spec/architecture.md` - архитектурная модель;
- `spec/l1-scope.md` - L1 scope;
- `spec/api/telegram-interface.yaml` - Telegram interface;
- `spec/policies/runtime-resilience-policy.md` - retry/reconnect поведение;
- `spec/policies/observability-policy.md` - logging/observability правила.
