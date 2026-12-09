# Production Docker Runbook

Деплой и эксплуатация Telegram-бота **Бригадир**.

## 0. Production на `sergprod`

| Поле | Значение |
| --- | --- |
| Сервер | `ssh sergprod`, пользователь `root` |
| Основной репозиторий | `/root/projects/Brigadir`, ветка `main` |
| Production | `/opt/Brigadir`, detached worktree на коммите релиза |
| Compose file | `/opt/Brigadir/docker-compose.yml` |
| Compose project / service | `ai-chating-bot` / `bot` |
| Container / image | `ai-chating-bot` / `ai-chating-bot-bot` |
| Container user / restart policy | `aibottg` / `unless-stopped` |
| DB volume | `ai-chating-bot_bot_data` → `/data` |
| DB path в контейнере | `/data/db.sqlite3` |
| Logs volume | `ai-chating-bot_bot_logs` → `/app/logs` |
| Конфигурация | `/etc/brigadir/brigadir.env`, режим `0600`. На него указывает `/opt/Brigadir/.env` |
| Резервные копии | `/var/backups/brigadir/` |

Подключитесь командой `ssh sergprod`. Команды обслуживания выполняются из каталога релиза.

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

## 2. Разработка и проверка

Работайте в `/root/projects/Brigadir`. Для параллельной задачи создайте от нужного коммита отдельную ветку с помощью `git worktree add` в соседнем каталоге под `/root/projects`. Список рабочих деревьев показывает `git worktree list`.

Запускайте тесты в каталоге разработки с Python-зависимостями из `requirements.txt`. У каждого тестового запуска должна быть своя база. Пример для активированного окружения в worktree:

```bash
(
  set -e
  test_dir=$(mktemp -d)
  trap 'rm -rf -- "$test_dir"' EXIT
  export DATABASE_PATH="$test_dir/db.sqlite3"
  export BOT_TOKEN='123456:test-token' OPENAI_API_KEY='test-key' DEEPSEEK_API_KEY=''
  python -m unittest discover -s tests
)
```

Для ручной проверки с Telegram используйте отдельного тестового бота, свою конфигурацию, базу и логи. Штатный Compose-файл задаёт фиксированное имя контейнера `ai-chating-bot` и предназначен для production.

## 3. Проверка развёртывания

Серверу нужны Docker с Compose и исходящий HTTPS-доступ к Telegram и провайдерам AI. Проверка путей, конфигурации и подключённых томов:

```bash
cd /opt/Brigadir
git -C /root/projects/Brigadir worktree list
readlink -e .env
docker compose -p ai-chating-bot config --quiet
docker inspect ai-chating-bot --format '{{range .Mounts}}{{println .Name .Destination}}{{end}}'
```

`readlink` должен вывести `/etc/brigadir/brigadir.env`. Compose задаёт `DATABASE_PATH=/data/db.sqlite3`. Имена production-томов и точки монтирования приведены в разделе 0. SQLite, журналы и snapshots истории сохраняются между обновлениями образа.

## 4. Проверка Telegram после первого старта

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

## 5. Обычная эксплуатация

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

## 6. Обновление production

Опубликуйте проверенный коммит в `main`. На `sergprod` обновите основной репозиторий и выберите точный SHA релиза. Переключение worktree меняет только файлы на диске. Работающий контейнер обновляется командой `up` после успешной сборки.

```bash
(
  set -eu
  cd /root/projects/Brigadir
  git fetch origin main
  git merge --ff-only origin/main
  cd /opt/Brigadir
  test -z "$(git status --porcelain)"
  read -r -p 'Введите SHA проверенного коммита релиза: ' release_sha
  test -n "$release_sha"
  release_commit=$(git rev-parse --verify --end-of-options "${release_sha}^{commit}")
  git merge-base --is-ancestor "$release_commit" origin/main
  git switch --detach "$release_commit"
  docker compose -p ai-chating-bot config --quiet
  docker compose -p ai-chating-bot build bot
  docker compose -p ai-chating-bot up -d --no-build bot
  docker compose -p ai-chating-bot ps
)
```

После запуска проверьте, что приложение открыло рабочую БД и начало Telegram polling. При ошибке сборки запущенный контейнер продолжает обслуживать пользователей. Действующую версию исходников можно сверить с `/app/src` в контейнере.

