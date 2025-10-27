# Спецификация интеграции с VoidAI (LLM API)

## 1. Общие сведения

- Точка интеграции: `src/services/voidai_api.py::get_llm_response`.
- HTTP-клиент: `aiohttp.ClientSession`.
- Эндпоинт: `POST https://api.voidai.app/v1/chat/completions`.
- Ключ берётся из переменной окружения `VOIDAI_API_KEY`, модель — из `VOIDAI_MODEL` (по умолчанию `gpt-4o-mini`).
- Перед каждым запросом промпт логируется в `spec/prompting/final_prompt.md`, что помогает анализировать обращения к модели.

## 2. Аутентификация

- Заголовок `Authorization: Bearer <VOIDAI_API_KEY>` обязателен.
- Телу запроса сопутствует `Content-Type: application/json`.
- При неудаче лог пишется через стандартный `logging` и вспомогательную функцию `notify_console`, чтобы ошибка была заметна в терминале.

## 3. Формирование промпта

### 3.1 Источники данных

- Роль (`role`) берётся из `AiConversationSettings.role`, либо используется дефолт `You are a helpful assistant.`.
- Цель и правила вывода подставляются конструктором промпта `build_prompt_content`:
  - Статический текст цели загружается из `spec/prompting/prompt_goal.md`.
  - Статические правила оформления ответа — из `spec/prompting/prompt_answering.md`.
- Динамический контекст формируется из FSM‑истории: до 50 последних сообщений чата, включая ответы бота (формат `<Имя>: сообщение`).

### 3.2 Структура payload

```json
{
  "model": "gpt-4o-mini",
  "messages": [
    {"role": "system", "content": "<role>"},
    {"role": "user", "content": "<собранный контекст>"}
  ]
}
```

> Контекст формируется как одна агрегированная запись — это результат `build_prompt_content`, включающий секции `# Цель`, `# Контекст`, `# Формат вывода`.

### 3.3 Ограничения и соглашения

- Поддерживается окно из 50 сообщений (`MAX_HISTORY_MESSAGES`); более ранние реплики не попадают к модели.
- Параметры генерации (`temperature`, `max_tokens`) не задаются и берутся по умолчанию у VoidAI.
- Перед запросом в файл `final_prompt.md` записываются пять пустых строк, строка `ПРОМПТ ОТПРАВЛЯЕТСЯ В <ISO timestamp>`, затем значения `role` и `content`, и три завершающих перевода строки.

## 4. Последовательность взаимодействия

```mermaid
sequenceDiagram
    participant Bot
    participant Builder as build_prompt_content
    participant Log as final_prompt.md
    participant VoidAI

    Bot->>Builder: Собрать content (goal, history, format)
    Builder-->>Bot: Строка промпта
    Bot->>Log: Пишет таймштамп, role, content
    Bot->>VoidAI: POST /chat/completions
    VoidAI-->>Bot: JSON с choices[0].message.content
    alt status != 200 или исключение
        VoidAI-->>Bot: Ошибка
        Bot->>Bot: Логирование + notify_console
        Bot-->>Caller: None
    else OK
        Bot-->>Caller: Текст ответа
    end
```

## 5. Сценарии вызова

1. **Отложенный ответ (инициатива).** Передаётся история `history[-50:]`, собранная в режиме ожидания тишины, режим `initiative`.
2. **Ответ на цитату.** Используется актуальная история, в том числе ответ бота, режим `direct`; перед запросом отправляется `typing`‑индикатор и выдерживается 1‑секундная пауза.

## 6. Требования к окружению и отладке

- Обязательные переменные: `BOT_TOKEN`, `VOIDAI_API_KEY`, `VOIDAI_MODEL`, `DATABASE_PATH`. Значения загружаются через `python-dotenv` из `.env`.
- Для отладки можно проверять файл `spec/prompting/final_prompt.md`, где фиксируются последние обращения, и логи в консоли (`Sending PROPMT !`).
- При сетевых ошибках вызывающий код должен корректно обработать `None`, чтобы не отправлять пустое сообщение в чат.
