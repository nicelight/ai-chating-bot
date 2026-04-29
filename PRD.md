# Product Requirements Document (PRD): AI Chat Assistant

| Attribute | Details |
| :--- | :--- |
| **Project Name** | AI Chat Assistant (Telegram) |
| **Version** | 1.0 |
| **Status** | Active / In Development |
| **Last Updated** | 2026-02-12 |

---

## 1. Introduction
### 1.1 Purpose
The AI Chat Assistant is designed to autonomously maintain engagement in Telegram group chats. It acts as a "Brigadier" — a helpful, slightly authoritative but kind assistant that answers technical questions, fills silence during inactivity, and relieves administrators of routine user support.

### 1.2 Scope
*   **In Scope**: Group chat integration, text-based responses, configurable personality (Role/Goal), inactivity monitoring, duplicate message prevention (via pauses), and admin-only management.
*   **Out of Scope**: Direct messages (DM), voice/image processing, user banning/moderation, payment processing.

---

## 2. Product Vision & Success Metrics
### 2.1 Vision
To create an "alive" chat participant that feels like a helpful senior member of the community rather than a robotic tool, fostering a healthy and active discussion environment.

### 2.2 Success Metrics
1.  **Audience Value**: Users receive accurate technical answers without waiting for a human admin.
2.  **Admin Relief**: Admins spend less time repeatedly answering FAQs or reviving dead threads.
3.  **Engagement**: The bot successfully re-initiates conversation after silence without causing annoyance (measured by lack of `/stopconv` commands).

---

## 3. User Personas
### 3.1 The Administrator
*   **Goal**: Keep the chat alive and sane. Wants to configure the bot once and forget about it.
*   **Pain Points**: "Chat is dead at night", "Newcomers ask the same questions".
*   **Requirements**: Simple commands to control behavior (`/startconv`, `/stopconv`), granular control over frequency (`/periodmsg`).

### 3.2 The Participant
*   **Goal**: Get help or have a conversation.
*   **Pain Points**: "No one is answering my question."
*   **Requirements**: Quick answers, relevant context, "human-like" interaction.

---

## 4. Functional Requirements

### 4.1 Conversation Management
| ID | Feature | Description | Priority |
| :--- | :--- | :--- | :--- |
| **FR-01** | Activation | Admin can enable/disable the bot per group via `/startconv` and `/stopconv`. | P0 |
| **FR-02** | Context History | Bot must remember the last ~100 messages to understand context and replies. | P0 |
| **FR-03** | Persistence | Chat history and settings must survive bot restarts (SQLite + JSON dumps). | P1 |

### 4.2 Proactive Engagement (The "Brigadier")
| ID | Feature | Description | Priority |
| :--- | :--- | :--- | :--- |
| **FR-04** | Inactivity Trigger | If no messages appear for `INACTIVE_TIME_SEC` (default 30s), bot initiates a message. | P1 |
| **FR-05** | Message Pacing | After speaking, bot pauses for `COUNT_NEW_MSG` (default 5) user messages before speaking proactively again. | P1 |
| **FR-06** | Goal-Oriented | Bot constructs prompts based on a specific "Goal" (e.g., "Answer questions") set via `/goal`. | P1 |

### 4.3 Reactive Engagement
| ID | Feature | Description | Priority |
| :--- | :--- | :--- | :--- |
| **FR-07** | Direct Reply | Bot must always answer if a user explicitly replies to its message, ignoring pacing limits. | P0 |
| **FR-08** | Name Trigger | Bot acts if addressed by its name ("Бригадир" or explicitly mentioned). | P2 |

### 4.4 Configuration
| ID | Feature | Description | Priority |
| :--- | :--- | :--- | :--- |
| **FR-09** | Role Customization | Admin can change system prompt/persona via `/role`. | P2 |
| **FR-10** | Timeout Config | Admin can adjust inactivity timer via `/stillsec`. | P2 |
| **FR-11** | Status View | Admin can view current settings via `/statusconv`. | P3 |
| **FR-12** | Direct Reply Cap | Admin can limit per-user direct reply spam via `/repliescap`; overflow replies are redirected instead of sent to the LLM. | P2 |
| **FR-13** | Redirection Group | Admin can configure a public redirection group via `/redirgroup` used by the direct-reply cap mechanism. | P2 |

---

## 5. Non-Functional Requirements (NFR)
### 5.1 Performance
*   **Latency**: Response generation should ideally take < 5 seconds (dependent on LLM API).
*   **Concurrency**: Must handle multiple groups simultaneously (AsyncIO).

### 5.2 Reliability
*   **Error Handling**: API failures (VoidAI) must typically result in strict logging, not crashing.
*   **Data Integrity**: Context must be saved to disk periodically to prevent data loss on crash.

### 5.3 Security
*   **Access Control**: Only Telegram Admins can execute configuration commands.
*   **Data Privacy**: Bot should only process messages in groups where it is added; logs should be handled with care (though standard logging is active).

---

## 6. Technical Constraints
*   **Language**: Python 3.10+
*   **Framework**: Aiogram 3.x
*   **Database**: SQLite (via `aiosqlite`)
*   **LLM API**: VoidAI (OpenAI-compatible schema)

---

## 7. Future Roadmap (Potential)
*   User-specific memory (remembering specific users across sessions).
*   Moderation features (detecting toxicity).
*   Integration with external knowledge bases (RAG) for better technical answers.
