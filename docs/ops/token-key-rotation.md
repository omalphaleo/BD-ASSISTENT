# Token encryption key rotation runbook (M7)

How to replace `MAIL_TOKEN_ENCRYPTION_KEY`, the key that encrypts stored Microsoft refresh tokens, without making anyone reconnect their mailbox and without downtime. It exists because plan section 5.2 requires a written rotation procedure (milestone M7, task B8; decision M7-D7: key versions with re-encrypt on demand). Setup of the Microsoft app itself is in [microsoft-365-setup.md](microsoft-365-setup.md).

Never write a real key into this repository, a ticket or a chat. Keys live only in the environment or your secret manager.

## 1. How the key works (as built)

- The key is a **Fernet** key (32 url-safe base64 bytes). Each stored token (`mailbox_tokens.key_version`) records which version of the key wrote it.
- `MAIL_TOKEN_ENCRYPTION_KEY_VERSION` is the version of the **current** key (starts at `1`). New values are always written with the current key.
- `MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS` is the one older key still accepted for reading. It is always version **minus 1**, so version `2` reads version `1`, version `3` reads version `2`, and so on. Only one previous key is supported.
- The app refuses to start (with `MAIL_PROVIDER=graph`) if `..._PREVIOUS` is set while `..._VERSION` is `1`, or if a key is not a valid Fernet key.
- A token still on an older version is readable while `..._PREVIOUS` is set. `token_store.reencrypt_all` rewrites every such token under the current key. After that, `..._PREVIOUS` can be removed.
- The short-lived sign-in values (`oauth_states`, valid 10 minutes) are encrypted with the key version written inside them, so they follow the same rule.

## 2. When to rotate

- On a schedule your team sets (for example once a year).
- At once if the key may have been exposed (see 6).
- When a person who could read the secret store leaves.

Rotation does **not** change anything in Azure and does not affect the client secret (that is section 7 of the setup runbook).

## 3. Before you start

- Do it in a quiet period; the procedure needs two restarts of the API and the worker.
- Make sure the running containers use an image built from current code (`docker compose up -d --build`); the re-encrypt step in 4.4 lives in `app/mail/token_store.py`.
- Note the current `MAIL_TOKEN_ENCRYPTION_KEY` and `MAIL_TOKEN_ENCRYPTION_KEY_VERSION`. In the steps below, `N` is the current version.
- Take a database backup if your environment normally does.

## 4. Procedure

**4.1 Generate the new key** and store it in your secret manager as the next version:

```
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**4.2 Change the environment** for **both** the API and the worker (same values in both):

| Variable | New value |
|---|---|
| `MAIL_TOKEN_ENCRYPTION_KEY` | the new key from 4.1 |
| `MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS` | the old key (the value `MAIL_TOKEN_ENCRYPTION_KEY` had) |
| `MAIL_TOKEN_ENCRYPTION_KEY_VERSION` | `N + 1` |

**4.3 Restart** the API and the worker: `docker compose up -d`. Existing tokens stay readable (read with the previous key); new connections use the new key. Check that a mailbox still sends, or that **My mailboxes** loads without "Needs reconnect".

**4.4 Re-encrypt the stored tokens.** There is no button or command for this yet (a command-line tool is a possible later task); run this one-off script inside the API container. It rewrites every token that is not on the current version and prints how many it changed:

```
docker compose exec -T api python - <<'PY'
import app.models  # noqa: F401  (loads every table so the foreign keys resolve)
from sqlalchemy.orm import Session

from app.db import get_engine
from app.mail.token_store import reencrypt_all

with Session(get_engine()) as session:
    rewritten = reencrypt_all(session)
    session.commit()  # without this the rewrite is silently rolled back
    print(f"re-encrypted {rewritten} token(s)")
