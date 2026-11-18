# Daily Quiz Policy

## Scope

The daily quiz is a lightweight community-learning feature for Telegram groups.
It asks one non-trivial question per active allowed group per day.

## Activation

The quiz runs only in groups that are allowed by the bot owner and have
conversation mode enabled through `/startconv`.

Scheduled jobs recheck group authorization, conversation activity, and the
scheduled-quiz setting before generation and again before publication. A
previously planned quiz must not bypass a later stop or authorization change.

Group admins may enable or disable the scheduled daily quiz with
`/victorina on|off`. `/victorina` without an argument toggles the current state.
Absence of the setting means scheduled quizzes are enabled.

Group admins may start one quiz immediately with `/ask`. Manual `/ask` starts a
quiz even when scheduled quizzes are disabled.

Group admins may set the voting window with `/victorinavotetime <minutes>`.
The value is stored per group and must be an integer from 1 to 300. If the
command has no argument, the bot replies with the current voting window.

Group admins may enable or disable pinning active quiz messages with
`/victorinapin on|off`. If the command has no argument, the bot replies with
the current pinning setting. Absence of the setting means active quiz messages
are pinned for backward compatibility.

Each eligible group gets at most one quiz per UTC calendar day. The bot plans
the send time when the daily background job first sees that day for the group.
The planned time is random within the remaining part of that day and is stored
so repeated job checks do not reschedule the quiz.

Planned quizzes from earlier UTC dates are skipped rather than sent after a
restart or reactivation. Only the current UTC day's schedule may be published;
missed quizzes are not made up.

## Question Generation

The quiz question is generated through the configured strong quiz model
(`QUIZ_MODEL`, defaulting to the main conversation model).

Group admins may set a thematic hint with `/victorinathematic <text>`. If the
command has no text, the bot replies with the current thematic hint. The hint is
stored per group and is included in scheduled and manual quiz generation. An
empty hint means the question may be about any subject.

The system prompt must only instruct the model to create one non-trivial
question that is hard to answer quickly through a search engine. The question
subject belongs to the user prompt/content, not to the system prompt.

The model must return one question, exactly 5 answer options, exactly one
correct answer index, and a short "knowledge crumb" explanation. If a thematic
hint is set, the question should follow that hint. If no hint is set, the
question may be about any subject. Questions should test understanding rather
than rare trivia and should not be easy to answer by searching the exact
wording.

If the provider fails or returns an invalid payload, that day's quiz may be
skipped for the group rather than publishing an unsafe or malformed question.

## Voting

The bot publishes the quiz as an inline-keyboard vote. Participants have the
configured group voting window to vote. A participant may select exactly one
answer while the quiz is active; changing or replacing the stored answer is not
allowed.

When quiz pinning is enabled and the bot has permission to pin messages in the
group, it pins the active quiz message after publishing it. When quiz pinning
is disabled, publishing the quiz must not attempt to pin the message. Missing
pin permissions or Telegram pin failures must not prevent the quiz from
running.

After the configured voting window, the bot closes the quiz, removes the active
voting keyboard, publishes the correct answer, the knowledge crumb text, and
the usernames or display names of participants who selected the correct option.
Those participants receive the award.

When the quiz closes, the bot attempts to unpin that quiz message. Unpin
failures must not prevent the result message or awards.

## Knowledge Crumbs And Rating

Each correct voter receives 1 group-local knowledge crumb keyed by
`(telegram_chat_id, telegram_user_id)` in the group where the quiz runs.

Knowledge crumbs are group-local. They are retained as a total counter on
`GroupMemberState` and are displayed next to group-local karma in `/raiting`.

Every 10th knowledge crumb grants `+1` group-local karma in the group where the
quiz runs. The crumb total is not consumed when karma is granted.

Quiz awards are idempotent per quiz session: closing the same session more than
once must not award extra crumbs or karma.

## Background Database Failures

If a background iteration encounters a transient SQLite busy/locked error, it
logs the failure, waits the existing check interval, and continues with the next
iteration. Permanent database errors and programming errors must not be hidden
by this recovery. Task cancellation continues to stop the job immediately.
