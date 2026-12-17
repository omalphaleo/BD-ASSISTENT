# Microsoft 365 setup runbook (M7)

Operator runbook for connecting Alphaleo BD to Microsoft 365: register the Azure app, configure the environment, connect and approve the first test mailbox, and rotate the app's client secret. It exists because these steps happen outside the code (milestone M7, task B8). The encryption-key procedure is in [token-key-rotation.md](token-key-rotation.md). Why delegated sign-in replaced application permissions is in [decision note 04](../decisions/04-delegated-oauth-supersedes-d057-2026-12-16.md).

**Rules for this file and for every value you handle:**
- Placeholders such as `<tenant-id>` and `<app-host>` are written in angle brackets. Never paste a real tenant id, client id, secret, key or mailbox address into this repository. Real values live only in the environment (`.env`, never committed) or your secret manager.
- Steps marked **[unverified]** need a real Azure tenant and have not been run yet (no tenant exists at the time of writing; tracked as U16 and gate G5 in `milestone/M7.md`). Confirm them at the M7-A9 smoke test, then remove the marker. Steps without the marker were checked against the code as built.
- Until the M8 compliance gate exists, the app sends only to addresses on the admin's test-recipient list, even for an approved mailbox (D-081). Connecting a mailbox does not make real prospect sending possible.

## 1. How the connection works (as built)

- Each rep (or admin) signs in once with their own Microsoft account on the **My mailboxes** page. The app then sends and reads mail as that person (delegated access). It cannot read any other mailbox in the tenant.
- The app asks for four delegated Microsoft Graph scopes only: `Mail.Send`, `Mail.ReadWrite`, `offline_access`, `User.Read`.
- The sign-in uses the authorization-code flow with PKCE. The app is a **confidential web client**: it also holds a client secret (M7-D2).
- Microsoft's refresh token is stored encrypted in `mailbox_tokens`. The key lives only in the environment (see [token-key-rotation.md](token-key-rotation.md)).
- A newly connected mailbox is `pending_approval`. It cannot send until an admin approves it (the Mailbox Approval Gate). The states are `not_connected`, `pending_approval`, `approved`, `rejected` and `revoked`; only `approved` can send.
- `MAIL_PROVIDER=mock` (the default) keeps everything offline. The gate and Microsoft calls apply only when `MAIL_PROVIDER=graph`.

## 2. Prerequisites

You need:
- An account that can register applications in the Microsoft Entra ID tenant (Application Developer, or Global Administrator).
- Someone who can grant admin consent, if your tenant blocks user consent (see 3.4).
- The public address of the backend, `<app-host>`, and of the frontend, `<frontend-host>`, for each environment.
- At least two test mailboxes in the tenant, one to act as a rep and one as an admin. Record their addresses in your own secret store, not here.

## 3. Register the app in Azure **[unverified]**

Azure's portal wording changes; the settings below are what matters.

1. In the Azure portal open **Microsoft Entra ID → App registrations → New registration**.
2. Name it for the environment, for example `Alphaleo BD (<environment>)`. Use one registration per environment so each has its own secret and redirect URI.
3. **Supported account types:** this organizational directory only (single tenant). The app builds its sign-in address from `MS_TENANT_ID`, so a single-tenant registration is what the code expects.
4. **Redirect URI:** platform **Web**, and the exact value from section 3.1.
5. Select **Register**. Copy the **Application (client) ID** and **Directory (tenant) ID** into your environment (section 4). Do not write them in this repository.

### 3.1 Redirect URIs

The redirect URI is the backend route `GET /api/mail/oauth/callback`. It must match `MS_REDIRECT_URI` character for character, or Microsoft refuses the sign-in.

| Environment | Value |
|---|---|
| Local development (Docker Compose) | `http://localhost:8000/api/mail/oauth/callback` (Microsoft allows plain http only for localhost) |
| Production | `https://<app-host>/api/mail/oauth/callback` (the app refuses to start with `MAIL_PROVIDER=graph` and `APP_ENV=production` unless this is https) |

After the sign-in the backend always sends the browser to `<FRONTEND_ORIGIN>/mailboxes` with `?connected=1` or `?error=<reason>` (M7-D11). Set `FRONTEND_ORIGIN` (default `http://localhost:3000`) to the real frontend address in every non-local environment.

### 3.2 API permissions

Under **API permissions → Add a permission → Microsoft Graph → Delegated permissions**, add exactly:

- `Mail.Send`
- `Mail.ReadWrite`
- `offline_access`
- `User.Read`

Add no application permissions. The app also checks, after each sign-in, that `Mail.Send`, `Mail.ReadWrite` and `User.Read` were granted and that a refresh token came back; otherwise it refuses with `scope_mismatch`.

### 3.3 Client secret

Under **Certificates & secrets → New client secret** create one secret and copy its **value** immediately (Azure shows it once). Put it in the environment as `MS_CLIENT_SECRET`.

- Record the **expiry date and the owner** in your team's calendar and secret store. Azure secrets last at most 24 months. When one expires every sign-in and every token refresh fails.
- Set a reminder at least 30 days before expiry (see 7).

> **Note (certificate):** `docs/plan.md` prefers a certificate over a client secret. The app does not support certificates today (it sends `client_secret`), so this runbook documents the secret. Certificate support would be a separate task.

### 3.4 Consent: user or admin

Each person who connects a mailbox consents to the four scopes on the Microsoft screen. Two modes exist; pick the one your tenant allows and record it in 8.

