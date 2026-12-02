# 0003: Graph crash-window spike (written note for M7, no code)

- Date: 2026-12-02
- Status: Proposed (a written spike from task M5-A11; nothing here is built and no decision is made for M7)
- Source: `docs/plan.md` section 11.3 ("Crash window", marked `[SUGGESTION]`, needs a spike) and the roadmap adjustment that asks for this spike during M5. Related: D-057 (Graph application permissions), D-058 (sending sits behind one interface), D-097 (retries), D-081 (real-sending gate).

## The problem
A worker may die **after Microsoft accepts a message but before our database commit**. On restart `recover_stuck` sees a row still `sending`, cannot tell whether the email left, and either re-sends (a duplicate email to a prospect) or drops it (a lost email). With the mock sender this window is closed: `deliver_message` writes the stored Outbox copy in the same transaction as the queue row, so `stored_send_result` can always answer "was it handed over?". With Graph the copy lives in Microsoft's systems, so our database cannot answer that question by itself.

## What exists today (verified in the M5 code, 2026-12-02)
- `outreach/sending.py`: `claim_message` commits the claim (`sending`, `claimed_by`, `claimed_at`) first; `_process_claimed` rechecks eligibility and limits; `_deliver` calls `mail.senders.deliver_message` inside a savepoint; `finalize_sent` writes `sent`, `sent_at`, the touch and `last_contacted_at`. Unique `idempotency_key` per queue row.
- `outreach/recovery.py`: `recover_stuck` (periodic, every 5 minutes) takes rows claimed more than `STUCK_TIMEOUT` (15 minutes) ago. If `mail.senders.stored_send_result` finds a copy, it finishes the row as `sent`; otherwise it puts the row back to `scheduled` without counting an attempt.
- `mail/contracts.py`: the `Sender` Protocol (`send`, `reply_in_thread`), `RenderedEmail`, `SendResult`. The Message-ID is repeatable: `<uuid5(queue row id)@mailbox domain>`.
- The hook for Graph is `stored_send_result(db, message)`: for Graph it must be able to ask Microsoft, not only our tables.

## Proposed flow for M7 (draft first, then send, then verify before any retry)
1. **Create a draft** in the sending mailbox (create message; for a follow-up, create a reply draft so Graph builds the thread headers). Ask for immutable ids on every call.
2. **Store the draft's immutable id, and the Message-ID we set, on our side and commit** (a short transaction of its own) *before* sending. This is the missing piece: after a crash we know which Graph object to look for.
3. **Send the draft.** The answer is "accepted", not "delivered".
4. **Finish the row** with `finalize_sent` as today.
5. **Recovery** (`recover_stuck`, Graph variant): for a stuck row that has a stored draft id, look the message up by that id (and the Message-ID in Sent Items). Found as sent: finish the row as `sent` with Graph's sent time. Still a draft: send it now (safe, it is the same draft). Not found at all: re-create it, which is safe because nothing was ever sent. A row with **no** stored draft id never reached step 2, so it is safe to reset to `scheduled`, as today.
6. Because both outcomes are idempotent, two workers or two recovery runs cannot produce two emails: the draft id is the single object that can be sent once.

## What Microsoft's documentation says (checked 2026-12-02; verify again in M7)
- A **draft can be created and then sent**; the sent message is saved in Sent Items. ([message resource type](https://learn.microsoft.com/en-us/graph/api/resources/message?view=graph-rest-1.0), [Create message](https://learn.microsoft.com/en-us/graph/api/user-post-messages?view=graph-rest-1.0))
- By default a message's **id changes when the item moves to another folder** (draft to Sent Items). The `Prefer: IdType="ImmutableId"` header keeps it stable, and Microsoft's own guide describes exactly "create the draft with the header, save the id, send, then get the message by the first id". ([Immutable identifiers](https://learn.microsoft.com/en-us/graph/outlook-immutable-id), [create and send messages](https://learn.microsoft.com/en-us/graph/outlook-create-send-messages))
- `internetMessageId` is **updatable only while the message is a draft**, so we can set our repeatable Message-ID before sending. ([message resource type, beta](https://learn.microsoft.com/en-us/graph/api/resources/message?view=graph-rest-beta))
- **Custom headers** may be added only when the message is created, must start with `x-`, and cannot be changed after sending. This is where our match token goes; `In-Reply-To` and `References` come from a reply draft, and a forum answer advises not to overwrite them when editing it. ([message resource type](https://learn.microsoft.com/en-us/graph/api/resources/message?view=graph-rest-1.0), [createReply](https://learn.microsoft.com/en-us/graph/api/message-createreply?view=graph-rest-1.0))
- A **202 response means accepted, not delivered**; delivery is still subject to Exchange Online limits and throttling, and a bounce can arrive later. ([sendMail](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-1.0))

## Not confirmed, must be tested in M7 against a real test mailbox
- That the immutable id is stable across the send in this tenant (the documents describe the workflow, but a community report says the copy is not created until the send succeeds, which can take time).
- How long after "accepted" the Sent Items copy becomes visible, which sets `STUCK_TIMEOUT` and how often recovery may look.
- Whether the Message-ID we set on the draft is kept unchanged on the sent copy.
- Whether a reply draft keeps the thread when the original was sent through the same flow, including `conversationId`.
- Throttling and error codes (to map onto the D-097 retry classes) for create, send and lookup calls under the mailbox-group restriction (D-057).
- Whether a recovery lookup by Message-ID in Sent Items is cheap enough to run every 5 minutes per stuck row.

## Consequences for M7 (to be decided there, not now)
- **A place to keep the draft id.** `outreach_messages` has no column for it. Options: a nullable column (needs a migration, proposed first), a field on the `SendAttempt` row, or a row in `outbox_messages`. Not decided here.
- `GraphSender` and a Graph-aware `stored_send_result` implement the `Sender` contract unchanged; the contract tests written in M7 must also pass for the mock.
- The 15-minute `STUCK_TIMEOUT` may need to be longer for Graph because of the delay before a sent copy shows up.
- Real sending stays blocked until M8 (D-081); this flow is tested with test mailboxes only.

## Not part of this note
No Graph code, token handling, delta polling (M6/M7) or migration is written or proposed as approved.