PY
```

Read the result:
- `re-encrypted K token(s)`: K matches the number of connected mailboxes on the old version. Run it a second time; it must print `re-encrypted 0 token(s)`.
- A line in the API log `token re-encrypt skipped: mailbox_id=<id> cannot be decrypted`: that token was damaged or written with an unknown key. It was skipped and the rest were done. That mailbox owner has to reconnect (their mailbox shows "Needs reconnect" once Microsoft or the app cannot use the token).

**4.5 Retire the old key.** Only after 4.4 printed `0` on the second run: remove `MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS` from the environment of both services (keep `..._VERSION` at `N + 1`) and restart them. Then destroy the old key in your secret manager, or keep it offline for the period your policy requires.

**4.6 Verify.** A mailbox that was connected before the rotation still sends or shows as connected. `select key_version, count(*) from mailbox_tokens group by 1` shows every row on `N + 1`.

## 5. If something goes wrong

| Symptom | Cause and fix |
|---|---|
| App will not start after 4.2: "`MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS` requires `MAIL_TOKEN_ENCRYPTION_KEY_VERSION` >= 2" | `..._VERSION` was not raised. Set it to `N + 1` |
| Tokens unreadable ("no encryption key is configured for key version N") | `..._PREVIOUS` was removed or not set before 4.4 finished. Put the old key back as `..._PREVIOUS` (with `..._VERSION` still `N + 1`), restart, and run 4.4 again. Nothing was lost; this is safe to repeat |
| 4.4 printed `0` on the first run | Either no mailbox is connected yet, or the environment you ran it in is still on the old version. Check `..._VERSION` inside the container (`docker compose exec api printenv MAIL_TOKEN_ENCRYPTION_KEY_VERSION`) |
| Rows still on the old version after 4.4 | The rows were skipped as undecryptable (see the log lines). Those mailboxes must reconnect |
| `NoReferencedTableError` from the script | The `import app.models` line was left out |
| A sign-in fails with `state_invalid` around 4.5 | A Connect that started under the old key and finished after `..._PREVIOUS` was removed cannot be read (its sign-in value lives only 10 minutes). The user starts Connect again. Between 4.3 and 4.5 this does not happen, because the old key is still readable |

**Rolling back before 4.5:** set `MAIL_TOKEN_ENCRYPTION_KEY` back to the old key, set `..._VERSION` back to `N`, remove `..._PREVIOUS`, and restart. Tokens already rewritten under `N + 1` would then be unreadable, so do this only if 4.4 has not run. After 4.4 has run, go forward (restore `..._PREVIOUS`) instead.

## 6. If the key was exposed

Rotation alone does not protect refresh tokens that an attacker already copied (database plus the exposed key). Rotate as above, then treat every connected mailbox as compromised: have an admin **revoke** the mailboxes (revoking deletes their stored tokens) and ask the owners to reconnect. Rotating the Microsoft client secret (setup runbook section 7) is also advisable if it was stored next to the key. Whether that is enough to cancel tokens Microsoft already issued is a tenant question for your Microsoft 365 admin **[unverified]**.

## 7. If the key is lost

There is no recovery: the stored tokens cannot be decrypted. Set a new key and version, restart, and every user reconnects their mailbox (an admin approves each again). Back up keys in your secret manager.

## 8. Dry-run record

The procedure in 4.1 to 4.5 was dry-run on 2026-12-16 against the code as built (M7-A1) on a throwaway PostgreSQL database that was dropped afterwards, with synthetic data and keys generated for the run:

| Step | Observed |
|---|---|
| Token stored under version 1 | key version 1 |
| Version 2 key with the old key as PREVIOUS, before re-encrypt | token readable |
| PREVIOUS removed too early (before re-encrypt) | token unreadable: "no encryption key is configured for key version 1" |
| Script in 4.4 | `re-encrypted 1 token(s)` |
| Script run a second time | `re-encrypted 0 token(s)` |
| PREVIOUS removed after re-encrypt | key version 2, token readable |
| `..._PREVIOUS` set with `..._VERSION=1` in graph mode | startup refused |

Not exercised in the dry-run: an undecryptable row and a rotation while a Connect is in flight (the first is covered by `tests/test_mail_token_store.py`).
