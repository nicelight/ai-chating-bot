# Спецификация логики работы Telegram-бота

## 1. Диаграмма состояний (Mermaid)

```mermaid
stateDiagram-v2
    [*] --> Inactive: Bot starts or /stopconv

    Inactive --> Active_Listening: /startconv
    
    state Active_Listening {
        [*] --> Listening
        Listening --> Processing: Inactivity timer expires
        Processing --> Listening: Send response, reset counter
    }

    Active_Listening --> Paused: Bot sends a message
    Paused --> Active_Listening: COUNT_NEW_MSG reached

    Active_Listening --> Inactive: /stopconv
    Paused --> Inactive: /stopconv

    state "Reply Handling" as Reply {
        note right of Reply
            This is a transient state.
            It can be triggered from
            Active_Listening or Paused
            and returns to the previous state.
        end note
    }

    Active_Listening --> Reply: User replies to bot
    Reply --> Active_Listening

    Paused --> Reply: User replies to bot
    Reply --> Paused

```

## 2. Диаграмма последовательности: Генерация ответа по неактивности (Mermaid)

```mermaid
sequenceDiagram
    participant User
    participant Bot
    participant FSM_Storage as "FSM (Memory)"
    participant Database
    participant LLM_API as "VoidAI API"

    User->>Bot: Sends message
    Bot->>Database: Get settings (is_active, msg_count)
    Database-->>Bot: is_active=true, msg_count>=limit
    Bot->>FSM_Storage: Add message to history
    Bot->>Database: Update last_message_time
    Bot->>Bot: Start/reset inactivity timer (async task)

    Note over Bot: User sends more messages...
    User->>Bot: Sends another message
    Bot->>FSM_Storage: Add message to history
    Bot->>Database: Update last_message_time
    Bot->>Bot: Reset inactivity timer

    Note over Bot: INACTIVE_TIME_SEC passes without new messages
    Bot->>Database: Get last_message_time
    Database-->>Bot: Timestamp
    Note over Bot: Confirm inactivity (now - timestamp >= INACTIVE_TIME_SEC)
    
    Bot->>FSM_Storage: Get message history
    FSM_Storage-->>Bot: History array
    Bot->>Database: Get role
    Database-->>Bot: Role string
    
    Bot->>LLM_API: Send request (history + role)
    LLM_API-->>Bot: LLM Response
    
    Bot->>User: Send message to chat
    Bot->>FSM_Storage: Clear history
    Bot->>Database: Reset message_count to 0 (enter pause)

```

## 3. Общий принцип работы

Бот функционирует как конечный автомат (FSM), состояние которого определяется настройками в базе данных для каждого конкретного чата. Основные состояния: "неактивен", "активен (анализ)" и "активен (пауза)".

## 4. Конфигурация

Все ключевые параметры работы бота настраиваются через переменные окружения в `.env` файле.

*   `BOT_TOKEN`: Токен Telegram-бота.
*   `VOIDAI_API_KEY`: Ключ доступа к LLM API.
*   `DATABASE_PATH`: Путь к файлу базы данных SQLite.
*   `INACTIVE_TIME_SEC`: Время в секундах, которое бот ждет в неактивном чате перед генерацией ответа.
*   `COUNT_NEW_MSG`: Количество сообщений, которые должны написать пользователи, чтобы вывести бота из режима "паузы" после его ответа.

## 5. Команды управления

### `/start`
*   **Описание:** Стандартная команда приветствия.
*   **Логика:** Бот отправляет приветственное сообщение. Не влияет на его работу в группах.

### `/startconv`
*   **Ограничение:** Только для групп и супергрупп.
*   **Логика:**
    1.  Находит или создает запись о группе в таблице `Groups`.
    2.  В таблице `AiConversationSettings` для данной группы устанавливает флаг `is_active = TRUE`.
    3.  Устанавливает `message_count = COUNT_NEW_MSG`, чтобы анализ сообщений начался немедленно.
    4.  Отправляет в чат подтверждающее сообщение.

### `/stopconv`
*   **Ограничение:** Только для групп и супергрупп.
*   **Логика:**
    1.  В таблице `AiConversationSettings` для данной группы устанавливает флаг `is_active = FALSE`.
    2.  Отправляет в чат подтверждающее сообщение.

### `/role <текст роли>`
*   **Ограничение:** Только для групп и супергрупп.
*   **Логика:**
    1.  Извлекает текст, идущий после команды.
    2.  Если текст отсутствует, отправляет сообщение с инструкцией.
    3.  Сохраняет извлеченный текст в поле `role` таблицы `AiConversationSettings` для данной группы.
    4.  Отправляет в чат подтверждение с новой ролью.

## 6. Алгоритм обработки сообщений

Этот алгоритм запускается на каждое текстовое сообщение в группе.

1.  **Проверка активности:** Бот получает `is_active` и `message_count` из БД для текущей группы. Если `is_active = FALSE`, обработка прекращается.
2.  **Проверка "паузы":**
    *   Если `message_count < COUNT_NEW_MSG`, бот инкрементирует `message_count` в БД и прекращает обработку. Сообщения в этот период не накапливаются.
    *   Если `message_count >= COUNT_NEW_MSG`, бот переходит к следующему шагу.
3.  **Накопление истории:**
    *   Сообщение добавляется во временное хранилище (FSM `MemoryStorage`) в формате `{"role": "user", "content": "ИмяПользователя: Текст"}`.
    *   В БД обновляется поле `last_message_time` на текущее время.
4.  **Запуск таймера:**
    *   Запускается асинхронная фоновая задача (таймер) на `INACTIVE_TIME_SEC`.
    *   Чтобы избежать дублирования, используется `asyncio.Lock` для каждого чата.

## 7. Алгоритм фоновой задачи (таймера)

1.  **Ожидание:** Задача "спит" `INACTIVE_TIME_SEC`.
2.  **Финальная проверка:** После пробуждения задача снова запрашивает `last_message_time` из БД. Если с момента последнего сообщения прошло *меньше* `INACTIVE_TIME_SEC` (т.е. пока задача спала, пришло новое сообщение), задача завершается.
3.  **Генерация ответа:**
    *   Из FSM извлекается накопленная история сообщений.
    *   Из БД извлекается актуальная `role`.
    *   Данные отправляются в LLM API.
4.  **Отправка и сброс:**
    *   Полученный от LLM ответ отправляется в чат.
    *   История сообщений в FSM очищается.
    *   В БД для данной группы `message_count` сбрасывается в `0`, активируя режим "паузы".

## 8. Обработка прямого ответа (Reply)

Этот алгоритм имеет приоритет над основным.

1.  **Триггер:** Сообщение является ответом (`reply`) на сообщение, автором которого является сам бот.
2.  **Проверка активности:** Бот проверяет, что `is_active = TRUE` для данной группы.
3.  **Мгновенная генерация:**
    *   Бот извлекает всю текущую историю из FSM.
    *   Добавляет в историю текущее сообщение-ответ.
    *   Добавляет специальную системную инструкцию для LLM с просьбой ответить конкретному пользователю.
    *   Отправляет запрос в LLM API.
4.  **Отправка:** Полученный ответ отправляется в чат через метод `message.reply()`.
5.  **Состояние:** Этот процесс не влияет на `message_count` и не сбрасывает таймер неактивности.