Исторические копии данных хранятся в закрытом каталоге `/var/backups/brigadir/`. Для отдельного снимка работающей SQLite используйте SQLite Backup API.

### Локальные релизы из Telegram

Функция включается после установки двух отдельных сервисов на хосте. Первый запуск версии с этой интеграцией выполняется штатным способом. Оба сервиса устанавливаются из проверенной версии кода вне каталогов, доступных на запись Codex. Python-окружения сервисов должны иметь `aiohttp`; отдельное окружение для тестов использует `requirements.txt`.

- Создайте отдельного непривилегированного пользователя для Codex с чистой конфигурацией и отдельными учётными данными провайдера. Установите Codex с поддержкой именованных профилей App Server. Воркер проверяет изоляцию перед обращением к модели. Рабочее состояние в `/var/lib/brigadir-codex/state` доступно только этому пользователю. Сокет `/run/brigadir-codex/worker.sock` доступен контейнеру через выделенную группу `brigadir-bot`. Директория сокета должна иметь setgid этой группы и права на проход для контейнера.
- Подготовьте доступный воркеру только на чтение bare-репозиторий `/var/lib/brigadir-source/source.git`. Ветка `brigadir-local-release` указывает на фактический SHA production. Каталог `/var/lib/brigadir-codex/releases` предназначен для передачи Git bundles из воркера в сервис релизов.
- Установите привилегированный сервис релизов под root. Он принимает только SHA и обслуживает свой сокет `/run/brigadir-deploy/deploy.sock`. Создайте каталог сокета с владельцем root, группой `brigadir-bot` и правами `0750`. Пользователь Codex вне группы `brigadir-bot` и вне группы Docker. Docker socket в контейнер бота не монтируется.
- Установите проверенный `ops/source-work.compose.yml` в `/etc/brigadir/source-work.compose.yml` под владельцем root. В production env задайте `BRIGADIR_BOT_SOCKET_GID` равным числовому GID группы `brigadir-bot`. Включайте этот override при ручном обновлении после запуска обоих сервисов.

Команды запуска сервисов для unit-файлов с автоперезапуском:

```text
/opt/brigadir-host-venv/bin/python /usr/local/libexec/brigadir-codex-worker.py --socket /run/brigadir-codex/worker.sock --state-dir /var/lib/brigadir-codex/state --source-repo /var/lib/brigadir-source/source.git --base-ref refs/heads/brigadir-local-release --release-dir /var/lib/brigadir-codex/releases --codex-bin /usr/local/bin/codex --test-python /opt/brigadir-test-venv/bin/python
/opt/brigadir-host-venv/bin/python /usr/local/libexec/brigadir-deploy.py serve --socket-group brigadir-bot
```

Владелец бота просит задеплоить готовую правку в той же теме. Воркер проверяет тесты и создаёт локальный коммит. Сервис релизов импортирует его в основной репозиторий, проверяет, что он продолжает действующий релиз, и собирает только сервис `bot`. После подтверждения готовности локальный `main` продвигается до коммита релиза. Отдельная ветка для сессии не создаётся. Изменения в файлах сборки и управления деплоем проходят штатный ручной путь. В сообщении по завершении бот указывает SHA и результат. При сбое сборки текущий контейнер продолжает работу. Если статус запуска после замены неизвестен, проверьте новый контейнер и БД вручную по журналу сервиса; прерванные деплои автоматически не повторяются.

## 7. Debug checklist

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

## 8. Env reference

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

## 9. Переход с VoidAI на OpenAI

1. Создать project API key в API-организации, на которую начислены кредиты.
2. В `/etc/brigadir/brigadir.env` заменить настройки провайдера, сохранив Telegram token,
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

В файле `/etc/brigadir/brigadir.env`:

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

## 10. Связанные spec-layer артефакты

- `spec/README.md` - индекс spec-layer и ссылки на runbook;
- `spec/architecture.md` - архитектурная модель;
- `spec/l1-scope.md` - L1 scope;
- `spec/api/telegram-interface.yaml` - Telegram interface;
- `spec/policies/runtime-resilience-policy.md` - восстановление polling и перезапуск процесса через Docker;
- `spec/policies/observability-policy.md` - logging/observability правила.
