# L1 Trace

L0 goal: Keep current Telegram group assistant behaviour explicitly specified and traceable.
-> L1 schema: `spec/schemas/conversation-session-core.json`
-> Why critical: Conversation assistant is the current product core and must stay stable while future safety slices are added.

L0 goal: Prepare the specification model for admin configuration and observability.
-> L1 schema: `spec/schemas/group-control-profile-core.json`
-> Why critical: Admin control is the operator-facing authority boundary for current and future group behaviour.

L0 goal: Prepare the specification model for AI anti-spam.
-> L1 schema: `spec/schemas/spam-assessment-core.json`
-> Why critical: Anti-spam needs an explicit observable decision object before implementation, moderation, or game effects can safely depend on it.

