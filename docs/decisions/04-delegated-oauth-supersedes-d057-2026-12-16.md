# 0004: Delegated OAuth with an Admin approval gate supersedes the D-057 application-permission design

- Date: 2026-12-16
- Status: **Proposed.** `docs/requirements/Q-A.md` still lists D-057 (application permissions) as the current Microsoft 365 decision and records no superseding decision. The Q-A owner has not recorded one. This note describes what M7 built and why; it does not change `Q-A.md`, which wins on conflict (M7-D5, `milestone/M7.md`).
- Source: task M7-B8. Related: D-055 (per-rep sign-in, superseded by D-057 in 2026-10), D-057, D-058 (sending behind one interface, mock sender), D-059 (secrets only in the environment), D-081 (real-sending gate), D-097 (retries); `docs/plan.md` section 5.2 and U16 (T-470); `milestone/M7.md` decisions M7-D2, M7-D5, M7-D7.

## Context
D-057 chose Microsoft Graph **application permissions** (`Mail.Send`, `Mail.ReadWrite`) with admin consent, restricted to a mail-enabled security group of BD mailboxes through Exchange Online RBAC for Applications, sending from each rep's own mailbox. At M7 planning (T-470, 2026-12) the plan changed to **delegated OAuth**: each rep signs in once and the app acts only as that person, and an Admin must approve each connected mailbox before it can send. `docs/plan.md` U16 records: "Changed T-470: delegated OAuth with an Admin approval gate replaces the app permissions and the security group of D-057, so no group is needed."

## What M7 built instead (verified in the code, 2026-12-16)
- **Delegated access, four scopes only:** `Mail.Send`, `Mail.ReadWrite`, `offline_access`, `User.Read`. The app can use only the mailbox of the person who signed in.
- **Confidential web client with PKCE** (M7-D2): the client secret stays in the environment (D-059). The redirect URI is the backend route `GET /api/mail/oauth/callback`.
- **Encrypted refresh tokens** (`mailbox_tokens`), key from the environment, versioned so it can be rotated without reconnecting users (M7-D7): see `docs/ops/token-key-rotation.md`.
- **Mailbox Approval Gate:** a connected mailbox starts `pending_approval`; only `approved` sends. An admin approves, rejects or revokes (`MANAGE_MAILBOXES`). The gate applies only with `MAIL_PROVIDER=graph`; the default `mock` mode and the D-058 mock sender are unchanged.
- **Real sending stays blocked** by the test-recipient list until the M8 compliance gate (D-081).

## Consequences
- No Exchange Online security group or RBAC-for-Applications setup is needed (the D-057 restriction method). The limit on which mailboxes the app can touch is now "only those whose owner signed in, and an admin approved".
- Each mailbox owner must consent once (or a tenant admin grants consent in advance) and reconnect if Microsoft revokes their token (password change, revoked consent). `docs/ops/microsoft-365-setup.md` covers both paths.
- A stolen database would expose refresh tokens only in encrypted form; the encryption key is a secret with its own rotation procedure.
- Operators have two secrets to look after: the Azure client secret (expires, at most 24 months) and the token encryption key.
- The plan's preference for a certificate over a client secret is not met (the app sends a client secret); a certificate would be a separate task.

## Not decided here
- Whether, and under which number, `Q-A.md` records this change. `Q-A.md` is edited only by its owner.
- Whether D-055 and D-057's supersession notes in `Q-A.md` should be updated to point here.
- Whether the Azure steps in the runbook hold in the real tenant: no tenant exists yet (U16, G5). They are marked unverified until the M7-A9 smoke test.
