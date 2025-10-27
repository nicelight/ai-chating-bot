# Спецификация логики бота

Документ описывает актуальное поведение Telegram‑бота `ai-chating-bot` согласно коду в каталоге `src/`.

## 1. Назначение и обзор

- Бот работает в групповых и супергрупповых чатах Telegram и отвечает с задержкой, чтобы не мешать живому разговору.
- После команды `/startconv` он копит реплики участников, ждёт период тишины `INACTIVE_TIME_SEC` и затем отправляет один ответ от LLM (VoidAI).
- Режим «быстрого ответа» срабатывает, если пользователь отвечает на сообщение бота (reply): тогда запрос к LLM выполняется сразу, без ожидания тишины.
- Пользователь может задать роль модели через `/role`, цель общения через `/goal`, а также остановить бота командой `/stopconv`.
- История сообщений хранится в FSM‑состоянии и поддерживает до 50 последних записей (`MAX_HISTORY_MESSAGES`). Для отложенного ответа используется буфер `pending_history`, куда попадают свежие сообщения с момента последнего ответа.

## 2. Машина состояний

```mermaid
stateDiagram-v2
    [*] --> Inactive
    Inactive --> Listening: /startconv
    Listening --> Inactive: /stopconv

    state Listening {
        [*] --> Collecting
        Collecting --> WaitingSilence: таймер запущен
        WaitingSilence --> Responding: тишина подтверждена
        Responding --> Paused: ответ отправлен
        Paused --> Collecting: накоплено COUNT_NEW_MSG сообщений
    }

    Listening --> ReplyFlow: пользователь ответил боту
    Paused --> ReplyFlow
    ReplyFlow --> Listening
```

## 3. Поток обработки группового сообщения

```mermaid
flowchart TD
    A[Новое сообщение] --> B{Ответ на бота?}
    B -- Да --> R[Хендлер reply<br/>handle_reply_to_bot]
    B -- Нет --> C[Хендлер группы<br/>handle_group_messages]

    C --> C1[history += сообщение<br/>обрезка до 50]
    C1 --> C2[pending_history += сообщение]
    C2 --> C3[UPDATE message_count<br/>и last_message_time]
    C3 --> C4{msg_count+1 >= COUNT_NEW_MSG?}
    C4 -- Нет --> C5[Выход]
    C4 -- Да --> C6[Создать background task<br/>conversation_processing_task]

    R --> R1[history += сообщение<br/>pending_history += сообщение]
    R1 --> R2[UPDATE message_count]
    R2 --> R3[Формирование промпта]
    R3 --> R4[Typing + запрос в VoidAI]
    R4 --> R5[Ответ пользователю]
    R5 --> R6[history += ответ бота,<br/>pending_history очищена,<br/>message_count сброшен]
```

## 4. Отложенный ответ после периода тишины

```mermaid
sequenceDiagram
    participant User as Участники
    participant Bot as Bot
    participant FSM as FSM storage
    participant DB as SQLite
    participant LLM as VoidAI
    participant Log as final_prompt.md

    User->>Bot: Сообщения накапливаются
    Bot->>FSM: pending_history += msg (до 50)
    Bot->>DB: message_count += 1, last_message_time = now
    Note over Bot: После достижения COUNT_NEW_MSG создаётся фон. задача
    Bot->>Bot: conversation_processing_task
    Bot->>DB: last_message_time <= now - INACTIVE_TIME_SEC ?
    alt Тишина подтверждена
        Bot->>FSM: history[-50]
        Bot->>LLM: build_prompt_content(goal, history, "initiative")
        Bot->>Log: Запись role/content + таймштамп
        Bot->>LLM: POST /chat/completions
        LLM-->>Bot: Ответ
        Bot->>User: Сообщение в чат (reply/send_message)
        Bot->>FSM: history += ответ бота, pending_history = []
        Bot->>DB: message_count = 0
    else Новые сообщения
        Bot->>Bot: Задача завершается, pending_history сохраняется
    end
```

## 5. Быстрый ответ на реплай

```mermaid
sequenceDiagram
    participant User as Пользователь
    participant Bot as Bot
    participant FSM as FSM storage
    participant DB as SQLite
    participant LLM as VoidAI

    User->>Bot: Reply на сообщение бота
    Bot->>DB: Проверка is_active
    Bot->>FSM: history/pending_history += сообщение (до 50)
    Bot->>DB: message_count += 1
    Bot->>Bot: ChatActionSender (typing) + 1s delay
    Bot->>LLM: build_prompt_content(goal, history, "direct")
    LLM-->>Bot: Ответ
    Bot->>User: Reply с ответом
    Bot->>FSM: history += ответ бота, pending_history = []
    Bot->>DB: message_count = 0
```

## 6. История и таймеры

- `MAX_HISTORY_MESSAGES = 50` ограничивает объём контекста, который передаётся LLM.
- `history` хранит скользящее окно из сообщений участников и самого бота.
- `pending_history` содержит только новые реплики после последнего ответа; если фоновой задаче не удалось отправить ответ (в чате была активность), буфер сохраняется.
- `COUNT_NEW_MSG` определяет длину «паузы» после ответа (значение берётся из `.env`, например `2`).
- `INACTIVE_TIME_SEC` задаёт минимальную тишину перед запуском LLM (настраивается через `.env`).
- Все обновления `message_count` и `last_message_time` выполняются в БД, что позволяет перезапустить бот без потери счётчиков.

## 7. Команды

| Команда        | Где работает              | Действие                                                                                       |
|----------------|---------------------------|--------------------------------------------------------------------------------------------------|
| `/start`       | личные/группы             | Приветствие (обработчик `handlers/common.py`).                                                  |
| `/startconv`   | только группы/супергруппы | Создаёт запись в `Groups`, включает `is_active = 1`, сбрасывает счётчик до `COUNT_NEW_MSG`.      |
| `/stopconv`    | только группы/супергруппы | Выключает режим автоответов (`is_active = 0`).                                                   |
| `/role <...>`  | только группы/супергруппы | Сохраняет роль модели в `AiConversationSettings.role`.                                          |
| `/goal <...>`  | только группы/супергруппы | Сохраняет цель в `AiConversationSettings.goal` (используется в конструкторе промпта).           |

## 8. Дополнительные особенности

- Бот показывает индикатор набора (typing) через `ChatActionSender` перед каждым обращением к VoidAI. В режиме reply добавлена принудительная задержка 1 секунда, чтобы индикатор был заметен в клиенте.
- Перед отправкой запроса в VoidAI записывается лог в `spec/prompting/final_prompt.md`: пять пустых строк, строка `ПРОМПТ ОТПРАВЛЯЕТСЯ В <timestamp>`, затем поля `role` и `content`, после чего добавляются три пустых строки.
- Конструктор промпта `build_prompt_content` подтягивает статические текстовые блоки из файлов `spec/prompting/prompt_goal.md` и `spec/prompting/prompt_answering.md`, что упрощает редактирование правил без изменений кода.
- Имя бота для истории берётся через `get_me()` и кэшируется; ответы в history записываются в формате `<Имя бота>: <ответ>`, чтобы модель видела собственные реплики.
