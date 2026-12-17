<!--
M7 prerequisite (A7): admin user management, invite email and forced first-login password reset.
Needed so Admins can create staff accounts from the app (instead of seeding) and every new user must replace the
emailed temporary password before using the system; this must exist before M7 (Microsoft Graph) starts.
Status: Step 1 (schema) built 2026-12-15 (T-454): migration 0039 adds the three users columns and the
system_emails table. Step 1b built (T-465): migration 0040 adds users.name. Final plan approved
2026-12-15 (T-465). Step 2 built (T-466): temp-password generator, login expiry rule, forced-reset
guard, POST /auth/change-password. Step 3 built (T-467): create-and-invite, resend-invite/reset,
name edit, user list with status and mailboxes, InviteSender (mock) with system_emails. The three
routes GET/POST /users and POST /users/{id}/resend-invite live in app/mail/user_invites_api.py
because core may not import mailboxes or email. Step 4 built (T-468): regenerated client, /change-password page and redirects, /users admin screen (frontend tests for the new screens are Step 5). Step 5 built (T-469): 23 frontend tests for the new screens and flows; quality gate green (ruff, pytest 3645 passed, openapi in sync, tsc, ESLint, Vitest 993 passed). Playwright e2e was not run or changed. All five A7 steps are built. Decision 1 (T-454): invite email goes through a new
InviteSender (mock now, Graph-backed in M7) that records to system_emails, not through the prospect
Sender/outbox_messages. Decision 2 (T-455): the stored mock invite redacts the temporary password
("temporary password hidden"); tests capture it in memory by calling the service directly.
Decision 3 (T-456): add a nullable `users.name` (new migration 0040, not built yet); the create form
requires it, existing users keep it empty, and the invite greeting falls back to the email address.
Decision 4 (T-457): no `users.mailbox_id`; `mailboxes.owner_id` stays the only link. The create form's
optional selector lists unowned active mailboxes and sets the chosen mailbox's owner in the same
transaction (audited); the invite is sent from the mailbox owned by the creating admin.
**Superseded by T-470 (2026-12-15):** the create form has no mailbox selector and `POST /users` has no
`mailbox_id` (a new user starts with no linked mailbox; mailboxes are assigned on the Mailboxes screen).
Decision 5 (T-458): the existing `POST /api/users` is replaced (breaking; no screen calls it): body
`name`, `email`, `role`, optional `mailbox_id`; no password field; the server always generates the
temporary password and sends the invite. `openapi.json`, the generated client and the ~17 tests in
tests/test_users_api.py are updated in Step 3.
Decision 6 (T-459): no fallback mailbox and no new setting. If the creating admin owns no active
mailbox, create-user and resend-invite are refused with a clear 409 ("Link a mailbox to your account
first"); same behaviour with the mock and with Graph.
**Superseded by T-470 (2026-12-15):** there is now a fallback. The invite is sent from the creating
admin's oldest active mailbox if they own one, otherwise from the optional setting `SYSTEM_SENDER_EMAIL`
(`Settings.system_sender_email`; blank means unset), recorded in `system_emails` with no mailbox id. The 409
("No sender is available: link an active mailbox to your account or ask an operator to set
SYSTEM_SENDER_EMAIL") only occurs when neither exists. Resend and reset use the same rule. In M7 the
sender becomes the admin's approved, OAuth-connected mailbox (see `docs/plan.md` 11.4 and M7).
Decision 7 (T-460): login returns a distinct "temporary password expired, ask an admin to resend your
invite" message only after the password verified correctly; a wrong password, unknown email or
disabled user keep the one generic 401; throttling and the audit reason `expired_temp_password` still
apply. The 48 hours is a named constant in code, not an environment setting.
Decision 8 (T-461): new password is 12 to 1024 characters (existing PASSWORD_MIN_LENGTH) and must
differ from the current one; no complexity rules, no breached-password check.
Decision 9 (T-462): the admin user screen is built at the existing `/users` route (placeholder page,
nav item and Admin tab already there), not `/admin/users`; every "/admin/users" below means `/users`.
Decision 10 (T-463): the existing user routes and 409 codes stay (not the plan's single PATCH and 400):
`PATCH /users/{id}` takes `name` and `role`; `POST /users/{id}/deactivate` and `/reactivate` are
unchanged; mailbox changes stay on the Mailboxes screen.
Decision 11 (T-464): `POST /users/{id}/resend-invite` works for any active user: pending users see
"Resend invite", users who already set a password see "Reset password" (confirmation dialog). It
issues a new temporary password, sets must_change_password, revokes the user's sessions, sends the
invite and is audited. Deactivated users cannot be re-invited (reactivate first).
All decisions needed for the plan are now made; the final plan awaits explicit approval.
-->

# Milestone 7 Prerequisite (A7): User Management, Admin Invite Email & Forced First-Login Password Reset

## 1. Objective
Replace the placeholder `/admin/users` screen with a complete Admin User Management module (Task A7) before starting Milestone 7 (Microsoft Graph). When an Admin creates a new user, the system generates a temporary password, emails the login URL and temporary credentials from the Admin's mailbox (via the existing `Sender` abstraction: `MockSender` now, `GraphSender` automatically in M7), and enforces a mandatory password change upon the user's first login.

## 2. Architecture & Security Rules
- **Backend (`BD_BACKEND`):** Modular monolith (FastAPI + SQLAlchemy 2.x + Alembic + PostgreSQL 17 + Procrastinate 3.x). All business logic in service functions; thin route handlers and task wrappers.
- **Permissions (`core.permissions`):** Server-side enforcement on every endpoint and service (`Admin` only for user CRUD; authenticated user for own password change).
- **Secrets & Logs (Security Rules 1 & 14):** Plain-text temporary passwords must NEVER be stored in PostgreSQL, written to `AuditLog`, or logged to stdout/files. Pass the plain-text temporary password only to the in-memory email render/enqueue call.
- **Sender Abstraction (`mail.senders`):** Send invite emails from the creating Admin's assigned mailbox using the active `Sender` (`MockSender` in local/MVP, seamlessly upgrading to `GraphSender` in M7). Do not bypass the `Sender` interface.
- **Test-Recipient Gate (`D-081`):** Check how internal/notification emails interact with `compliance` test-recipient allow-lists; ensure admin invite emails either bypass the prospect test-recipient block (since they are internal system notifications to staff) or document the exact rule clearly.

---

## 3. Step-by-Step Implementation Breakdown (Gated)

### Step 1: Database Schema & Migration (`BD_BACKEND`)
- **Model Updates (`app/core/models.py`):**
  - Add `must_change_password: Mapped[bool]` (default `False` for existing/seeded users, set to `True` on admin-created invites).
  - Add `temp_password_expires_at: Mapped[datetime | None]` (nullable UTC timestamp, e.g., `core.clock.now() + timedelta(hours=48)`).
  - Add `invited_by_id: Mapped[UUID | None]` (FK to `users.id`, nullable).
- **Migration:** Generate and review Alembic migration (`alembic revision --autogenerate`). Ensure existing users remain unaffected (`must_change_password=False`).

### Step 2: Core Auth, Password Policy & Forced-Reset Guard (`app/core/`)
- **Password Generation & Hashing:**
  - Add helper `generate_temp_password()` (cryptographically secure `secrets` module, 14+ chars, mixed case + digits + symbol, avoiding ambiguous characters).
  - Hash with Argon2 using existing password hasher.
- **Login & Expiry Check (`POST /api/auth/login`):**
  - If `must_change_password` is `True` and `temp_password_expires_at < core.clock.now()`, reject login with a clear error asking the user to contact an Admin to resend/reset their invite.
  - Return `must_change_password: bool` in login and `/api/auth/me` session responses.
- **Server-Side Route Guard (`core.permissions` / FastAPI dependency):**
  - Any authenticated user with `must_change_password == True` must be blocked (`403 Forbidden`, error code `PASSWORD_CHANGE_REQUIRED`) on all API endpoints EXCEPT:
    - `POST /api/auth/logout`
    - `GET /api/auth/me`
    - `POST /api/auth/change-password`
- **Change Password Endpoint (`POST /api/auth/change-password`):**
  - Accepts `current_password` and `new_password` (enforce minimum strength rules).
  - Verifies `current_password`, updates password hash, sets `must_change_password = False` and `temp_password_expires_at = None`, records an `AuditLog` event (`user.password_changed`), and keeps the active session valid.

### Step 3: Admin User Management Service, Invite Email & API (`app/core/` & `app/mail/`)
- **Service Functions (`app/core/services.py`):**
  - `list_users()`: Returns all users with role, active status, `must_change_password`, linked mailbox info, and timestamps.
  - `create_user(admin_user, name, email, role, mailbox_id=None)`:
    - Validates unique normalized email and valid role (`Representative`, `Manager`, `Admin`).
    - Generates temporary password, saves hashed password with `must_change_password = True` and 48h expiry.
    - Optionally links an unassigned `Mailbox` if provided.
    - Records `AuditLog` event (`user.created`, without the password).
    - Enqueues or triggers `send_user_invite_email` using the **Admin's mailbox** (fallback to configured system notification mailbox if the creating admin has no linked mailbox).
  - `update_user(admin_user, target_user_id, name=None, role=None, is_active=None, mailbox_id=None)`:
    - Prevents an admin from demoting or deactivating themselves (`400 Bad Request`).
    - If `is_active` transitions `True -> False` (leaver flow per Section 24.5), invalidate active sessions for that user and record audit log.
    - Records `AuditLog` event (`user.updated`) with before/after summary.
  - `resend_user_invite(admin_user, target_user_id)`:
    - Generates a fresh temporary password, resets 48h expiry, sets `must_change_password = True`, audits (`user.invite_resent`), and sends a new invite email from the Admin's mailbox.
- **Invite Email Template & Sending (`app/mail/`):**
  - Render clean HTML + plain-text email containing: greeting, Admin's name, Login URL (`FRONTEND_BASE_URL + "/login"`), user's email, temporary password, and expiry window (48 hours).
  - Send via `Sender.send()` from the Admin's mailbox so `MockSender` records it in the Outbox today and `GraphSender` sends it via Microsoft 365 in M7.
- **API Endpoints (`app/core/api.py`):**
  - `GET /api/users` (Admin only)
  - `POST /api/users` (Admin only)
  - `PATCH /api/users/{user_id}` (Admin only)
  - `POST /api/users/{user_id}/resend-invite` (Admin only)

### Step 4: OpenAPI Client & Frontend Implementation (`BD_FRONTEND`)
- **Typed Client:** Regenerate `@hey-api/openapi-ts` client from updated FastAPI OpenAPI schema.
- **Forced Password Reset Flow (`/change-password`):**
  - Update auth/session context to read `must_change_password`.
  - Add route guard in app layout/middleware: if `user.must_change_password === true`, redirect any route navigation to `/change-password` and hide main navigation links until completed.
  - Build `/change-password` page with current (temporary) password, new password, confirm password fields, and toast confirmation on success before redirecting to `/dashboard`.
- **Admin Users Page (`/admin/users`) — PAUSED (T-547, D-117):** no further UI work on this page for now; the Users tab stays admin-only (hidden from reps in the Setup tab row, `MANAGE_USERS` on every `/users` route). The permission and shared Setup tabs below come first. The description that follows is the original scope, kept for when the work resumes.
  - Replace the placeholder text with a structured table: Name, Email, Role badge, Linked Mailbox, Status (`Active`, `Pending First Login`, `Inactive`), and Actions.
  - **Create User Modal/Drawer:** Inputs for Full Name, Email, Role dropdown, optional Mailbox selector, plus a clear notice that an invite email with a temporary password will be sent from the Admin's mailbox.
  - **Edit / Actions:** Role selector, Active/Inactive toggle (with confirmation dialog for deactivation), and "Resend Invite" button for users still in `Pending First Login` state.

### Step 4b: Shared Setup Tabs for Reps (T-547, D-117) — built before the Users page resumes
The Sending limits, Mailboxes and Mappings tabs are reachable by reps under the "Setup" menu link (`/admin`); Users stays admin-only.
- **Backend (`core.permissions`):**
  - New `VIEW_SENDING_LIMITS` (rep, admin): `GET /sending/limits` and `GET /sending/default-timezone`. `MANAGE_SENDING_LIMITS` stays admin-only for every `PUT` and the test-recipient routes, and each service re-checks it.
  - New `MANAGE_REFERENCE_MAPPINGS` (rep, admin): `/reference-mappings` list, create and edit (industries and states), and `PATCH /source-profiles/{id}` for name and layout. Changing `is_active` (deactivate or reactivate) stays admin-only through `MANAGE_SOURCE_PROFILES`, re-checked in `imports.profiles.update_profile`.
  - Mailboxes need no new capability: reps use `CONNECT_OWN_MAILBOX` (`/mailbox-connections`: list own, connect, disconnect); only `MANAGE_MAILBOXES` (admin) lists all mailboxes and approves, rejects or revokes. Managers get none of these.
- **Frontend:** the "Admin" menu link is now "Setup" for rep and admin; `lib/admin/tabs.ts` gives each tab a role list and the tab row shows reps Sending limits, Mailboxes and Mappings only. Sending limits renders read-only for a rep (inputs disabled, Save buttons hidden). The Mailboxes tab shows the caller's own mailboxes with the status badge (Pending approval, Approved, Rejected) and Connect Outlook; an admin also gets the all-mailboxes table and the approve / reject card. Mappings is unchanged for both roles.
- **Tests:** permission-matrix entries for the two new capabilities; a rep reads but cannot `PUT` limits and the default zone (403); a manager gets 403 on both; a rep lists, creates and edits industry and state mappings; a rep renames a source profile but gets 403 sending `is_active`; Vitest for the role-aware tab row, the read-only limits form and zone field, and the shared Mailboxes tab.

### Step 5: Automated Tests & Verification
- **Backend (`pytest`):**
  - Permission matrix tests: verify `Representative` and `Manager` receive `403` on all `/api/users` endpoints.
  - User creation test: verifies DB row, `must_change_password=True`, audit log written, no plain-text password in DB/audit/logs, and invite email appears in `OutboxMessage` (via `MockSender`) addressed from the Admin's mailbox with the login link.
  - First-login enforcement test: verify user with `must_change_password=True` gets `403 PASSWORD_CHANGE_REQUIRED` on `/api/leads` and `/api/campaigns`, succeeds on `/api/auth/change-password`, and then accesses `/api/leads` normally.
  - Expired temporary password test using `core.clock` offset (+49 hours).
  - Self-deactivation guard test and session revocation on user deactivation.
- **Frontend (`tsc`, `eslint`, `Vitest`):**
  - Component tests for `/admin/users` table/create modal and `/change-password` redirect guard.
- **Quality Gate:** Run `make check` (`ruff`, `pytest`, OpenAPI sync check, `tsc`, `eslint`, frontend tests) until completely green.

---

## Execution Rules
1. First, create `milestone/M7-prerequisite-user-onboarding.md` with this exact plan.
2. Execute **one step at a time** (Step 1 → Step 2 → Step 3 → Step 4 → Step 5), showing verification results after each step and waiting for approval before moving to the next step.
