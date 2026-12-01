# L1 Trace

L0 goal: Keep current Telegram group assistant behaviour explicitly specified and traceable.
-> L1 schema: `spec/schemas/conversation-session-core.json`
-> L1 policy: `spec/policies/conversation-assistant-policy.md`
-> Why critical: Conversation assistant is the current product core and must stay stable while future safety slices are added.

L0 goal: Prepare the specification model for admin configuration and observability.
-> L1 schema: `spec/schemas/group-control-profile-core.json`
-> L1 policy: `spec/policies/client-access-policy.md`
-> Why critical: Admin control is the operator-facing authority boundary for current and future group behaviour.

L0 goal: Prepare the specification model for AI anti-spam.
-> L1 schema: `spec/schemas/spam-assessment-core.json`
-> Why critical: Anti-spam needs an explicit observable decision object before implementation, moderation, or game effects can safely depend on it.

L0 goal: Reward useful participants through group-local karma signals based on reply thank-you messages, supported Telegram reactions, explicit admin adjustments, quiz awards, and moderation penalties.
-> L1 schema: `spec/schemas/group-member-state-core.json`
-> L1 legacy schema: `spec/schemas/participant-reputation-core.json`
-> L1 policy: `spec/policies/reputation-policy.md`, `spec/policies/reputation-normalization-policy.md`
-> L1 event: `spec/events/reputation-event.json`
-> Why critical: Reputation is now a product rule that affects anti-spam eligibility and must be traceable by Telegram group and user id. ParticipantReputation remains deprecated legacy state only.

L0 goal: Use cheaper LLM classification for anti-spam decisions without forcing the conversation assistant onto the same model.
-> L1 schema: `spec/schemas/spam-review-core.json`
-> L1 schema: `spec/schemas/group-member-state-core.json`
-> L1 policy: `spec/policies/model-output-policy.md`
-> L1 event: `spec/events/spam-review-event.json`
-> Why critical: Spam review must capture model name, probability, audit text, group-local gating reason including trusted member skip, and action outcome before runtime code can safely delete messages or ban users.

L0 goal: Let the community resolve uncertain spam decisions through inline voting before severe actions are applied.
-> L1 schema: `spec/schemas/spam-vote-session-core.json`
-> L1 event: `spec/events/spam-vote-event.json`, `spec/events/spam-action-event.json`
-> Why critical: Voting has durable thresholds, eligibility rules, timeout, and Telegram-visible outcomes that need a stable contract.

L0 goal: Let participants manually report a replied-to message as suspected spam and start the same community voting workflow without counting the report as a vote.
-> L1 schema: `spec/schemas/spam-vote-session-core.json`
-> L1 API: `spec/api/telegram-interface.yaml`
-> L1 policy: `spec/policies/anti-spam-policy.md`
-> Why critical: Manual reports reuse the severe spam-vote workflow and therefore need explicit initiator, message, and public-copy rules before runtime code can delete messages or ban users.

L0 goal: Limit repeated participant-to-assistant calls in group chats so one participant cannot turn the group assistant into a long one-on-one dialogue.
-> L1 schema: `spec/schemas/conversation-session-core.json`
-> L1 schema: `spec/schemas/group-control-profile-core.json`
-> L1 policy: `spec/policies/conversation-rate-limit-policy.md`
-> Why critical: The cap affects observable assistant responses, admin configuration, persistence, and user-facing fallback copy.

L0 goal: Detect direct and obfuscated profanity deterministically and, when group censure is enabled, respond with a 24-hour mute, `-1` group-local karma, and a polite rules reminder without deleting the original message.
-> L1 schema: `spec/schemas/spam-review-core.json`
-> L1 schema: `spec/schemas/group-control-profile-core.json`
-> L1 schema: `spec/schemas/group-member-state-core.json`
-> L1 policy: `spec/policies/moderation-policy.md`
-> L1 event: `spec/events/moderation-action-event.json`, `spec/events/reputation-event.json`
-> Why critical: Profanity moderation changes Telegram permissions, visible warnings, karma, and audit records, so it must be explicit before runtime code applies mutes or penalties.

## Discussion review

L0 goal: Evaluate substantive group contributions and let participants claim shared knowledge crumbs.

- Policy: `spec/policies/debate-summary-policy.md`
- API: `spec/api/telegram-interface.yaml`
- Member balance: `spec/schemas/group-member-state-core.json`

## Two-answer conversation mode

L0 goal: Compare independent OpenAI/DeepSeek answers without bypassing group
controls or assistant-call caps.

- GroupControlProfile.multi_agent_enabled: persisted admin-controlled mode.
- Telegram interface: /multiagent and multi-agent-vote callback.
- Multi-agent policy: provider separation, output, failures and bounded votes.
