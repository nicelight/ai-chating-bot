# Behaviour Regression Matrix

Every listed behaviour must be preserved unless a dedicated behaviour-change task updates specs and tests first.

| Behaviour | Current expectation | Required before refactor |
| --- | --- | --- |
| `/help` | Public command, may reply outside group gate. | Snapshot or handler test. |
| `/statusconv` | Public in group/supergroup. | Handler test for non-admin user. |
| Mutating admin commands | Non-admin users receive admin-only response. | Handler tests for representative command. |
| `/periodmsg` | Accepts integer `1..500`, resets counter. | Command test. |
| `/stillsec` | Accepts integer `5..86400`. | Command test. |
| `/repliescap` | Accepts integer `2..20`. | Command test and DTO mapper test. |
| `/redirgroup` | Accepts `@groupname`, `https://t.me/groupname`, `https://web.telegram.org/k/#@groupname`; canonicalizes lowercase. | Existing helper tests plus command adapter test. |
| Inactive group message | Ignored. | Handler-flow test. |
| Direct reply to bot | Immediate LLM response, reply thread preserved. | Handler-flow test with fake LLM and fake bot. |
| Direct reply over cap | Redirects and does not call LLM. | Handler-flow test. |
| `бригадир` trigger | Word trigger, not substring inside another word. | Existing helper test plus handler-flow test. |
| Inactivity trigger | Waits timeout, re-checks last message time, then may call LLM. | Handler-flow test with patched sleep/time. |
| `__NO_REPLY__` | Suppresses output only for inactivity mode and clears processed pending history. | Unit and handler-flow tests. |
| Pending history cleanup | Removes only entries covered by processed snapshot. | Existing helper tests plus flow test. |
| Chunked send | 4000 chars per chunk, delay before each send, reply id only first chunk. | Existing message sender tests. |
| History snapshot | Saves/restores `role` and `content`, drops extra metadata on restore. | Service tests before moving snapshot code. |

