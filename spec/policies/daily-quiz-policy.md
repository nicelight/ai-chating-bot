# Daily Quiz Policy

## Scope

The daily quiz is a lightweight community-learning feature for Telegram groups.
It asks one non-trivial electronics question per active allowed group per day.

## Activation

The quiz runs only in groups that are allowed by the bot owner and have
conversation mode enabled through `/startconv`.

Group admins may enable or disable the scheduled daily quiz with
`/victorina on|off`. `/victorina` without an argument toggles the current state.
Absence of the setting means scheduled quizzes are enabled.

Group admins may start one quiz immediately with `/ask`. Manual `/ask` starts a
quiz even when scheduled quizzes are disabled.

Each eligible group gets at most one quiz per UTC calendar day. The bot plans
the send time when the daily background job first sees that day for the group.
The planned time is random within the remaining part of that day and is stored
so repeated job checks do not reschedule the quiz.

## Question Generation

The quiz question is generated through the configured strong quiz model
(`QUIZ_MODEL`, defaulting to the main conversation model).

Group admins may set a thematic hint with `/victorinathematic <text>`. If the
command has no text, the bot replies with the current thematic hint. The hint is
stored per group and is included in scheduled and manual quiz generation. An
empty hint means the default electronics scope is used.

The model must return one electronics question, 2-4 answer options, exactly one
correct answer index, and a short "knowledge crumb" explanation. Questions
should test practical understanding rather than rare trivia and should not be
easy to answer by searching the exact wording.

If the provider fails or returns an invalid payload, that day's quiz may be
skipped for the group rather than publishing an unsafe or malformed question.

## Voting

The bot publishes the quiz as an inline-keyboard vote. Participants have 10
minutes to vote. A participant may update their answer while the quiz is active;
the last stored answer is used when the quiz closes.

After the 10-minute window, the bot closes the quiz, removes the active voting
keyboard, publishes the correct answer and the knowledge crumb text, and awards
participants who selected the correct option.

## Knowledge Crumbs And Rating

Each correct voter receives 1 global knowledge crumb keyed by
`telegram_user_id`.

Knowledge crumbs are global, not group-local. They are retained as a total
counter and are displayed next to karma in `/raiting`.

Every 10th knowledge crumb grants `+1` global karma. The crumb total is not
consumed when karma is granted.

Quiz awards are idempotent per quiz session: closing the same session more than
once must not award extra crumbs or karma.