- **User consent (default for these scopes in many tenants).** Nothing more to do; each rep approves the screen themselves.
- **Admin consent.** If a rep sees "Need admin approval" (or the sign-in returns `consent_denied`), a tenant admin grants consent once: **API permissions → Grant admin consent for `<your tenant>`**. After that reps are not asked.

Admin consent in Azure is separate from the app's own Admin approval of a mailbox (section 6). Both are needed.

## 4. Configure the environment

Set these for **both** the API and the worker (Docker Compose already passes them to both services from the root `.env`). Compare with `.env.example`.

| Variable | Value |
|---|---|
| `MAIL_PROVIDER` | `graph` (default `mock`) |
| `MS_CLIENT_ID` | Application (client) ID from 3 |
| `MS_CLIENT_SECRET` | The secret value from 3.3 |
| `MS_TENANT_ID` | Directory (tenant) ID from 3 |
| `MS_REDIRECT_URI` | The exact URI from 3.1 |
| `MAIL_TOKEN_ENCRYPTION_KEY` | A Fernet key you generate (below) |
| `MAIL_TOKEN_ENCRYPTION_KEY_VERSION` | `1` for a first setup |
| `FRONTEND_ORIGIN` | The frontend address (needed outside local development) |

Generate the encryption key once per environment, store it in your secret manager, and never reuse it between environments:

```
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

With `MAIL_PROVIDER=graph` the app **refuses to start** unless `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_TENANT_ID`, `MS_REDIRECT_URI` and `MAIL_TOKEN_ENCRYPTION_KEY` are all set and valid. The error names the missing variable and never prints a value. If startup fails, read that message before anything else.

Restart the API and the worker after changing the environment: `docker compose up -d`.

## 5. Connect the first test mailbox

1. Sign in to the app as the first test user (rep or admin) and open **My mailboxes** from the user menu.
2. Choose **Connect**. The browser goes to Microsoft; sign in with the test mailbox and accept the permissions (3.4).
3. You return to **My mailboxes** with the mailbox shown as **pending approval**. Sending is still blocked.

If you return with `?error=<reason>`, the page shows a message. The reasons and the usual cause:

| Reason | Usual cause |
|---|---|
| `consent_denied` | The user declined, or the tenant requires admin consent (3.4) |
| `code_rejected` | The code was used twice or the client secret is wrong or expired |
| `scope_mismatch` | A required permission was not granted (3.2) |
| `no_mailbox` | The account has no Exchange Online mailbox |
| `microsoft_unavailable` | Microsoft could not be reached; retry |
| `state_invalid`, `state_reused`, `state_expired` | The sign-in took longer than 10 minutes, was opened twice, or belongs to another login session; start again |

## 6. Approve the mailbox

An admin approves the pending mailbox on the admin **Mailboxes** page (the approvals area, M7-B6; API: `/mailbox-approvals`). Reject it, or later revoke it, to stop sending; a mailbox that is not approved defers its queued emails (reason `mailbox_not_approved`, checked again after 15 minutes) instead of sending or cancelling them (M7-D8), so approving it again lets them go. A rep who disconnects an approved mailbox must be approved again after reconnecting.

To allow sending to your own test inboxes, add their addresses to the test-recipient list (admin **Dev testing** page; API: `/sending/test-recipients`). Until the M8 compliance gate exists, only those addresses can receive mail from a Graph mailbox (D-081).

Smoke check **[unverified]**: from the approved mailbox, run a one-email campaign to a test recipient; the email should appear in the mailbox's **Sent Items** and in the app's outbox.

## 7. Rotate the client secret (overlap method) **[unverified]**

Do this before expiry; users stay connected throughout, because refresh tokens are not tied to the secret's value.

1. In Azure, under **Certificates & secrets**, create a **second** secret. Do not delete the old one yet.
2. Put the new value in the environment as `MS_CLIENT_SECRET` and restart the API and the worker.
3. Check that a token refresh and a sign-in still work (connect a test mailbox or send the test email from 6).
4. Delete the old secret in Azure, and record the new expiry date and owner.

If step 3 fails, put the old value back and restart; nothing was lost because the old secret still exists.

Rotating the **token encryption key** is a different procedure: [token-key-rotation.md](token-key-rotation.md).

## 8. Record per environment

Fill this in your own secret store or ops notes, not in this repository.

| Item | Local | Staging | Production |
|---|---|---|---|
| Who registered the app | | | |
| Registration date | | | |
| Redirect URI | | | |
| Consent mode (user or admin) | | | |
| Client secret expiry and owner | | | |
| Encryption key version and where the key is stored | | | |
| Test mailboxes (rep, admin) | | | |

## 9. Troubleshooting

| Symptom | Check |
|---|---|
| App will not start with `MAIL_PROVIDER=graph` | The startup error lists the missing variable; `MS_REDIRECT_URI` must be https in production |
| Microsoft says the redirect URI does not match | `MS_REDIRECT_URI` and the Azure value differ (scheme, host, port, path or trailing slash) |
| Mailbox shows "Needs reconnect" | Microsoft refused the stored token (password change, revoked consent, expired secret). The user connects again |
| Connect works but nothing sends | The mailbox is not `approved`, or the recipient is not on the test-recipient list |
| Alerts about mailbox events | Sent through the notifications module; see `ARCHITECTURE.md` (Microsoft Graph section) |
