<!--
database.md: beginner-friendly reference for every database model in BD Assistant.
Needed so a new developer can learn what each table stores without reading the code first.
Verified against the SQLAlchemy models under BD_BACKEND/app on 2026-11-20 (migrations 0001-0013).
-->

# BD Assistant database models

This file explains every database table ("model") that exists in the code today: what it is for, where it is defined, an example, and every column. It describes what is **built**. Tables that are only planned are listed at the end and are not documented field by field, because they do not exist yet.

## How to read this file

- **Model** = a Python class that SQLAlchemy maps to one PostgreSQL **table**. One row in the table is one object (one user, one company, ...).
- All models inherit from `Base` in `BD_BACKEND/app/db.py`.
- Migrations in `BD_BACKEND/migrations/versions/` create the tables. Rule: never edit a migration that was already applied; add a new one.
- Decision numbers like D-008 point to `docs/requirements/Q-A.md`.

### Conventions shared by most tables

| Convention | Meaning |
|---|---|
| `id` is a UUID | Every table has a random unique `id` made by the database with `gen_random_uuid()`. Helper: `uuid_pk()` in `BD_BACKEND/app/core/model_helpers.py`. |
| `created_at` / `updated_at` | Added by `TimestampMixin` (same helper file). Both are timestamps with time zone, set from `core.clock.now()` (never `datetime.now()`), and `updated_at` refreshes on every change. Tables that use the mixin list these two fields below as "(from `TimestampMixin`)". |
| Fixed-value columns | Columns such as `status` are stored as text plus a named CHECK constraint (not a PostgreSQL enum), so the list of allowed values can grow later. Helpers: `enum_column()` and `in_check()`. The one exception is `users.role`, which is a real PostgreSQL enum named `user_role`. |
| Foreign keys | `ondelete="CASCADE"` = deleting the parent also deletes this row. `SET NULL` = this row stays, the link becomes empty. `RESTRICT` = the parent cannot be deleted while this row exists. |
| Latest values only | Lead data keeps only the newest values, with no change history (D-008). |

## Table of contents

| # | Model | Table | File |
|---|---|---|---|
| 1 | [User](#1-user) | `users` | `app/core/models.py` |
| 2 | [UserSession](#2-usersession) | `sessions` | `app/core/models.py` |
| 3 | [Setting](#3-setting) | `settings` | `app/core/models.py` |
| 4 | [ClockOffset](#4-clockoffset) | `clock_offsets` | `app/core/models.py` |
| 5 | [JobLock](#5-joblock) | `job_locks` | `app/core/models.py` |
| 6 | [AuditLog](#6-auditlog) | `audit_log` | `app/audit/models.py` |
| 7 | [Company](#7-company) | `companies` | `app/leads/models.py` |
| 8 | [Person](#8-person) | `people` | `app/leads/models.py` |
| 9 | [PersonEmail](#9-personemail) | `person_emails` | `app/leads/models.py` |
| 10 | [PersonPhone](#10-personphone) | `person_phones` | `app/leads/models.py` |
| 11 | [SocialProfile](#11-socialprofile) | `social_profiles` | `app/leads/models.py` |
| 12 | [ContactChannel](#12-contactchannel) | `contact_channels` | `app/leads/models.py` |
| 13 | [QuarantineRecord](#13-quarantinerecord) | `quarantine_records` | `app/leads/models.py` |
| 14 | [DuplicateCandidate](#14-duplicatecandidate) | `duplicate_candidates` | `app/leads/models.py` |
| 15 | [MergeRecord](#15-mergerecord) | `merge_records` | `app/leads/models.py` |
| 16 | [Segment](#16-segment) | `segments` | `app/leads/models.py` |
| 17 | [LeadNote](#17-leadnote) | `lead_notes` | `app/leads/models.py` |
| 18 | [LeadEvent](#18-leadevent) | `lead_events` | `app/leads/models.py` |
| 19 | [Touch](#19-touch) | `touches` | `app/leads/models.py` |
| 20 | [LeadStatusFlag](#20-leadstatusflag) | `lead_status_flags` | `app/leads/models.py` |
| 21 | [IndustryMapping](#21-industrymapping) | `industry_mappings` | `app/leads/models.py` |
| 22 | [StateMapping](#22-statemapping) | `state_mappings` | `app/leads/models.py` |
| 23 | [SourceProfile](#23-sourceprofile) | `source_profiles` | `app/imports/models.py` |
| 24 | [ImportFile](#24-importfile) | `import_files` | `app/imports/models.py` |
| 25 | [ColumnMapping](#25-columnmapping) | `column_mappings` | `app/imports/models.py` |
| 26 | [RawRow](#26-rawrow) | `raw_rows` | `app/imports/models.py` |
| 27 | [ImportReport](#27-importreport) | `import_reports` | `app/imports/models.py` |
| 28 | [ImportChange](#28-importchange) | `import_changes` | `app/imports/models.py` |
| 29 | [OptOut](#29-optout) | `opt_outs` | `app/compliance/models.py` |
| 30 | [ComplianceGateStatus](#30-compliancegatestatus) | `compliance_gate_status` | `app/compliance/models.py` |
| 31 | [ComplianceChecklistItem](#31-compliancechecklistitem) | `compliance_checklist_items` | `app/compliance/models.py` |
| 32 | [ErasureRecord](#32-erasurerecord) | `erasure_records` | `app/compliance/models.py` |
| 33 | [VoiceSetting](#33-voicesetting) | `voice_settings` | `app/content/models.py` |
| 34 | [SizeProfile](#34-sizeprofile) | `size_profiles` | `app/content/models.py` |
| 35 | [IndustryProfile](#35-industryprofile) | `industry_profiles` | `app/content/models.py` |
| 36 | [KnowledgeItem](#36-knowledgeitem) | `knowledge_items` | `app/content/models.py` |
| 37 | [KnowledgeEmbedding](#37-knowledgeembedding) | `knowledge_embeddings` | `app/content/models.py` |
| 38 | [IndustryProfileItem](#38-industryprofileitem) | `industry_profile_items` | `app/content/models.py` |
| 39 | [EmailStructure](#39-emailstructure) | `email_structures` | `app/content/models.py` |
| 40 | [StructureSection](#40-structuresection) | `structure_sections` | `app/content/models.py` |
| 41 | [ConfigVersion](#41-configversion) | `config_versions` | `app/content/models.py` |
| 42 | [Campaign](#42-campaign) | `campaigns` | `app/campaigns/models.py` |
| 43 | [CampaignLead](#43-campaignlead) | `campaign_leads` | `app/campaigns/models.py` |
| 44 | [EmailSequence](#44-emailsequence) | `email_sequences` | `app/campaigns/models.py` |
| 45 | [EmailDraft](#45-emaildraft) | `email_drafts` | `app/campaigns/models.py` |
| 46 | [ValidationResult](#46-validationresult) | `validation_results` | `app/campaigns/models.py` |
| 47 | [Mailbox](#47-mailbox) | `mailboxes` | `app/outreach/models.py` |
| 48 | [OutreachMessage](#48-outreachmessage) | `outreach_messages` | `app/outreach/models.py` |
| 49 | [SendAttempt](#49-sendattempt) | `send_attempts` | `app/outreach/models.py` |
| 50 | [MailThread](#50-mailthread) | `mail_threads` | `app/mail/models.py` |
| 51 | [OutboxMessage](#51-outboxmessage) | `outbox_messages` | `app/mail/models.py` |
| 52 | [InboundMessage](#52-inboundmessage) | `inbound_messages` | `app/mail/models.py` |
| 53 | [DeltaCursor](#53-deltacursor) | `delta_cursors` | `app/mail/models.py` |
| 54 | [ReplyClassification](#54-replyclassification) | `reply_classifications` | `app/mail/models.py` |
| 55 | [BounceRecord](#55-bouncerecord) | `bounce_records` | `app/mail/models.py` |
| 56 | [Notification](#56-notification) | `notifications` | `app/notifications/models.py` |
| 57 | [SlaReminder](#57-slareminder) | `sla_reminders` | `app/notifications/models.py` |
| 58 | [CampaignAttachment](#58-campaignattachment) | `campaign_attachments` | `app/campaigns/models.py` |
| 60 | [BouncedEmail](#60-bouncedemail) | `bounced_emails` | `app/compliance/models.py` |
| 61 | [CampaignPauseSession](#61-campaignpausesession) | `campaign_pause_sessions` | `app/campaigns/pause_models.py` |
| 62 | [CampaignPauseChange](#62-campaignpausechange) | `campaign_pause_changes` | `app/campaigns/pause_models.py` |
| 63 | [SystemEmail](#63-systememail) | `system_emails` | `app/mail/models.py` |
| 64 | [MailboxToken](#64-mailboxtoken) | `mailbox_tokens` | `app/mail/models.py` |
| 65 | [OAuthState](#65-oauthstate) | `oauth_states` | `app/mail/models.py` |
| 66 | [KnowledgeSource](#66-knowledgesource) | `knowledge_sources` | `app/content/models.py` |
| 67 | [KnowledgeChunk](#67-knowledgechunk) | `knowledge_chunks` | `app/content/models.py` |
| 68 | [KnowledgeCandidate](#68-knowledgecandidate) | `knowledge_candidates` | `app/content/models.py` |
| 69 | [KnowledgeSourcePage](#69-knowledgesourcepage) | `knowledge_source_pages` | `app/content/models.py` |
| 70 | [OutreachMessageOpen](#70-outreachmessageopen) | `outreach_message_opens` | `app/mail/models.py` |

All paths above are relative to `BD_BACKEND/`. The registry `BD_BACKEND/app/models.py` imports every module's `models.py` so Alembic and the tests see the whole schema.

## How the tables relate (big picture)

```
users ──< sessions
  │
  ├── owns ──> people ──> companies
  │              │
  │              ├──< person_emails / person_phones / social_profiles
  │              ├──< lead_notes / lead_events / touches / lead_status_flags
  │              ├──< duplicate_candidates, merge_records
  │              └──< raw_rows >── import_files ──< column_mappings
  │                                    │            └── source_profiles
  │                                    └── import_reports ──< import_changes
  └── quarantine_records ── raw_rows
```

`>`/`<` mean "many rows point to one row". Companies also own `contact_channels`.

The compliance tables stand apart on purpose: `opt_outs` is matched to people by email address (not by a link), and `erasure_records` keeps a plain person id with no link, so both outlive the person they refer to. `compliance_gate_status` and `compliance_checklist_items` only point to `users`.

---

# Core module (`app/core/models.py`)

## 1. User

**Model Overview:** A person who can sign in to BD Assistant (a sales rep or an admin).

**File Location:** `BD_BACKEND/app/core/models.py` (class `User`, table `users`; enum `UserRole`).

**Purpose:** Stores the login identity and role. The role decides what the person may do (permissions are checked server-side). Example: `priya@alphaleo.example` with role `rep` signs in, and the leads she owns point to her `id`. Emails are stored lowercase and are unique ignoring case (a CHECK forces lowercase and a unique index on `lower(email)` blocks case-only duplicates). The table is named `users` because `user` is a reserved word in PostgreSQL.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the user, generated by the database. Other tables point to it. |
| `email` | String(320), required | Sign-in email. Always lowercase; unique regardless of case. |
| `password_hash` | Text, required | Argon2id hash of the password. The plain password is never stored. |
| `name` | String(255), optional (migration 0040, A7) | The person's display name for the user list and the invite greeting. Empty for seeded and older users; screens then show the email. The create-user API (planned, A7 Step 3) requires it. |
| `role` | PostgreSQL enum `user_role`, required | One of `rep` (shown as User in the UI) or `admin`. Controls permissions. The `manager` value was removed by migration 0045 (T-600, 2026-12-18); existing managers became `rep`. |
| `is_active` | Boolean, required, default `true` | `false` means the user was deactivated and cannot sign in (users who wrote notes are deactivated, not deleted). |
| `must_change_password` | Boolean, required, default `false` (migration 0039, A7) | `true` while the user holds an admin-issued temporary password. The server then blocks every route except logout, `/auth/me` and change-password (planned, A7 Step 2). Seeded and existing users are `false`. |
| `temp_password_expires_at` | DateTime (timezone), optional (0039) | When the temporary password stops working (planned: 48 hours after the invite). Only allowed while `must_change_password` is `true` (CHECK `ck_users_temp_expiry_needs_pending_change`); cleared when the user sets their own password. |
| `invited_by_id` | UUID, optional, foreign key to `users.id` (SET NULL) (0039) | The admin who created or last re-invited this user. Indexed. The temporary password itself is never stored; only its Argon2id hash sits in `password_hash`. |
| `created_at` | DateTime (timezone), required | When the user was created (from `core.clock.now()`). |
| `updated_at` | DateTime (timezone), required | Last time the row changed; refreshes automatically. |

## 2. UserSession

**Model Overview:** One signed-in browser session of a user.

**File Location:** `BD_BACKEND/app/core/models.py` (class `UserSession`, table `sessions`). Named `UserSession` to avoid clashing with SQLAlchemy's `Session`.

**Purpose:** After login the server creates a random token, gives it to the browser in a cookie, and stores only the SHA-256 hash of it here. On each request the server hashes the cookie and looks the row up. A session is active while `revoked_at` is empty and `expires_at` is in the future. Example: Priya logs in on Monday at 09:00 and gets a session expiring in the evening; logging out sets `revoked_at`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the session. |
| `user_id` | UUID, required, foreign key to `users.id` (CASCADE) | The user who owns the session. Deleting the user deletes their sessions. |
| `token_hash` | String(64), required, unique | Hex SHA-256 of the session token (exactly 64 characters). The raw token is never stored. |
| `created_at` | DateTime (timezone), required | When the session started. |
| `expires_at` | DateTime (timezone), required | When the session stops being valid. Must be later than `created_at`. No default: the session service decides the lifetime. |
| `revoked_at` | DateTime (timezone), optional | Set when the session was ended early (logout). Empty means not revoked. |

## 3. Setting

**Model Overview:** One admin-editable configuration value (a key and its value).

**File Location:** `BD_BACKEND/app/core/models.py` (class `Setting`, table `settings`).

**Purpose:** Holds things admins can change without a code release: sending limits, AI model names, feature flags, personal-email-domain and generic-prefix lists. Which keys exist and what shape each value has is decided by the (planned) settings service, so a new setting needs no migration. No rows are seeded yet and no service uses the table yet. Example: key `email.blocked_domains` with value `["gmail.com", "yahoo.com"]`.

**Company signature keys (T-523, no migration):** `app/content/company_profile.py` stores the company details of the email signature as six rows with string values: `company.website`, `company.linkedin_url`, `company.location`, `company.tagline`, `company.logo_url` and `company.default_title`. A missing row means the code default (website, LinkedIn page, logo and location "Hyderabad, Telangana" are pre-filled; tagline and title are empty); the first admin save writes all six rows. Their edit history is in `config_versions` (type `company_profile`, see section 41).

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the setting row. |
| `key` | String(128), required, unique | Name of the setting. Only lowercase letters, digits, underscores and dots (e.g. `email.blocked_domains`). |
| `value` | JSONB, required | The value: a string, number, boolean, list or object. |
| `version` | Integer, required, default `1` | Starts at 1 and must stay at least 1. The settings service (planned) increases it on every change. |
| `created_at` | DateTime (timezone), required | When the setting was created. |
| `updated_at` | DateTime (timezone), required | Last change time; refreshes automatically. |
| `updated_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Last user who changed the value. Stays empty-linked if that user is deleted. |

## 4. ClockOffset

**Model Overview:** The admin "test clock" offset, stored in at most one row.

**File Location:** `BD_BACKEND/app/core/models.py` (class `ClockOffset`, table `clock_offsets`).

**Purpose:** Lets an admin move the app's notion of "now" forward for testing scheduled sending. A missing row means offset zero. Since M5-A2, `core/clock_service.py` reads and writes it and every process copies it into `core.clock`. The service allows 0 to 365 days forward only and refuses changes while real sending is on; the offset must be zero before real sending is activated (decision record 0002). No schema change in M5-A2. Example: `offset_seconds = 86400` makes the app think it is one day later.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the row. |
| `singleton` | Boolean, required, default `true` | Always `true`. Together with a unique constraint it limits the table to one row. |
| `offset_seconds` | BigInteger, required, default `0` | Seconds added to real time. The column is signed, but the service only stores 0 to 365 days (31,536,000 seconds). |
| `updated_at` | DateTime (timezone), required | When the offset last changed. |
| `updated_by` | UUID, optional, foreign key to `users.id` (SET NULL) | The admin who last changed it. |

## 5. JobLock

**Model Overview:** A lock that says "one worker is currently doing this named piece of work".

**File Location:** `BD_BACKEND/app/core/models.py` (class `JobLock`, table `job_locks`).

**Purpose:** Stops two background workers doing the same thing at once where the job queue (Procrastinate) does not already guard it, e.g. polling the same mailbox. A row exists only while the lock is held: taking the lock inserts it, releasing deletes it. `expires_at` lets a lock left by a crashed worker be reclaimed. Acquire/release code is planned, not built. Example: name `poll_mailbox:42`, held by `worker-1`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the lock row. |
| `name` | String(255), required, unique | What is locked. Unique so only one worker can hold it. |
| `locked_by` | String(128), required | Identifier of the worker holding the lock. |
| `locked_at` | DateTime (timezone), required | When the lock was taken. |
| `expires_at` | DateTime (timezone), required | When the lock may be taken over. Must be later than `locked_at`. Indexed for cleanup. |

---

# Audit module (`app/audit/models.py`)

## 6. AuditLog

**Model Overview:** An append-only diary of sensitive actions (logins, role changes, approvals).

**File Location:** `BD_BACKEND/app/audit/models.py` (class `AuditLog`, table `audit_log`). Rows are written by `audit.services.record()`.

**Purpose:** Lets people review who did what and when. PostgreSQL triggers (migration 0004) reject UPDATE, DELETE and TRUNCATE, so history cannot be changed even by a bug. It is a "leaf" module with no foreign keys on purpose, so it never blocks deletes elsewhere. Example: a failed login for an unknown email creates a row with no `actor_user_id`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the event. |
| `occurred_at` | DateTime (timezone), required | When it happened. Indexed. |
| `actor_user_id` | UUID, optional | The user who did it. Plain UUID, deliberately not a foreign key. Empty when there is no user (e.g. failed login for an unknown email). Indexed. |
| `action` | String(64), required | Action name (allowed values live in the `AuditAction` class). Text, not a DB enum, because every milestone adds actions. Indexed. |
| `object_type` | String(64), optional | Kind of object affected, e.g. `user`. |
| `object_id` | String(64), optional | Id of the affected object, stored as text so any id style fits. |
| `summary` | JSONB, optional | Before/after summary. Never holds passwords or tokens (enforced in `record()`). |
| `ip_address` | String(45), optional | Client IP; 45 characters fit the longest IPv6 text. |

**Approval details in `summary` (T-669).** `sequence.approval_requested` and `sequence.approved` rows carry `scope` (`lead`, or `campaign` for whole-campaign request and approve-all) and `action_id` (a random id made once per click and shared by every row that click writes, saved in the same transaction). The campaign activity timeline shows the rows of one `campaign` action as one line with the number of leads. Rows written before T-669 have no `action_id` (old approvals have no `scope` either) and are never grouped. Example: approving 6 leads with one click writes 6 rows with the same `action_id`.

---

# Leads module (`app/leads/models.py`)

The leads tables are the "unified lead layer": the import module (M2) will write and merge them, and search and lead-detail screens (M3) will read them. No service reads or writes them yet.

## 7. Company

**Model Overview:** A target company that leads work for.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `Company`, table `companies`).

**Purpose:** Keeps the latest known facts about a company so BD can filter and segment (industry, size, technologies, location). Matching during import uses, in order, Apollo account id, then domain, then normalized name (D-077). Example: "Acme Corp", domain `acme.com`, industry "Software", technologies `["salesforce", "aws"]`, so `uses_salesforce` is `true`. Salesforce is only a filterable attribute, not an integration.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the company. |
| `apollo_account_id` | String(64), optional, unique | The company's id in Apollo (the lead source); first matching key. |
| `domain` | String(255), optional | Website domain, lowercase (CHECK). Second matching key. Indexed. |
| `name` | String(255), required | Company name as displayed. |
| `normalized_name` | String(255), required | Simplified name used for matching. Third matching key. Indexed. |
| `name_is_derived` | Boolean, required, default `false` | `true` when the name was guessed from the work-email domain (D-071). |
| `industry` | String(255), required, default `Unknown` | Standardized industry. Missing industry is stored as "Unknown", never quarantined (D-070). Indexed. |
| `naics` | String(255), optional | NAICS industry code(s). Apollo may put several in one cell, e.g. `81392, 531120, 523940` (widened from 16 by migration 0018). |
| `sic` | String(255), optional | SIC industry code(s), same format as `naics` (widened from 16 by migration 0018). |
| `employee_count` | Integer, optional | Number of employees; must be 0 or more. |
| `annual_revenue` | Numeric(18,2), optional | Yearly revenue as given by the source (no currency recorded); 0 or more. |
| `funding_stage` | String(64), optional | Funding stage, e.g. "Series A". |
| `latest_funding_round_type` | String(64), optional | Type of the most recent funding round. |
| `total_funding` | Numeric(18,2), optional | Total money raised as given; 0 or more. |
| `latest_funding_date` | DateTime (timezone), optional | Date of the latest funding round. |
| `technologies` | Array of Text, required, default empty | Lowercased technology names used by the company. GIN-indexed for "contains" filters. |
| `keywords` | Array of Text, required, default empty | Lowercased keywords describing the company. GIN-indexed. |
| `uses_salesforce` | Boolean, required, default `false` | Derived from `technologies`; the leads service recomputes it whenever technologies change. |
| `hq_city` | String(128), optional | Headquarters city. |
| `hq_state` | String(128), optional | Headquarters state. Indexed together with `hq_country`. |
| `hq_country` | String(128), optional | Headquarters country. |
| `founded_year` | Integer, optional | Year founded. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 8. Person

**Model Overview:** A lead: one individual the BD team may contact.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `Person`, table `people`).

**Purpose:** The central lead record; emails, phones, notes, touches and flags attach to it. Example: "Dana Lee", VP Sales at Acme, owned by rep Priya, in Chicago. Only `first_name` is mandatory (D-069). "Possible duplicate" is not a column: it is derived from open `duplicate_candidates` rows (D-092). Rows are removed only by merge or erase-person (D-099), so there is no soft-delete column. App-specific lead states are derived from touches, flags and opt-outs (D-064, D-074), not stored here.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the person. |
| `source_record_id` | String(64), optional | The person's id in the source system (first matching key). Not unique: uncertain matches import as separate records until an admin merges them (D-092). Indexed. |
| `linkedin_url` | String(512), optional | LinkedIn profile URL (second matching key). Indexed. |
| `first_name` | String(128), required | First name (mandatory field, D-069). |
| `last_name` | String(128), optional | Last name. |
| `title` | String(255), optional | Job title. |
| `seniority` | String(64), optional | Seniority level (e.g. "VP"). Indexed. |
| `department` | String(128), optional | Department. |
| `city` | String(128), optional | City of the person. |
| `state` | String(128), optional | State of the person. |
| `country` | String(128), optional | Country. Indexed together with `state`. |
| `timezone` | String(64), optional | IANA time zone name (e.g. `America/Chicago`) used for scheduling; the rep's zone is used when empty (D-014, D-078). |
| `owner_id` | UUID, optional, foreign key to `users.id` (SET NULL) | The rep who owns the lead. Empty means the "Unassigned" pool for an admin to assign (D-075). Indexed. |
| `company_id` | UUID, optional, foreign key to `companies.id` (SET NULL) | The person's company. Indexed. |
| `source_status` | String(128), optional | Status exactly as imported (free text). |
| `source_stage` | String(128), optional | Stage exactly as imported (free text). |
| `lists` | Array of Text, required, default empty | Source lists the person belongs to, kept as tags (D-074). |
| `last_contacted_at` | DateTime (timezone), optional | When the person was last contacted. |
| `email_bounced` | Boolean, required, default `false` | `true` if an email to them bounced. |
| `replied_at` | DateTime (timezone), optional | When they last replied. |
| `intent_signals` | JSONB, optional | Buying-intent data from the source. Stored but unused in the MVP (D-074). |
| `qualify_contact` | Boolean, optional | Source flag saying whether to qualify the contact. Stored but unused in the MVP. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 9. PersonEmail

**Model Overview:** One email address belonging to a person.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `PersonEmail`, table `person_emails`; enums `EmailType`, `EmailVerificationStatus`).

**Purpose:** A person can have several addresses. Only `work` addresses are used for outreach (D-072). Unverified addresses stay eligible with a warning (D-042). Opt-out checks look addresses up by `normalized_address`. Example: `Dana.Lee@Acme.com` is stored as `address`, and `dana.lee@acme.com` as `normalized_address`. A person has at most one primary address. The same address is unique per person but not globally, because possible duplicates can share one until merged (D-092).

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id of the email row. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | Owner. Erase-person removes the person's addresses (D-099). |
| `address` | String(320), required | Address exactly as received, for display. |
| `normalized_address` | String(320), required | Lowercased, trimmed address for matching and opt-out lookups (D-066, D-077). Unique per person; indexed. |
| `type` | Text with CHECK (`work`, `personal`, `generic`), required | Kind of address. |
| `verification_status` | Text with CHECK (`verified`, `unverified`), required, default `unverified` | Whether the source verified it. |
| `is_primary` | Boolean, required, default `false` | `true` for the person's main address (at most one per person). |
| `is_invalid` | Boolean, required, default `false` | Set when the address bounced (D-073); an invalid address is never used. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 10. PersonPhone

**Model Overview:** A phone number of a person.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `PersonPhone`, table `person_phones`).

**Purpose:** Stores the person's phone numbers with the source's own label. Example: `+1 312 555 0100`, type `mobile`. The same number cannot be added twice for one person.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | Owner of the number. |
| `number` | String(64), required | The phone number. Unique per person. |
| `type` | String(32), optional | Free-text label such as `mobile` or `work` (the source's label list is not agreed). |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 11. SocialProfile

**Model Overview:** A social-network profile link of a person.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `SocialProfile`, table `social_profiles`).

**Purpose:** Keeps LinkedIn and other profile URLs so reps can open them from the lead page. Example: network `linkedin`, URL `https://linkedin.com/in/danalee`. The same URL cannot be added twice for one person.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | Owner of the profile. |
| `network` | String(32), required | Network name, lowercase by convention (`linkedin`, `twitter`, ...). |
| `url` | String(512), required | Profile URL. Unique per person. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 12. ContactChannel

**Model Overview:** A company-level contact channel that is not a named person's address.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `ContactChannel`, table `contact_channels`; enum `ContactChannelType`).

**Purpose:** Stores generic company contacts such as `info@acme.com` or the main phone line, kept apart from people. Example: company Acme, type `email`, value `info@acme.com`. The same (company, type, value) cannot repeat.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `company_id` | UUID, required, foreign key to `companies.id` (CASCADE) | Company that owns the channel. |
| `channel_type` | Text with CHECK (`email`, `phone`), required | Kind of channel. |
| `value` | String(320), required | The address or number. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 13. QuarantineRecord

**Model Overview:** An imported row held aside for a human to fix, release or discard.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `QuarantineRecord`, table `quarantine_records`; enum `QuarantineStatus`).

**Purpose:** Rows that fail checks (for example only a personal email, D-072) are not turned into leads; they wait here (D-068, D-107). BD edits the `payload` copy; the untouched original stays in `raw_rows` (D-099). Example: a row with only `dana@gmail.com` gets issues `["personal_email_only"]` and status `open`; an admin releases it, status `released`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `issues` | JSONB list, required, default `[]` | Reason codes found on the row, e.g. `["personal_email_only"]`. |
| `status` | Text with CHECK (`open`, `released`, `discarded`), required, default `open` | Where the record is in its lifecycle. Indexed. |
| `payload` | JSONB, required | The row's values as BD edits them. |
| `resolved_by` | UUID, optional, foreign key to `users.id` (SET NULL) | User who released or discarded it. |
| `resolved_at` | DateTime (timezone), optional | When it was resolved. Must be empty exactly when status is `open` (CHECK). |
| `raw_row_id` | UUID, optional, unique, foreign key to `raw_rows.id` (CASCADE) | Link to the untouched original row (added by migration 0007). Each raw row has at most one record. Deleted with the raw row because the payload holds the same personal data. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 14. DuplicateCandidate

**Model Overview:** A pair of people the system thinks might be the same person.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `DuplicateCandidate`, table `duplicate_candidates`; enum `DuplicateStatus`).

**Purpose:** When matching is uncertain, both records are kept and the pair is flagged for an admin to decide (D-092). The pair is stored once, with `person_a_id` smaller than `person_b_id`, so (A,B) and (B,A) cannot both exist. Example: two "Dana Lee" rows at `acme.com` flagged with reason `name_and_company_domain`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `person_a_id` | UUID, required, foreign key to `people.id` (CASCADE) | First person of the pair (the smaller id). |
| `person_b_id` | UUID, required, foreign key to `people.id` (CASCADE) | Second person of the pair. Indexed. |
| `reason` | String(255), required | Matching rule that raised the pair, e.g. `name_and_company_domain`. |
| `status` | Text with CHECK (`open`, `merged`, `not_duplicate`), required, default `open` | Review state. Indexed. |
| `decided_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Admin who decided. |
| `decided_at` | DateTime (timezone), optional | When decided. Empty exactly when status is `open` (CHECK). |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 15. MergeRecord

**Model Overview:** The history of one merge of two people.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `MergeRecord`, table `merge_records`).

**Purpose:** When two people are merged, the survivor stays and the other row is deleted; this table keeps a snapshot of what was absorbed (D-108). Example: Dana Lee #2 is merged into Dana Lee #1; the snapshot holds #2's old values. It has no `created_at`/`updated_at`; `merged_at` plays that role.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `survivor_id` | UUID, required, foreign key to `people.id` (CASCADE) | The person who remains. Erasing the survivor also removes the snapshot (it holds personal data). Indexed. |
| `absorbed_person_id` | UUID, required | Id of the person that was merged away. Deliberately not a foreign key because that row no longer exists. |
| `snapshot` | JSONB, required | The absorbed person's data at merge time. |
| `merged_by` | UUID, optional, foreign key to `users.id` (SET NULL) | User who performed the merge. |
| `merged_at` | DateTime (timezone), required | When the merge happened. |

## 16. Segment

**Model Overview:** A saved, named search filter.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `Segment`, table `segments`; enum `SegmentVisibility`).

**Purpose:** Lets a rep save a filter combination and reuse it, privately or shared with every BD user (D-009). The filters are stored as data that the search module turns into queries, never as raw SQL. Example: "US fintech, Salesforce users" with filters `{"industry": "Fintech", "uses_salesforce": true}`, visibility `shared`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `name` | String(255), required | Segment name. |
| `filters` | JSONB, required | The saved filter set. |
| `visibility` | Text with CHECK (`private`, `shared`), required, default `private` | Who can see the segment. |
| `owner_id` | UUID, optional, foreign key to `users.id` (SET NULL) | User who owns it. Indexed. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 17. LeadNote

**Model Overview:** A free-text note a colleague wrote about a lead.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `LeadNote`, table `lead_notes`).

**Purpose:** Lets reps share context. Notes are visible to every rep. Example: "Met at SaaStr, wants a demo in Q1." A user who wrote notes cannot be deleted (RESTRICT); deactivate them instead.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | The lead the note is about. Indexed. |
| `author_id` | UUID, required, foreign key to `users.id` (RESTRICT) | Who wrote it. |
| `body` | Text, required | The note text. Must not be blank (CHECK). |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 18. LeadEvent

**Model Overview:** One entry in a lead's timeline.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `LeadEvent`, table `lead_events`).

**Purpose:** Records things that happened to a lead (imported, merged, flagged, contacted) so the lead page can show a timeline. Example: event type `flag.set` with detail `{"flag": "partner"}`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | The lead the event belongs to. |
| `event_type` | String(64), required | Event code such as `flag.set`. Only lowercase letters, digits, underscores and dots (CHECK). The set grows with each module. |
| `detail` | JSONB, optional | Extra information about the event. |
| `actor_id` | UUID, optional, foreign key to `users.id` (SET NULL) | User who caused it, if any. |
| `occurred_at` | DateTime (timezone), required | When it happened. Indexed together with `person_id`. |
| `campaign_id` | UUID, optional | Related campaign. Plain UUID for now; the foreign key arrives with the campaigns migration. |
| `outreach_message_id` | UUID, optional | Related outreach message. Plain UUID for now; the foreign key arrives with the outreach migration. |

## 19. Touch

**Model Overview:** One contact with a lead on any channel (the shared contact history).

**File Location:** `BD_BACKEND/app/leads/models.py` (class `Touch`, table `touches`; enums `TouchChannel`, `TouchDirection`, `TouchStatus`).

**Purpose:** Lets everyone see how often and how a lead was contacted (D-026, D-034). Only the `email` channel exists in v1. Example: an outbound email sent by Priya with status `sent`; later an inbound one with status `replied`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | The lead contacted. |
| `channel` | Text with CHECK (`email`), required | How the contact happened. |
| `direction` | Text with CHECK (`outbound`, `inbound`), required | Whether the user contacted the lead or the lead contacted the user. |
| `rep_id` | UUID, optional, foreign key to `users.id` (SET NULL) | The rep who made the contact; history stays if the user is deleted. |
| `status` | Text with CHECK (`sent`, `opened`, `bounced`, `replied`, `demoed`), required | Engagement outcome (D-063). |
| `occurred_at` | DateTime (timezone), required | When it happened. Indexed together with `person_id`. |
| `campaign_id` | UUID, optional | Related campaign. Plain UUID until the campaigns migration adds the foreign key. |
| `outreach_message_id` | UUID, optional | Related outreach message. Plain UUID until the outreach migration adds the foreign key. |

## 20. LeadStatusFlag

**Model Overview:** A business flag currently set on a person.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `LeadStatusFlag`, table `lead_status_flags`; enum `LeadStatusFlagType`).

**Purpose:** Marks leads such as existing customers or competitors so campaigns can exclude them (D-022, D-065, D-101). Clearing a flag deletes the row (D-008); the audit log and lead timeline keep the set/clear history. Example: Dana has flag `in_conversation`, set by Priya. A person can have each flag at most once.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | The flagged person. |
| `flag_type` | Text with CHECK (`existing_customer`, `in_conversation`, `partner`, `competitor`, `qualified`, `handed_off_to_sales`), required | Which flag. Indexed. |
| `set_by` | UUID, optional, foreign key to `users.id` (SET NULL) | User who set it. |
| `set_at` | DateTime (timezone), required | When it was set. |

## 21. IndustryMapping

**Model Overview:** A lookup that turns a source's industry name into the standard industry.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `IndustryMapping`, table `industry_mappings`).

**Purpose:** Different sources name industries differently; this table standardizes them during import (D-076). Empty until M2 seeds it. Example: source name `information technology & services` maps to standard `Software`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `source_name` | String(255), required, unique | Industry text as found in the source, lowercased and trimmed (CHECK). |
| `standard_industry` | String(255), required | The standard industry name to store. |
| `naics_sector` | String(16), optional | NAICS sector code for that industry. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 22. StateMapping

**Model Overview:** A lookup that turns a state name or abbreviation into the standard name.

**File Location:** `BD_BACKEND/app/leads/models.py` (class `StateMapping`, table `state_mappings`).

**Purpose:** Standardizes state values during import (D-078), so `CA`, `Calif.` and `California` become one value. Empty until M2 seeds it. Example: country `United States`, source value `calif.`, standard name `California`, abbreviation `CA`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `country` | String(128), required | Country the state belongs to. Unique together with `source_value`. |
| `source_value` | String(128), required | State text as found in the source, lowercased and trimmed (CHECK). |
| `standard_name` | String(128), required | The standard state name to store. |
| `abbreviation` | String(16), optional | Short form, e.g. `CA`. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

---

# Imports module (`app/imports/models.py`)

These six tables back the Excel/CSV/Apollo import (M2). No service reads or writes them yet.

## 23. SourceProfile

**Model Overview:** A saved description of one kind of source file.

**File Location:** `BD_BACKEND/app/imports/models.py` (class `SourceProfile`, table `source_profiles`).

**Purpose:** Remembers default header-to-field mappings so the same kind of file is mapped the same way next time (D-049). Only admins edit profiles. Example: a profile "Apollo export" whose defaults map the header `Email` to the lead's email field. What was actually used for a given file is stored in `column_mappings`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `name` | String(255), required, unique | Profile name. |
| `layout` | String(64), required | Layout of the file. Free text because the three predefined layouts are not agreed yet; the import service validates it. |
| `mapping_defaults` | JSONB, required, default `{}` | Saved header-to-field defaults. Since M2-A2 the service reads it as `{"version": 1, "columns": {normalized header: target field key}, "formats": {target field key: {"decimal_separator", "date_format"}}}`; `{}` is valid (no defaults). The shape is checked in code (`imports.mapping.MappingDefaults`), not by the database; no column or migration changed. |
| `is_active` | Boolean, required, default `true` | `false` hides the profile from new imports. |
| `created_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Admin who created it. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 24. ImportFile

**Model Overview:** One uploaded CSV or XLSX file.

**File Location:** `BD_BACKEND/app/imports/models.py` (class `ImportFile`, table `import_files`; enum `ImportStatus`).

**Purpose:** Tracks each upload and where it is in the import. The file's bytes are not kept in PostgreSQL: they live in the file storage under `storage_key`, and the row keeps the SHA-256 and size. `sha256` is intentionally not unique: re-uploading the same content shows a warning and the user may import anyway (D-109). The 50,000-row and 20 MB limits (D-110) are checked by the import service, not the database. Example: `apollo-nov.csv`, status `processing`, 1,200 rows.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `sha256` | String(64), required | Lowercase hex SHA-256 of the file (64 characters, CHECK). Indexed for the duplicate-file warning. |
| `filename` | String(255), required | Original file name. |
| `uploaded_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Uploader; history stays if the user is deleted. Indexed. |
| `source_profile_id` | UUID, optional, foreign key to `source_profiles.id` (SET NULL) | Profile used for the file. Indexed. |
| `default_country` | String(128), optional | Country chosen for this import; leads with no location data fall back to it (D-078). |
| `worksheet` | String(255), optional | Sheet name for XLSX (one sheet per import, D-110); empty for CSV. |
| `status` | Text with CHECK (`uploaded`, `mapping`, `processing`, `completed`, `failed`), required, default `uploaded` | Lifecycle stage (`mapping` = headers being confirmed, D-049). |
| `row_count` | Integer, required, default `0` | Number of data rows; 0 or more. |
| `storage_key` | Text (max 512), optional, unique | Where the uploaded file's bytes are kept in the file storage (a server-generated key such as `3f2a…e9.csv`, never a user-supplied path). NULL for rows created before migration `0014`. Added by migration `0014` (M2-A1). |
| `size_bytes` | BigInteger, optional | Size of the stored file in bytes; 0 or more (`ck_import_files_size_bytes_nonnegative`). NULL together with `storage_key`. Added by migration `0014`. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 25. ColumnMapping

**Model Overview:** How one column of one file was mapped to a lead field.

**File Location:** `BD_BACKEND/app/imports/models.py` (class `ColumnMapping`, table `column_mappings`).

**Purpose:** Records the mapping actually used for a file (D-049). Example: column 3 with header `Work Email` was mapped to target field `email`; a column with no target is ignored. Position is stored too, because manual files can have no headers or repeated headers.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `import_file_id` | UUID, required, foreign key to `import_files.id` (CASCADE) | File the mapping belongs to. Unique together with `column_index`. |
| `column_index` | Integer, required | Zero-based column position; 0 or more. |
| `source_header` | String(512), optional | Header text from the file; may be empty for headerless files. |
| `target_field` | String(128), optional | Lead field the column maps to. Empty means the column is ignored. |
| `is_reassigned` | Boolean, required, default `false` | `true` when a user fixed or changed this mapping for the file (D-049). |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 26. RawRow

**Model Overview:** One uploaded row, kept exactly as received.

**File Location:** `BD_BACKEND/app/imports/models.py` (class `RawRow`, table `raw_rows`).

**Purpose:** The permanent untouched original of every imported row (D-099, D-008). A database trigger (migration 0007) rejects any UPDATE that changes the original columns; only `person_id`, `outcome` and `reason_code` may change (the last two were added by migration 0016, M2-A5, and record what the import did with the row). Rows are removed only by erase-person. It has no `updated_at` because nothing about the original may change. Example: row 5 of `apollo-nov.csv` with `{"Email": "Dana@Acme.com", ...}`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `import_file_id` | UUID, required, foreign key to `import_files.id` (RESTRICT) | File the row came from. A file with stored rows cannot be deleted. Unique together with `row_number`. |
| `row_number` | Integer, required | One-based row number in the sheet; at least 1. |
| `original_values` | JSONB, required | Header (or column position) to cell value, exactly as received. |
| `email_normalized` | String(320), optional | Lowercased, trimmed email found in the row. Lets erase-person find rows never linked to a person (such as quarantined ones, D-099). Indexed. |
| `person_id` | UUID, optional, foreign key to `people.id` (SET NULL) | The lead this row created or updated; may change on release or merge. Indexed. |
| `outcome` | String(18), optional, CHECK `ck_raw_rows_outcome_valid` | What the import did with the row: `imported`, `updated`, `unchanged`, `quarantined`, `possible_duplicate` or `rejected`. Set by the pipeline right after `ingest_row` (migration 0016). NULL for rows stored before that migration; the report's failed-rows download lists only `rejected` and `quarantined` rows. Outside the immutability guard. |
| `reason_code` | String(64), optional | Why a row was `rejected` or `quarantined` (for example `personal_email_only`, or `ingest_error` when `ingest_row` raised). NULL for every other outcome. Outside the immutability guard. |
| `created_at` | DateTime (timezone), required | When the row was stored. |

## 27. ImportReport

**Model Overview:** The totals for one import (one report per file).

**File Location:** `BD_BACKEND/app/imports/models.py` (class `ImportReport`, table `import_reports`).

**Purpose:** Shows what an import did: the seven totals of D-050 and why rows failed. All counts are 0 or more (CHECK). Example: received 1,000, imported 900, updated 50, quarantined 40, rejected 10, with `failure_reasons` `{"personal_email_only": 40}`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `import_file_id` | UUID, required, unique, foreign key to `import_files.id` (CASCADE) | The file the report is for (one report per file). |
| `received` | Integer, required, default `0` | Rows received. |
| `imported` | Integer, required, default `0` | New leads created. |
| `updated` | Integer, required, default `0` | Existing leads updated. |
| `unchanged` | Integer, required, default `0` | Rows that matched a lead with no changes. |
| `duplicates_found` | Integer, required, default `0` | Possible duplicate pairs flagged. |
| `quarantined` | Integer, required, default `0` | Rows sent to quarantine. |
| `rejected` | Integer, required, default `0` | Rows rejected. |
| `failure_reasons` | JSONB, required, default `{}` | Reason code to number of rows, e.g. `{"personal_email_only": 12}`. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 28. ImportChange

**Model Overview:** What one import changed on one updated lead.

**File Location:** `BD_BACKEND/app/imports/models.py` (class `ImportChange`, table `import_changes`).

**Purpose:** A transient summary so the report can show old and new values (D-050). It is not a permanent per-lead history (D-008). Because it holds personal values it is deleted with the person. No cleanup job exists yet; the retention period is still unresolved. Example: for Dana, `[{"field": "title", "old": "Director", "new": "VP Sales"}]`. One row per (report, person).

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `import_report_id` | UUID, required, foreign key to `import_reports.id` (CASCADE) | The report this change belongs to. Unique together with `person_id`. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | The lead that was updated. Indexed. |
| `changes` | JSONB, required | A list of `{"field": ..., "old": ..., "new": ...}` objects (`leads.contracts.FieldChange`; shape agreed in M2-0, comment-only change, no migration). |
| `created_at` | DateTime (timezone), required | When the change was recorded. |

---

# Compliance module (`app/compliance/models.py`)

Added by migration 0008 (task A5). Tables only: the eligibility service, opt-out screens, erase-person and the real-sending gate that use them are planned (M3, M8).

## 29. OptOut

**Model Overview:** One "do not contact" event for an email address.

**File Location:** `BD_BACKEND/app/compliance/models.py` (class `OptOut`, table `opt_outs`).

**Purpose:** The only enforced suppression (D-066). It is stored per email address and deliberately has no link to `people`, so it still works after erase-person (D-099) and for addresses that have no lead yet. Removing an opt-out does not delete the row: it sets `removed_at` with a reason (admin only). The same address can then opt out again as a new row, so the history stays. A partial unique index allows only one active row (`removed_at` empty) per address. Example: `dana@acme.com`, source `reply`, reason "Asked to stop in reply".

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `email_normalized` | String(320), required | Lowercase address (CHECK). Indexed; unique among active rows only. |
| `source` | Text, required, one of `manual`, `imported`, `reply` | Where the opt-out came from (`OptOutSource`). |
| `reason` | Text, optional | Why; imported opt-out lists may not have one. |
| `created_by` | UUID, optional, foreign key to `users.id` (SET NULL) | User who recorded it. Indexed. |
| `created_at` | DateTime (timezone), required | When it was recorded. |
| `removed_at` | DateTime (timezone), optional | When the opt-out was removed; empty while active. |
| `removed_by` | UUID, optional, foreign key to `users.id` (SET NULL) | User who removed it. Only allowed when `removed_at` is set. Indexed. |
| `removal_reason` | Text, optional | Required when `removed_at` is set; empty otherwise (CHECK). |

## 30. ComplianceGateStatus

**Model Overview:** The one row that says whether real sending is switched on.

**File Location:** `BD_BACKEND/app/compliance/models.py` (class `ComplianceGateStatus`, table `compliance_gate_status`).

**Purpose:** Real sending stays off until an admin passes the checklist (D-081); until then email goes only to the test-recipient list. There is exactly one row: migration 0008 creates it with real sending off, and a unique `singleton` flag (forced true by a CHECK) makes a second row impossible. Activation history lives in the audit log. A kill switch is not here yet (planned, M8). Example: `real_sending_enabled = false` today.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `singleton` | Boolean, required, default `true` | Always true and unique, so the table can hold only one row. |
| `real_sending_enabled` | Boolean, required, default `false` | Whether real sending is on. True exactly when `enabled_at` is set (CHECK). |
| `enabled_at` | DateTime (timezone), optional | When real sending was switched on. |
| `enabled_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Admin who switched it on. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 31. ComplianceChecklistItem

**Model Overview:** One of the four conditions that must pass before real sending.

**File Location:** `BD_BACKEND/app/compliance/models.py` (class `ComplianceChecklistItem`, table `compliance_checklist_items`).

**Purpose:** The D-081 checklist: Microsoft 365 sending connected, a tested unsubscribe option, saved footer wording, saved postal address. The four keys are fixed (CHECK, `ChecklistItemKey`) and seeded as "not passed" by migration 0008, so an item cannot be removed to weaken the gate. Example: `footer_saved`, passed by an admin on 2026-12-01 with the note "Footer v1".

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `item_key` | Text, required, unique, one of `m365_connected`, `unsubscribe_tested`, `footer_saved`, `postal_address_saved` | Which condition this row is. |
| `is_passed` | Boolean, required, default `false` | Whether the condition passed. True exactly when `passed_at` is set (CHECK). |
| `passed_at` | DateTime (timezone), optional | When it was marked passed. |
| `passed_by` | UUID, optional, foreign key to `users.id` (SET NULL) | User who marked it. Indexed. |
| `note` | Text, optional | Free note, for example what was tested. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 32. ErasureRecord

**Model Overview:** Proof that a person was erased, with no personal data in it.

**File Location:** `BD_BACKEND/app/compliance/models.py` (class `ErasureRecord`, table `erasure_records`).

**Purpose:** Erase-person (D-099) removes the person's data everywhere but keeps their address in `opt_outs`. This row records that it happened. It has no foreign key to `people` because the person no longer exists, and it copies no name or address. Example: an admin erased person `7c1e...`, removing 2 raw rows and 1 stored email: `{"raw_rows": 2, "emails": 1}`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `former_person_id` | UUID, required | Id the person had (plain value, no foreign key). Indexed. |
| `erased_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Admin who ran the erasure. Indexed. |
| `erased_at` | DateTime (timezone), required | When the erasure ran. |
| `reason` | Text, required | Why the person was erased. |
| `removed_counts` | JSONB, required, default `{}` | Area name to number of records removed, e.g. `{"raw_rows": 2}`. |

## 33. VoiceSetting

**Model Overview:** The one global writing voice the AI drafts in.

**File Location:** `BD_BACKEND/app/content/models.py` (class `VoiceSetting`, table `voice_settings`; migration 0009).

**Purpose:** Holds the company description, the differentiator, the tone and the banned words every draft must respect (D-085). Only one row can exist: `singleton` is forced true and unique. Empty until M4 seeds the defaults (tone "clear, practical, peer-to-peer"). Example: banned words `["synergy", "guarantee"]`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `singleton` | Boolean, required, default `true`, CHECK true, unique | Makes a second voice row impossible. |
| `company_description` | Text, required, default `''` | What Alphaleo is, in the admin's words. |
| `differentiator` | Text, required, default `''` | What sets Alphaleo apart. |
| `tone` | Text, required, default `''` | How the emails should sound. |
| `banned_words` | Text array, required, default `{}` | Words the AI must never use. |
| `updated_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Admin who last edited it. Indexed. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 34. SizeProfile

**Model Overview:** Writing guidance for one company-size band.

**File Location:** `BD_BACKEND/app/content/models.py` (class `SizeProfile`, table `size_profiles`; migration 0009).

**Purpose:** The AI combines the profile that matches a lead's employee count with the industry profile (D-085). One row per band, unique by `key`. Defaults are seeded by M4. Example: `mid_market`, 201 to 1,000 employees, tone "practical, ROI-focused".

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `key` | Text, required, unique, one of `smb`, `mid_market`, `enterprise` | Which band (CHECK, `SizeProfileKey`). |
| `name` | Text (100), required | Display name, e.g. "Mid-market". |
| `min_employees` | Integer, required, at least 0 | Lowest employee count the band covers. |
| `max_employees` | Integer, optional, at least `min_employees` | Highest count covered; empty means "and above". |
| `pain_points` | Text, required, default `''` | Typical problems of this band. |
| `offerings` | Text, required, default `''` | Offering(s) to lead with (D-035). |
| `tone` | Text, required, default `''` | Tone and formality. |
| `avoid` | Text, required, default `''` | Things the AI should avoid. |
| `example_phrases` | Text, required, default `''` | Optional phrases to imitate. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 35. IndustryProfile

**Model Overview:** Writing guidance for one industry, or the General fallback.

**File Location:** `BD_BACKEND/app/content/models.py` (class `IndustryProfile`, table `industry_profiles`; migration 0009).

**Purpose:** Industry counterpart of the size profile (D-085). One row per industry, unique by `key`; the knowledge items a profile may draw on are linked through `industry_profile_items`. Example: `healthcare`, pain points "patient data across disconnected systems".

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `key` | Text, required, unique, one of `manufacturing`, `real_estate`, `retail`, `hospitality`, `healthcare`, `it_services`, `general` | Which industry (CHECK, `IndustryProfileKey`). |
| `name` | Text (100), required | Display name. |
| `pain_points`, `offerings`, `tone`, `avoid`, `example_phrases` | Text, required, default `''` | Same guidance fields as `size_profiles`. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 36. KnowledgeItem

**Model Overview:** One knowledge-base entry the AI may be given.

**File Location:** `BD_BACKEND/app/content/models.py` (class `KnowledgeItem`, table `knowledge_items`; migration 0009, plus the two failure columns from migration 0017).

**Purpose:** The MVP holds solution descriptions of the four offerings; case studies follow once approved (D-088). Only `approved` items reach the AI. `content_hash` changes when the body changes, which is how a stale embedding is spotted. Editing an approved item returns it to `draft` and deletes its embedding (M4-A1). The two `embedding_*` columns record that the embedding job gave up, so the screen can show "failed". Example: type `solution`, title "Salesforce implementation", status `approved`, size tags `["smb", "mid_market"]`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `type` | Text, required, one of `solution`, `case_study` | Kind of item (CHECK, `KnowledgeItemType`). |
| `title` | Text (255), required | Short title. |
| `body` | Text, required | The text given to the AI. |
| `status` | Text, required, default `draft`, one of `draft`, `approved`, `retired` | Lifecycle (CHECK, `KnowledgeItemStatus`). Approved needs `approved_at`; retired needs `retired_at`; draft and approved are never retired (CHECK). Indexed. |
| `content_hash` | Text (64), required | SHA-256 of the body, set by the knowledge service. |
| `size_tags` | Text array, required, default `{}` | Size bands the item suits. GIN index. |
| `industry_tags` | Text array, required, default `{}` | Industries the item suits. GIN index. |
| `created_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Author. Indexed. |
| `approved_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Approver. Indexed. |
| `approved_at` | DateTime (timezone), optional | When it was approved (kept after retirement as history). |
| `retired_at` | DateTime (timezone), optional | When it was retired. |
| `embedding_failed_at` | DateTime (timezone), optional | When the embedding job gave up on this item (migration 0017). NULL means no failure; cleared by an edit, an approval or a later successful embedding. |
| `embedding_error_class` | Text (100), optional | Exception class name of that failure, for example `AiUnavailableError`. Never a message or any item text (migration 0017). |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 37. KnowledgeEmbedding

**Model Overview:** The pgvector vector for one knowledge item.

**File Location:** `BD_BACKEND/app/content/models.py` (class `KnowledgeEmbedding`, table `knowledge_embeddings`; migration 0009).

**Purpose:** Lets drafting rank approved items by similarity. At most one per item. The model name, dimension and body hash stored with the vector make a model change or an edited item detectable, so the item is re-embedded. There is no vector index: exact search is enough at MVP volume. Example: 768 numbers from the configured embedding model for the "Salesforce implementation" item.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `knowledge_item_id` | UUID, required, unique, foreign key to `knowledge_items.id` (CASCADE) | The item this vector belongs to. |
| `embedding` | `vector(768)`, required | The vector. A different length is rejected. |
| `model_name` | Text (100), required | Embedding model that produced it, for example `BAAI/bge-base-en-v1.5` (the local model since T-605; older rows say `gemini-embedding-001`, count as stale and are re-embedded by `python -m app.content.reembed_all`). |
| `dimension` | Integer, required, CHECK = 768 | Recorded vector size. |
| `content_hash` | Text (64), required | Item body hash at embedding time; compared with `knowledge_items.content_hash`. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 38. IndustryProfileItem

**Model Overview:** Link between an industry profile and a knowledge item it may draw on.

**File Location:** `BD_BACKEND/app/content/models.py` (class `IndustryProfileItem`, table `industry_profile_items`; migration 0009).

**Purpose:** The many-to-many link from Q-CONTENT-08: which approved items an industry profile may use. Example: the "Healthcare" profile linked to "Data integration solution".

| Field Name | Type | Description |
|---|---|---|
| `industry_profile_id` | UUID, part of primary key, foreign key to `industry_profiles.id` (CASCADE) | The profile. |
| `knowledge_item_id` | UUID, part of primary key, foreign key to `knowledge_items.id` (CASCADE) | The item. Indexed. |

## 39. EmailStructure

**Model Overview:** The layout and word limits of one email in the sequence.

**File Location:** `BD_BACKEND/app/content/models.py` (class `EmailStructure`, table `email_structures`; migration 0009).

**Purpose:** The hybrid structure of D-084: one per email step, made of ordered sections (see `structure_sections`). Admins edit it (D-112). Example: `first_email`, 80 to 120 words.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `step` | Text, required, unique, one of `first_email`, `follow_up_1`, `follow_up_2` | Which email (CHECK, `EmailStructureStep`). |
| `name` | Text (100), required | Display name. |
| `min_words` | Integer, optional, above 0 and at most `max_words` | Minimum length; empty for follow-ups. |
| `max_words` | Integer, required, above 0 | Maximum length. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 40. StructureSection

**Model Overview:** One section of an email structure.

**File Location:** `BD_BACKEND/app/content/models.py` (class `StructureSection`, table `structure_sections`; migration 0009, data-only default instruction update in migration 0025 with no schema changes).

**Purpose:** Fixed sections (greeting, call to action, signature, footer) are inserted by the app; AI sections are written by the model from `content` as the instruction (D-084, D-112). `(structure_id, position)` is unique but deferred, so an admin can swap two positions in one transaction. Example: position 2, kind `ai`, name "Opening", max 300 characters.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `structure_id` | UUID, required, foreign key to `email_structures.id` (CASCADE) | Owning structure. |
| `position` | Integer, required, at least 1 | Order in the email; unique per structure (deferred). |
| `kind` | Text, required, one of `fixed`, `ai` | Who writes it (CHECK, `SectionKind`). |
| `name` | Text (100), required | Section name, e.g. "Greeting". |
| `content` | Text, required, default `''` | Exact text (fixed) or writing instruction (AI). |
| `max_chars` | Integer, optional, above 0 | Character limit. |
| `is_optional` | Boolean, required, default `false` | Left out when nothing approved fits (the proof point). |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 41. ConfigVersion

**Model Overview:** A saved snapshot of a voice, profile, structure or the company details.

**File Location:** `BD_BACKEND/app/content/models.py` (class `ConfigVersion`, table `config_versions`; migration 0009; migration 0044 (renumbered from 0042) added the `company_profile` type to the CHECK).

**Purpose:** Written on every admin edit so history can be viewed and defaults restored (D-112). `config_id` has no foreign key because it points at one of several tables, chosen by `config_type` (for `company_profile` it is the fixed id `COMPANY_PROFILE_ID`, because the values are rows of the `settings` table). Example: `voice`, version 3, snapshot `{"tone": "clear, practical, peer-to-peer"}`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `config_type` | Text, required, one of `voice`, `size_profile`, `industry_profile`, `email_structure`, `company_profile` | Which table `config_id` refers to (CHECK, `ConfigType`; `company_profile` added in migration 0044). |
| `config_id` | UUID, required | Id of the voice, profile or structure, or the fixed company-details id (no foreign key). |
| `version_number` | Integer, required, at least 1 | 1 for the first snapshot, then +1 per edit. Unique with `config_type` and `config_id`. |
| `snapshot` | JSONB, required | The configuration's values at that time. |
| `created_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Admin who saved it. Indexed. |
| `created_at` | DateTime (timezone), required | When it was saved (application clock). |

# Campaigns module (`app/campaigns/models.py`)

## 42. Campaign

**Model Overview:** One outreach campaign created by a rep.

**File Location:** `BD_BACKEND/app/campaigns/models.py` (class `Campaign`, table `campaigns`; migration 0010).

**Purpose:** Holds who owns the campaign, which mailbox sends it, a snapshot of the sequence timing and the rep's target end date. Example: "Q1 manufacturing outreach", owner a rep, status `draft`, follow-ups on business days 3 and 7 (D-082).

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `name` | Text (255), required | Campaign name. |
| `owner_id` | UUID, required, foreign key to `users.id` (RESTRICT) | The rep who owns it; only the owner edits it. Indexed. |
| `mailbox_id` | UUID, optional, foreign key to `mailboxes.id` (SET NULL) | The sending mailbox (D-002, D-013); the foreign key was added by migration 0011. Indexed. |
| `sequence_config` | JSONB, required | Snapshot of the sequence timing at creation (D-082), so later admin changes do not alter a running campaign. |
| `target_completion_date` | Date, optional | The rep's wanted end date; the completion estimate warns when it cannot be met (D-083). |
| `status` | Text(20), required, default `draft`, one of `draft`, `generating`, `awaiting_review` (shown as "In review"), `waiting_for_approval` (migration 0026, T-224: at least one lead's request is open; shown as "Waiting for Approval"), `approved` (no lead waiting, at least one approved), `running`, `paused`, `completed`, `cancelled` | Lifecycle (CHECK, `CampaignStatus`). The value list is an assumption; pausing needs an explicit resume (D-015). Indexed. |
| `drafts_approved_at` | DateTime (timezone), optional | DEPRECATED since migration 0026 (T-224): approval is per lead now (`email_sequences.status`). No longer read or written; a later contract migration drops it. Was the admin sign-off of migration 0022. |
| `drafts_approved_by_id` | UUID, optional, foreign key to `users.id` (SET NULL) | DEPRECATED with `drafts_approved_at` (T-224); unused. |
| `approval_requested_at` | DateTime (timezone), optional | DEPRECATED since migration 0026 (T-224): the request lives on each lead (`email_sequences.approval_requested_at`). Unused. |
| `approval_feedback` | Text, optional | DEPRECATED since migration 0026 (T-224): feedback lives on each lead (`email_sequences.approval_feedback`). Unused. |
| `scheduled_start_at` | DateTime (timezone), optional (migration 0032) | The 15-minute start slot the rep picked on Start or Resume, stored in UTC; empty means "start now". Resume without a chosen slot stores the next free one (T-689). Planning never queues the first email before it (`outreach/start_slots.py`). Example: the rep starts at 11:30 India time, so this holds 06:00 UTC and the first email is planned for 11:30:00. |
| `custom_settings_json` | JSONB, optional (migration 0033) | The rep's custom sending settings for this campaign, as a full snapshot under the keys `max_per_day`, `max_per_hour`, `max_people_per_company_per_day`, `send_window_start`, `send_window_end` and `sequence_day_gaps`. Empty means the global settings. It only takes effect once `setting_override_status` is `approved`. Example: `{"max_per_day": 12, "sequence_day_gaps": "0,2,5", ...}`. |
| `setting_override_status` | Text, optional, one of `pending_approval`, `approved`, `rejected` (migration 0033) | Admin approval state of the override; empty means no override. A CHECK keeps it empty exactly when `custom_settings_json` is empty. While `pending_approval` or `rejected`, drafting continues but launching is blocked. |
| `setting_override_reason` | Text, optional (migration 0033) | The rep's note to the admin. Example: "Small batch, send slowly." |
| `setting_reviewed_by_id` | UUID, optional, foreign key to `users` (SET NULL) (migration 0033) | The admin who approved or rejected the override. |
| `setting_reviewed_at` | DateTime (timezone), optional (migration 0033) | When the admin decided. |
| `setting_review_note` | Text, optional (migration 0033) | The admin's note; required on a rejection. Example: "Hourly cap too low." |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 43. CampaignLead

**Model Overview:** A lead selected for a campaign, with its eligibility result.

**File Location:** `BD_BACKEND/app/campaigns/models.py` (class `CampaignLead`, table `campaign_leads`; migration 0010).

**Purpose:** Records who was picked and whether they may be contacted, so the builder can show counts such as "14 excluded (opted out)" (D-067). Example: Jane Doe, `excluded`, reason `opted_out`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `campaign_id` | UUID, required, foreign key to `campaigns.id` (CASCADE) | The campaign. Unique with `person_id`. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | The lead; erase-person removes this row (D-099). Indexed. |
| `eligibility_result` | Text, required, one of `eligible`, `excluded` | Result when the campaign was created (CHECK, `EligibilityResult`). |
| `exclusion_reason` | Text (64), optional, lowercase letters, digits and underscores | Why excluded, e.g. `opted_out` (D-065, D-066). Required when excluded and empty when eligible (CHECK). A format rule rather than a value list because the eligibility service is not built yet. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 44. EmailSequence

**Model Overview:** The three-email sequence drafted for one campaign lead.

**File Location:** `BD_BACKEND/app/campaigns/models.py` (class `EmailSequence`, table `email_sequences`; migration 0010, `guidance` and `knowledge_item_ids` added by migration 0018, `used_knowledge_item_ids` by migration 0048 (T-618), per-lead approval added by migration 0026, request note added by migration 0036).

**Purpose:** All three emails of a lead are drafted at campaign start and reviewed together (D-090); this row is the unit the rep approves or rejects. Example: status `needs_attention` after validation failed twice (Q-CONTENT-09).

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `campaign_lead_id` | UUID, required, unique, foreign key to `campaign_leads.id` (CASCADE) | The lead; at most one sequence each. |
| `status` | Text(20), required, default `generating`, one of `generating`, `ready`, `needs_attention`, `waiting_for_approval`, `approved`, `rejected` | Review state (CHECK, `SequenceStatus`). `waiting_for_approval` (migration 0026, T-224) means the rep asked the admin to approve this lead; `approved` is set only by the admin and is what the scheduler and sender require; `rejected` means the rep cancelled the lead. Indexed. |
| `approval_requested_at` | DateTime (timezone), optional (migration 0026) | When the rep asked the admin to approve this lead; set while the status is `waiting_for_approval`, cleared on approval, rejection or an edit. |
| `approval_request_scope` | Text, optional, CHECK in (`campaign`, `lead`) (migration 0031, T-235) | How the open request was made: `campaign` when the rep asked about the whole campaign at once, `lead` when one lead was asked about. Null while no request is open; cleared on approve, send back, cancel, an edit or a redraft. Example: a rep's "Request approval for all" sets `campaign` on every Ready lead, so the admin sees "Full campaign approval requested". Leads already waiting before 0031 were backfilled to `lead`. |
| `approval_request_note` | Text, optional, CHECK length at most 500 (`ck_email_sequences_approval_request_note_length`, migration 0036, T-247) | The rep's optional message to the admin, set with a per-lead "Request special approval" and shown to the admin as "Note from the rep". Stored trimmed; an empty note is stored as null. Cleared (null) whenever the request closes: approve, send back, cancel, an edit or a redraft. Never written to the audit log. Example: "Prospect asked for a custom price". |
| `approval_feedback` | Text, optional (migration 0026) | The admin's reason when this lead was sent back (shown to the rep as "Rejected"); cleared by the next request or approval. With the status it gives the API's per-lead `approval_state`: `approved`, `requested`, `changes_requested` or `not_requested`. |
| `guidance` | JSONB, optional (migration 0018) | Which writing guidance the engine applied, as `{"voice_tone": ..., "size_profile": ..., "industry_profile": ...}`; shown on the review screen (D-113). Null until the draft job has run, and for sequences created before 0017. |
| `knowledge_item_ids` | JSONB, optional (migration 0018) | List of the ids of the approved knowledge items SUPPLIED to the draft (at most three since T-618; an empty list when no item fitted the lead); an edited draft is re-checked against exactly these (check 5). Null until drafted. |
| `used_knowledge_item_ids` | JSONB, required, default `[]` (migration 0048, T-618) | The supplied items the model reports it actually used: always a subset of `knowledge_item_ids`, an empty list when none was used. The review response shows each with its title and source name. Example: `["6f1c..."]` when a case study backed the proof point. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 45. EmailDraft

**Model Overview:** One email (first email or a follow-up) of a sequence.

**File Location:** `BD_BACKEND/app/campaigns/models.py` (class `EmailDraft`, table `email_drafts`; migration 0010).

**Purpose:** Stores what the AI wrote per section, the assembled subject and body, the overall check outcome and the rep's edits. Reps edit only the AI-written parts (Q-CONTENT-11). The final HTML with footer is built at send time, not stored. Example: `follow_up_1`, `ai_sections` `{"opening": "Hello Jane"}`, status `warning`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `sequence_id` | UUID, required, foreign key to `email_sequences.id` (CASCADE) | The sequence. Unique with `step`. |
| `step` | Text, required, one of `first_email`, `follow_up_1`, `follow_up_2` | Which email (CHECK, reuses `EmailStructureStep` from content). |
| `ai_sections` | JSONB, required, default `{}` | AI-written text keyed by section name. |
| `subject` | Text (255), optional | Assembled subject; empty until drafted. |
| `body` | Text, optional | Assembled email text; empty until drafted. |
| `validation_status` | Text, required, default `pending`, one of `pending`, `passed`, `warning`, `failed` | Overall check outcome (CHECK, `DraftValidationStatus`). |
| `edit_history` | JSONB, required, default `[]` | The rep's edits; empty until the first edit. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 46. ValidationResult

**Model Overview:** The outcome of one automatic check on one draft.

**File Location:** `BD_BACKEND/app/campaigns/models.py` (class `ValidationResult`, table `validation_results`; migration 0010, `spans` added by 0027, `ignored_at` and `ignored_by_user_id` by 0028).

**Purpose:** Shows the rep which of the nine checks passed, warned or failed (Q-CONTENT-09). One current row per check; a re-check after an edit updates it. Example: `length_limits`, `warning`, "Subject is 64 characters".

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `draft_id` | UUID, required, foreign key to `email_drafts.id` (CASCADE) | The draft. Unique with `check_id`. |
| `check_id` | Text, required, one of `required_sections`, `length_limits`, `no_placeholders`, `lead_identity`, `supported_claims`, `offerings_and_banned_phrases`, `no_links_or_attachments`, `formatting`, `opt_out_and_eligibility` | Which of the nine checks (CHECK, `ValidatorCheck`). |
| `status` | Text, required, one of `passed`, `warning`, `failed` | Result (CHECK, `CheckStatus`). |
| `message` | Text, required, default empty | Explanation of a warning or failure. |
| `spans` | JSONB, required, default `[]` (migration 0027, T-343) | The exact text each finding flagged: a list of `{field, start, end, matched_text, severity}`. `field` is `subject` or `body`, `start`/`end` are character offsets into that text, `severity` is `hard_block` or `warning`. The review screen highlights these. Empty for a pass and for findings about the whole email (word count, eligibility). Example: `[{"field":"body","start":16,"end":25,"matched_text":"{fjkanda}","severity":"hard_block"}]`. |
| `ignored_at` | DateTime (timezone), optional (migration 0028, T-347) | Set when a rep or admin chose to ignore this failed or warning check in Draft Review; empty otherwise. An ignored check no longer blocks approval. Only a failed or warning check other than `required_sections` and `opt_out_and_eligibility` can be ignored. Cleared when the draft is edited or regenerated. |
| `ignored_by_user_id` | UUID, optional, foreign key to `users.id` (SET NULL) (migration 0028) | Who ignored it. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

# Outreach module (`app/outreach/models.py`)

## 47. Mailbox

**Model Overview:** A Microsoft 365 mailbox the app sends from.

**File Location:** `BD_BACKEND/app/outreach/models.py` (class `Mailbox`, table `mailboxes`; migration 0011; connection and approval columns and enum `MailboxConnectionStatus` added by migration 0041, M7-A0).

**M7 note:** the Microsoft connection state lives on this row so `outreach` (campaign selection, scheduler, send path) can read the Mailbox Approval Gate without importing `mail`. The encrypted refresh token is NOT here: it is in `mailbox_tokens` (section 64). The gate is only applied while `MAIL_PROVIDER=graph`; in mock mode every row stays `not_connected` and behaves as before. Example: Jane connects her Outlook as a rep, her mailbox becomes `pending_approval`, an admin approves it and it becomes `approved`.

**Purpose:** The sending identity. The admin picks it per campaign, defaulting to the rep's own (D-002, D-013). Daily and hourly send counts are derived from `outreach_messages`, not stored here. Identifiers only: no credentials. Example: `jane.rep@alphaleo.example`, owned by Jane.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `address` | Text (320), required, unique, must equal its lowercase form | The mailbox address (CHECK keeps letter case from dodging uniqueness). |
| `display_name` | Text (255), optional | Name shown as the sender. |
| `owner_id` | UUID, optional, foreign key to `users.id` (SET NULL) | The rep whose own mailbox it is; empty for a shared mailbox. Indexed. |
| `is_active` | Boolean, required, default true | Inactive mailboxes get no new sends but keep their history. |
| `connection_status` | Text (16), required, default `not_connected`, one of `not_connected`, `pending_approval`, `approved`, `rejected`, `revoked` | Mailbox Approval Gate state (CHECK `ck_mailboxes_connection_status_valid`, `MailboxConnectionStatus`, migration 0041). Only `approved` may send, and only while `MAIL_PROVIDER=graph`. Existing rows backfilled to `not_connected`. |
| `connected_at` | DateTime (timezone), optional | When the owner completed the Microsoft sign-in; empty while not connected. |
| `approved_by_id` | UUID, optional, foreign key to `users.id` (SET NULL) | The admin who approved, rejected or revoked. Kept empty if that user is removed; the audit log keeps the event. |
| `approved_at` | DateTime (timezone), optional | When that decision was made. |
| `status_note` | Text (500), optional | The reason the admin gave when rejecting or revoking, shown to the owner. |
| `microsoft_account_id` | Text (64), optional, unique | Microsoft's stable id of the signed-in account, so one Microsoft account maps to one mailbox (many rows may be empty). |
| `is_primary` | Boolean, required, default false (T-578, migration 0044) | The owner's chosen main mailbox: staff emails such as the approval-request email leave from it. At most one per owner (partial unique index `uq_mailboxes_owner_primary`); changed only by "Make primary" (rep or admin) and cleared on disconnect. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

A row is deleted, not just reset, when its owner disconnects it and no campaign, outreach message, mail thread or inbound message refers to it (T-685); otherwise it stays as `not_connected`.

## 48. OutreachMessage

**Model Overview:** One email in the send queue, waiting, being sent, or already sent.

**File Location:** `BD_BACKEND/app/outreach/models.py` (class `OutreachMessage`, table `outreach_messages`; migration 0011).

**Purpose:** The only outgoing queue. M5's scheduler claims due rows with `FOR UPDATE SKIP LOCKED`; the unique idempotency key stops a duplicate send. Several CHECKs keep the status in step with its columns. Example: a `scheduled` follow-up for Jane, planned for business day 3, scheduled for 10:15 her time.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `draft_id` | UUID, required, unique, foreign key to `email_drafts.id` (CASCADE) | The approved draft this sends; one message per draft. |
| `campaign_id` | UUID, required, foreign key to `campaigns.id` (CASCADE) | The campaign. Indexed. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | The recipient; erase-person removes the row (D-099). Indexed. |
| `person_email_id` | UUID, required, foreign key to `person_emails.id` (CASCADE) | The exact address used. Indexed. |
| `mailbox_id` | UUID, required, foreign key to `mailboxes.id` (RESTRICT) | The sending mailbox; one with messages is deactivated, not deleted. Indexed with `scheduled_for`. |
| `thread_id` | UUID, optional, foreign key to `mail_threads.id` (SET NULL) | The mail thread (foreign key added by migration 0012). Indexed. |
| `status` | Text, required, default `planned`, one of `planned`, `scheduled`, `held`, `sending`, `sent`, `deferred`, `failed`, `cancelled` | Queue state (CHECK, `OutreachMessageStatus`). The value list is an assumption. |
| `planned_for` | DateTime (timezone), required | When the plan says it should go out (business-day spacing, D-082). |
| `scheduled_for` | DateTime (timezone), optional | The concrete slot after caps and the sending window (D-083). Required when status is `scheduled`, `sending` or `sent`. Partial index on scheduled rows for the due lookup. |
| `sent_at` | DateTime (timezone), optional | When it was sent; required when status is `sent`. |
| `defer_reason` | Text (64), optional, lowercase letters, digits and underscores | Why a send was pushed back; required when status is `deferred`. |
| `attempts` | Integer, required, default 0, at least 0 | Tries so far; above 0 when status is `failed`. |
| `next_retry_at` | DateTime (timezone), optional | Next retry (30 min, 4 h, 20 h, D-097). |
| `idempotency_key` | Text (128), required, unique | One key per message so a retry never sends twice. |
| `claimed_by` | Text (100), optional | Worker holding the row; set together with `claimed_at`. |
| `claimed_at` | DateTime (timezone), optional | When it was claimed; required when status is `sending`. |
| `graph_draft_id` | Text (255), optional | Microsoft Graph's id of the draft created before sending (migration 0041, M7). Saved and committed before the send so crash recovery can ask Microsoft what happened; empty for the mock sender. |
| `graph_message_id` | Text (255), optional | Graph's id of the message once sent (migration 0041, M7); empty for the mock sender. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 49. SendAttempt

**Model Overview:** One try to send a message.

**File Location:** `BD_BACKEND/app/outreach/models.py` (class `SendAttempt`, table `send_attempts`; migration 0011).

**Purpose:** Keeps the history behind the retry schedule (D-097). No message text or recipient data is stored. Example: attempt 2 of a message, error class `throttled`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `message_id` | UUID, required, foreign key to `outreach_messages.id` (CASCADE) | The message. Unique with `attempt_number`. |
| `attempt_number` | Integer, required, at least 1 | 1 for the first try, then +1. |
| `error_class` | Text (100), optional | Short failure class; empty on success. |
| `started_at` | DateTime (timezone), required | When the try began (application clock). |
| `finished_at` | DateTime (timezone), optional | When it ended; never before `started_at`. |

# Mail module (`app/mail/models.py`)

## 50. MailThread

**Model Overview:** One conversation with a lead: the sent emails and the replies that match them.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `MailThread`, table `mail_threads`; migration 0012).

**Purpose:** Groups outgoing messages and replies so a reply can be matched by conversation id, `In-Reply-To`/`References` headers or the custom match header (reply matching rule 13). Example: Jane's first email and her answer.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `person_id` | UUID, required, foreign key to `people.id` (CASCADE) | The lead; erase-person removes the thread (D-099). Indexed. |
| `campaign_id` | UUID, required, foreign key to `campaigns.id` (CASCADE) | The campaign. Indexed. |
| `mailbox_id` | UUID, required, foreign key to `mailboxes.id` (RESTRICT) | The mailbox the thread lives in. |
| `conversation_id` | Text (255), optional | Microsoft's conversation id; empty until Graph reports it and always empty in mock mode. Unique per mailbox (empty values never clash). |
| `internet_message_ids` | JSONB, required, default `[]` | The Message-ID values of the thread, used with the reply headers. |
| `match_token` | Text (64), required, unique | Value of the custom header on every sent email; the last-resort match. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 51. OutboxMessage

**Model Overview:** The mock sender's stored copy of an email.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `OutboxMessage`, table `outbox_messages`; migration 0012).

**Purpose:** Lets the Outbox viewer show exactly what would have been sent while only the mock sender is active. Example: the HTML and text of Jane's first email with its unsubscribe header.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `outreach_message_id` | UUID, required, unique, foreign key to `outreach_messages.id` (CASCADE) | The queue row; one copy each. |
| `to_address` | Text (320), required | Recipient address. |
| `subject` | Text (255), required | Subject line. |
| `body_html` | Text, required | Final HTML. |
| `body_text` | Text, required | Final plain text. |
| `headers` | JSONB, required, default `{}` | Headers the real send would carry (custom match header, unsubscribe mailto). |
| `attachments` | JSONB, required, default `[]` | Name, type, size and SHA-256 of each file the email carried (migration 0023, T-218); never the bytes. |
| `internet_message_id` | Text (255), required, unique | The generated Message-ID, so a simulated reply can point at it. |
| `created_at` | DateTime (timezone), required | When it was created (application clock). |

## 52. InboundMessage

**Model Overview:** A received email that matched a thread.

**Unsubscribe emails (T-676):** a new "Unsubscribe" email that matches no thread is stored here too, under the thread of the latest email the mailbox sent to that address, when all such emails belong to one lead.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `InboundMessage`, table `inbound_messages`; migration 0012).

**Purpose:** Stores matched replies only; unmatched mail is dropped without storing its body. An unsubscribe email outside any thread (D-080) opts the sender out directly, and since T-676 gets a row only when a sent email matches it. Replies are answered in Outlook (D-105). Example: Jane's "Sounds interesting".

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `thread_id` | UUID, required, foreign key to `mail_threads.id` (CASCADE) | The matched thread. Indexed. |
| `mailbox_id` | UUID, required, foreign key to `mailboxes.id` (RESTRICT) | The mailbox it arrived in. Unique with `internet_message_id`; indexed with `received_at`. |
| `internet_message_id` | Text (255), required | The sender's Message-ID; polling the same mail twice stores it once. |
| `in_reply_to` | Text (255), optional | The `In-Reply-To` header. |
| `received_at` | DateTime (timezone), required | When it arrived. |
| `from_address` | Text (320), required | Sender address. |
| `subject` | Text, required, default empty | Subject. |
| `body_text` | Text, required, default empty | Body shown on the reply screen. |
| `is_simulated` | Boolean, required, default false | True for a reply made with the mock "Simulate reply" screen. |
| `created_at` | DateTime (timezone), required | When it was created (application clock). |

## 53. DeltaCursor

**Model Overview:** The Microsoft Graph delta token of one mailbox.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `DeltaCursor`, table `delta_cursors`; migration 0012).

**Purpose:** Each poll reads only new mail; an expired or reset token triggers a safe full resync limited to the app's threads. Example: mailbox X, token `abc...`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `mailbox_id` | UUID, required, unique, foreign key to `mailboxes.id` (CASCADE) | The mailbox; one cursor each. |
| `delta_token` | Text, optional | Empty before the first poll. |
| `last_full_sync_at` | DateTime (timezone), optional | When the last full resync ran. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 54. ReplyClassification

**Model Overview:** The category of one reply and whether a rep has handled it.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `ReplyClassification`, table `reply_classifications`; migrations 0012 and 0052).

**Automatic opt-outs (T-676):** an unsubscribe found by the fixed rule is stored already handled, with `handled_at` set and `handled_by` empty, so it starts no SLA reminder. No column was added.

**Purpose:** Records the six agreed categories (D-030) plus `unclear` (confidence below the threshold) and `unclassified` (AI unavailable), both handled safely (D-094). Keyword rules run before the AI; a rep can relabel, or choose a result when marking the reply handled. Example: the AI said `interested`, the rep chose `not_now` with the note "asked for April": `category` is `not_now`, `ai_category` is `interested`, `handled_via` is `manual`. Erase-person removes the row, note included, through the cascade from the reply.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `inbound_message_id` | UUID, required, unique, foreign key to `inbound_messages.id` (CASCADE) | The reply. |
| `category` | Text, required, one of `interested`, `not_now`, `not_interested`, `out_of_office`, `wrong_person`, `unsubscribe`, `unclear`, `unclassified`, `other` | The current result (CHECK, `ReplyCategory`). Out-of-office does not stop the sequence (D-093). `other` is set only by a person and runs no action. |
| `method` | Text, required, one of `rule`, `ai`, `manual` | How it was decided (CHECK, `ClassificationMethod`). |
| `confidence` | Number (3, 2), optional, between 0 and 1 | Empty for rule and manual results. |
| `model_name` | Text (100), optional | The AI model used. |
| `ai_category` | Text, optional, same values as `category` (CHECK) | The AI or fixed-rule result, kept when a person first changes or confirms it. Empty otherwise. |
| `handled_via` | Text, optional, `ai` or `manual` (CHECK); only with `handled_at` (CHECK) | Whether the rep accepted the AI's result or chose one. Empty for replies handled before migration 0052. |
| `handled_note` | Text (200), optional | The rep's note, or the text for `other`. Plain text; never written to the audit log. |
| `handled_at` | DateTime (timezone), optional | When a rep marked it handled (D-105). |
| `handled_by` | UUID, optional, foreign key to `users.id` (SET NULL) | Who handled it; only with `handled_at` (CHECK). Indexed. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 55. BounceRecord

**Model Overview:** A bounce notice matched to the email that bounced.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `BounceRecord`, table `bounce_records`; migration 0012).

**Purpose:** A permanent bounce marks the address invalid at once; a temporary one is retried once the next business day (D-096). Example: `permanent` bounce for an unknown address.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `inbound_message_id` | UUID, required, unique, foreign key to `inbound_messages.id` (CASCADE) | The bounce notice. |
| `outreach_message_id` | UUID, optional, foreign key to `outreach_messages.id` (SET NULL) | The email that bounced. Indexed. |
| `person_email_id` | UUID, optional, foreign key to `person_emails.id` (SET NULL) | The address that bounced. Indexed. |
| `kind` | Text, required, one of `permanent`, `temporary` | Bounce type (CHECK, `BounceKind`). |
| `created_at` | DateTime (timezone), required | When it was created (application clock). |

# Notifications module (`app/notifications/models.py`)

## 56. Notification

**Model Overview:** One in-app alert for one user.

**File Location:** `BD_BACKEND/app/notifications/models.py` (class `Notification`, table `notifications`; migration 0013, alert types extended by later migrations, latest 0051).

**Purpose:** The bell: failed send, new reply, draft needs attention, SLA reminder. Alerts go to the sending rep and, if different, the lead owner (D-095), in-app and by email. Example: "Jane Doe replied", unread.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `user_id` | UUID, required, foreign key to `users.id` (CASCADE) | Who the alert is for. |
| `type` | Text, required, one of `failed_send`, `new_reply`, `draft_needs_attention`, `sla_reminder`, `approval_requested`, `override_requested`, `override_decided`, `changes_submitted`, `changes_decided`, `mailbox_pending_approval`, `mailbox_decided`, `mailbox_needs_reconnect`, `unmatched_unsubscribe`, `campaign_auto_paused` | Alert kind (`campaign_auto_paused` added by migration 0051, T-689: to the campaign owner when the runtime guard pauses it or a resume finds no free slot; `title` holds the campaign name, status, reason and the action needed) (`unmatched_unsubscribe` added by migration 0049, D-080: an "Unsubscribe" email from a sender matching no lead, sent to the mailbox owner, or the active admins for a shared mailbox; its `title` holds the sender address, `created_at` is when the email arrived, and `id` is derived from the recipient, mailbox and Message-ID so it is raised once) (the three `mailbox_*` kinds added by migration 0041, M7-A0: to admins when a rep connects a mailbox, to the owner when it is approved, rejected or revoked or needs reconnecting; the column was widened from 21 to 24 characters for them) (`changes_submitted` and `changes_decided` added by migration 0037, T-253) (CHECK, `NotificationType`; `approval_requested` added by migration 0025, T-222; the two override kinds by migration 0033, T-358: sent to admins when a rep requests custom sending settings, and to the rep when an admin decides). The list is an assumption. |
| `title` | Text (255), required | What the bell shows. |
| `link` | Text (512), optional | Where the bell takes the user. |
| `campaign_id` | UUID, optional, foreign key to `campaigns.id` (SET NULL) | What the alert is about. Indexed. |
| `outreach_message_id` | UUID, optional, foreign key to `outreach_messages.id` (SET NULL) | The queue row (failed send). Indexed. |
| `inbound_message_id` | UUID, optional, foreign key to `inbound_messages.id` (SET NULL) | The reply. Indexed. |
| `read_at` | DateTime (timezone), optional | Empty while unread; never before `created_at`. Partial index on unread rows per user. |
| `emailed_at` | DateTime (timezone), optional | When the email copy was handed to the mailer (D-017, D-095, M6-B2). Under the M6 mock mailer nothing is delivered; empty if not emailed or the mailer failed. |
| `created_at` | DateTime (timezone), required | When it was created (application clock). |

## 57. SlaReminder

**Model Overview:** The follow-up deadline of one reply and its hourly reminders.

**File Location:** `BD_BACKEND/app/notifications/models.py` (class `SlaReminder`, table `sla_reminders`; migration 0013).

**Purpose:** Same-business-day follow-up with hourly reminders until handled (D-032). How a late-day or weekend reply sets `due_at` is `[UNRESOLVED]` and lives in the M6 service. Example: due 17:00 today, reminded 2 times.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `inbound_message_id` | UUID, required, unique, foreign key to `inbound_messages.id` (CASCADE) | The reply; one reminder record each. |
| `user_id` | UUID, required, foreign key to `users.id` (CASCADE) | The rep being reminded. Indexed. |
| `due_at` | DateTime (timezone), required | The follow-up deadline. Partial index on open reminders. |
| `last_reminded_at` | DateTime (timezone), optional | Last reminder; set exactly when `reminder_count` is above 0 (CHECK). |
| `reminder_count` | Integer, required, default 0, at least 0 | Reminders sent so far. |
| `handled_at` | DateTime (timezone), optional | Set when the rep marks the reply handled; reminders then stop. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

---

# Not built yet (no models to document)

These are not built yet. Most module packages exist only as header-only stubs in `app/<module>/models.py`, with no tables yet:

| Module | Planned tables (from the code comments and `CLAUDE.local.md`) |
|---|---|
| `app/compliance/` | `EligibilitySnapshot` (optional; skipped in task A5, planned for M3). The other four compliance tables are built, see section 29 onward. |
| (none) | Every module's M1 tables are now built: `content` (33 to 41), `campaigns` (42 to 46), `outreach` (47 to 49), `mail` (50 to 55) and `notifications` (56 to 57). |

## 58. CampaignAttachment

**Model Overview:** A file sent with the first email of every lead in a campaign.

**File Location:** `BD_BACKEND/app/campaigns/models.py` (class `CampaignAttachment`, table `campaign_attachments`; migration 0023).

**Purpose:** Lets a rep or admin attach documents (PDF, DOCX, XLSX, PPTX, PNG, JPG; 5 files, 10 MB in total) that go out with the first email only. The bytes live in file storage; this table keeps metadata. Adding or removing a file clears the admin sign-off on the campaign. Example: `overview.pdf`, 2 MB, not scanned.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `campaign_id` | UUID, required, foreign key to `campaigns.id` (CASCADE) | The campaign. Indexed. |
| `filename` | Text (120), required | The sanitised name the recipient sees. |
| `content_type` | Text (100), required | Validated type, for example `application/pdf`. |
| `size_bytes` | BigInt, required, greater than 0 | File size. |
| `sha256` | Text (64), required | Hash recorded at upload; the sender refuses a file whose bytes no longer match. |
| `storage_key` | Text (80), required, unique | Random server-made key of the stored file (never the user's name). |
| `scan_status` | Text, required, default `not_scanned`, one of `not_scanned` | Malware-scan state. No scanner exists yet; a scanner is required before real sending (D-081). |
| `created_by_id` | UUID, optional, foreign key to `users.id` (SET NULL) | Who attached it. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 59. RepViewAccess

**Model Overview:** A read-only link letting one rep see another rep's work.

**File Location:** `BD_BACKEND/app/core/models.py` (class `RepViewAccess`, table `rep_view_access`; migration 0024).

**Purpose:** An admin grants rep A (`viewer_id`) the right to READ rep B's (`target_id`) campaigns, review queue, sequences and outbox. Editing, approving and sending stay owner-only. The link is one-way (B does not see A unless a second row exists). Example: viewer `rep2@...`, target `rep1@...`.

| Field Name | Type | Description |
|---|---|---|
| `viewer_id` | UUID, primary key (part 1), foreign key to `users.id` (CASCADE) | The rep who may look. |
| `target_id` | UUID, primary key (part 2), foreign key to `users.id` (CASCADE), indexed | The rep whose work may be looked at. |
| `created_at` | DateTime (timezone), required | When the admin granted it. |

A check constraint forbids `viewer_id = target_id`. The pair as primary key stops duplicates.

## 60. BouncedEmail

**Model Overview:** One email address that hard-bounced, remembered even after its lead is deleted.

**File Location:** `BD_BACKEND/app/compliance/models.py` (class `BouncedEmail`, table `bounced_emails`; migration 0035).

**Purpose:** A persistent hard-bounce suppression list. A permanent bounce (`app/mail/bounces.py`) and erase-person (for addresses flagged invalid) add the address here. Import ingest (`app/leads/ingest.py`) checks every row's work email against it before creating or updating anything and rejects a match with reason `previously_bounced` (shown as "previously bounced"), so a re-uploaded dump does not re-create the lead or trigger AI drafting. Like `opt_outs` it has no link to `people`, so deleting the lead keeps the record. It is not a consent record and is not an eligibility rule. Example: `john@example.com`, bounced 2026-12-01 from campaign `3f2a...`, reason "permanent bounce". Migration 0035 backfills it from addresses already flagged invalid.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `email_normalized` | String(320), required, unique | Trimmed, lowercase address (CHECK `= lower(btrim(...))`). |
| `bounced_at` | DateTime (timezone), required | When the bounce was recorded. The earliest one is kept. |
| `source_campaign_id` | UUID, optional, no foreign key | Campaign whose message bounced; plain id so the row outlives the campaign. |
| `bounce_reason` | Text, optional | Short note on where the entry came from. |
| `created_at` | DateTime (timezone), required | When the row was created. |

When any of these are added, add their sections here in the same task.

## 61. CampaignPauseSession

**Model Overview:** One pause of a campaign: why it was paused and what the admin decided about the changes made meanwhile.

**File Location:** `BD_BACKEND/app/campaigns/pause_models.py` (class `CampaignPauseSession`, table `campaign_pause_sessions`; migration 0037, T-253).

**Purpose:** Pausing needs a written reason. While the campaign stays paused, the rep's email edits and lead removals are recorded against this session (see `CampaignPauseChange`). The rep submits them with an overall note, then an admin approves or sends them back with feedback. A campaign has at most one live session (open, submitted or rejected). Example: reason "Wrong offer in the emails", note "Reworded step 2, removed one lead", status `submitted`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `campaign_id` | UUID, required, foreign key to `campaigns.id` (CASCADE) | The paused campaign. Indexed; a partial unique index allows one session in `open`, `submitted` or `rejected` per campaign. |
| `pause_reason` | Text, required | The mandatory reason typed when pausing (a campaign paused before migration 0037 gets a stock text when first edited). |
| `paused_by_id` | UUID, required, foreign key to `users.id` (RESTRICT) | Who paused. |
| `paused_at` | DateTime (timezone), required | When, from `core.clock.now()`. |
| `status` | Text (10), required, default `open`, one of `open`, `submitted`, `approved`, `rejected`, `no_changes` | Where the flow stands (CHECK, `PauseSessionStatus`). `no_changes` = resumed with nothing edited. |
| `overall_change_note` | Text, optional | The rep's summary, required when submitting. |
| `submitted_by_id` | UUID, optional, foreign key to `users.id` (SET NULL) | Who submitted. |
| `submitted_at` | DateTime (timezone), optional | When submitted. |
| `reviewed_by_id` | UUID, optional, foreign key to `users.id` (SET NULL) | The admin who decided. |
| `reviewed_at` | DateTime (timezone), optional | When decided. |
| `admin_feedback` | Text, optional | The admin's note; required on a rejection, optional on approval. |
| `closed_at` | DateTime (timezone), optional | When the session ended (approved or no changes). |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 62. CampaignPauseChange

**Model Overview:** One edited email or one removed lead of a pause, with the rep's reason.

**File Location:** `BD_BACKEND/app/campaigns/pause_models.py` (class `CampaignPauseChange`, table `campaign_pause_changes`; migration 0037, T-253).

**Purpose:** Lets the admin review only what changed. An email edit keeps the AI-section text from before the first edit of this pause (`baseline_json`) and the latest text (`current_json`), so the review shows the net difference; editing back to the original deletes the row. A lead removal keeps a frozen "Name, Company" label and the steps that were deleted, because the lead itself is gone. Example: step 2 `opening` changed, reason "Opening was off-brand".

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `session_id` | UUID, required, foreign key to `campaign_pause_sessions.id` (CASCADE) | The pause this belongs to. Indexed. |
| `kind` | Text (12), required, one of `email_edit`, `lead_removed` | What changed (CHECK, `PauseChangeKind`). |
| `draft_id` | UUID, optional, foreign key to `email_drafts.id` (SET NULL) | The edited email. Unique together with `session_id` (partial index) so one email has one row per pause. |
| `campaign_lead_id` | UUID, optional, no foreign key | The lead's campaign row; kept after the lead is deleted. |
| `person_id` | UUID, optional, no foreign key | The person; kept after deletion. |
| `lead_label` | Text (512), required | "Name, Company" frozen when the change was made. |
| `step` | Integer, optional | 1 to 3 for an email edit; empty for a removal. |
| `baseline_json` | JSONB, optional | AI-section texts before the first edit of this pause (email edits). |
| `current_json` | JSONB, optional | The same sections now. |
| `removed_steps` | JSONB, optional | Steps deleted with the lead, for example `[1, 2, 3]` (removals). |
| `change_reason` | Text, required | The mandatory reason for this edit or removal; a later edit replaces it. |
| `changed_by_id` | UUID, required, foreign key to `users.id` (RESTRICT) | Who made the change. |
| `status` | text, required, default `pending`, CHECK `pending` / `approved` / `rejected` (migration 0038, T-367) | The admin's decision on this item. A new edit of the item, or a resubmission of a rejected item, resets it to `pending`. |
| `admin_feedback` | text, optional (0038) | The admin's feedback; mandatory on a rejection, optional on approval. |
| `reviewed_by_id` | UUID, optional, foreign key to `users.id` (SET NULL) (0038) | The admin who decided this item. |
| `reviewed_at` | timestamp with time zone, optional (0038) | When it was decided. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 63. SystemEmail

**Model Overview:** The stored copy of an email the app sends to one of its own staff (today only the new-user invite).

**File Location:** `BD_BACKEND/app/mail/models.py` (class `SystemEmail`, table `system_emails`; enum `SystemEmailKind`; migration 0039, A7).

**Purpose:** Prospect emails keep their mock copy in `outbox_messages`, which is tied to a send-queue row and carries thread headers and an unsubscribe footer. Mail between the app and its own users has none of that, so it has its own table. Until Microsoft Graph is connected (M7) the mock InviteSender only records the email here; in M7 the Graph-backed InviteSender sends it and this row stays as the record. The body never contains the temporary password. Example: the invite sent to `newhire@example.com` from the creating admin's mailbox. The InviteSender that writes these rows is planned (A7 Step 3); the table is empty until then.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `kind` | Text (11), required, CHECK `user_invite` | What the email is for (`SystemEmailKind`). More kinds can be added by widening the CHECK. |
| `to_address` | Text (320), required | The staff member's email. |
| `from_address` | Text (320), required | The From address as sent, kept as text so the record survives a mailbox change. |
| `mailbox_id` | UUID, optional, foreign key to `mailboxes.id` (SET NULL) | The mailbox it was sent from (the admin's, or the system notification mailbox). |
| `subject` | Text (255), required | Subject line. |
| `body_html` | Text, required | HTML body, without the temporary password. |
| `body_text` | Text, required | Plain-text body, without the temporary password. |
| `internet_message_id` | Text (255), required, unique | The generated Message-ID. |
| `created_by_id` | UUID, optional, foreign key to `users.id` (SET NULL) | The admin who triggered it. |
| `created_at` | DateTime (timezone), required | When it was recorded (application clock). Indexed. |

## 64. MailboxToken

**Model Overview:** The encrypted Microsoft refresh token of one connected mailbox.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `MailboxToken`, table `mailbox_tokens`; migration 0041, M7-A0). Read and written only by `mail/token_store.py` (built, M7-A1). `key_version` is the `MAIL_TOKEN_ENCRYPTION_KEY_VERSION` in force when the row was written; the previous key is that number minus 1, and `reencrypt_all` moves old rows to the current version.

**Purpose:** Lets the worker get short-lived Microsoft access tokens without the user signing in again. The token is stored only encrypted, with a key from the environment (`MAIL_TOKEN_ENCRYPTION_KEY`, never in the database or Git), is never logged or returned by the API, and the row is deleted when the mailbox is disconnected or revoked. Access tokens are never stored. Example: Jane's connected mailbox has one row holding her encrypted refresh token.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `mailbox_id` | UUID, required, unique, foreign key to `mailboxes.id` (CASCADE) | The mailbox the token belongs to; one token each. |
| `encrypted_refresh_token` | Binary, required | The refresh token as ciphertext (Fernet). Never readable without the key. |
| `key_version` | Integer, required, default 1, at least 1 | Which encryption key wrote the value, so a key rotation can re-encrypt in place without users reconnecting. |
| `scope` | Text (512), required | The Microsoft scopes granted, space separated. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 65. OAuthState

**Model Overview:** One pending Microsoft sign-in: the single-use `state` and the PKCE verifier.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `OAuthState`, table `oauth_states`; migration 0041, M7-A0). Used by the connect flow (planned, M7-A2).

**Purpose:** Proves the Microsoft callback belongs to a sign-in this user started, in this session, once. Only a hash of the `state` is stored; the PKCE code verifier is stored encrypted. The row is marked used when the callback consumes it and expires after a short time. Example: Jane clicks "Connect Outlook"; a row is created; Microsoft sends her back with the state; the row is marked used.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `state_hash` | Text (64), required, unique | Hex SHA-256 of the state value sent to Microsoft; the raw value is never stored. |
| `user_id` | UUID, required, foreign key to `users.id` (CASCADE) | Who started the sign-in. Indexed. |
| `session_id` | UUID, required, foreign key to `sessions.id` (CASCADE) | The login session it is bound to; signing out discards it. |
| `encrypted_code_verifier` | Binary, required | The PKCE verifier as ciphertext. |
| `created_at` | DateTime (timezone), required | When it was created (application clock). |
| `expires_at` | DateTime (timezone), required, after `created_at` | After this time the sign-in is refused. Indexed for cleanup. |
| `used_at` | DateTime (timezone), optional | Set when the callback consumes it; a second use is refused. |

## 66. ApprovalEmailDelivery

**Model Overview:** One record that an approval-request email was already sent to one admin, so a retry never emails them twice.

**File Location:** `BD_BACKEND/app/notifications/models.py` (class `ApprovalEmailDelivery`, table `approval_email_deliveries`; migration 0043, T-577).

**Purpose:** When a rep asks for approval (a lead, the whole campaign, custom sending settings, or paused-campaign changes), the job `notifications.send_approval_email` emails every other active admin from the rep's own mailbox. The job can be retried by the worker, so each successful send is recorded here and the job skips any (request, admin) pair already stored. Example: request key `campaign_approval:<campaign id>:2026-12-17T09:00:00+00:00` and admin Ada; a retry finds the row and does not send again. A later request has a new key, so it is emailed again.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `request_key` | Text (255), required | Identifies one request: `<kind>:<campaign id>:<UTC time the rep asked>`. Unique together with `admin_id`. |
| `admin_id` | UUID, required, foreign key to `users.id` (CASCADE) | The admin who was emailed. Indexed. |
| `mailbox_id` | UUID, optional, foreign key to `mailboxes.id` (SET NULL) | The rep's mailbox the email left from. |
| `sent_at` | DateTime (timezone), required | When it was recorded (application clock). |

## 66. KnowledgeSource

**Model Overview:** One document, pasted text or company website an admin gave us as raw material for proof points (Stages 1 and 2 of the company knowledge RAG, T-607 and T-611).

**File Location:** `BD_BACKEND/app/content/models.py` (class `KnowledgeSource`, table `knowledge_sources`; migration 0046, extended by 0047 for websites).

**Purpose:** The start of the pipeline `source -> chunks -> candidates -> admin review -> knowledge item`. The upload or paste creates the row; the worker job `ai.process_knowledge_source` moves `status` forward (`uploaded` -> `extracting` -> `chunked` -> `ready`, or `failed` with a readable `error_message`). Candidate counts are not stored: they are counted from `knowledge_candidates`, so they cannot drift. A partial unique index stops the same content being stored twice while the first copy is not retired (the second add returns the existing source). Retiring a source frees its hash and retires its undecided candidates. Permanent delete (T-616, `DELETE /knowledge-sources/{id}`) removes the row and, through ON DELETE CASCADE, its chunks, candidates and pages in one transaction; it is refused while the status is `uploaded`, `extracting` or `chunked`. Rejection memory is lost for the deleted source's candidates (the same sentence can be proposed again if the material is added anew). Approved knowledge items have no link back to the source, so they stay valid; with the admin's choice they are deleted (embedding and profile links cascade) unless a campaign sequence cites them in `email_sequences.knowledge_item_ids`, in which case they are retired. No migration was needed. Example: a 2 MB PDF "Case studies.pdf", status `ready`, 14 chunks, note "Reached the limit of 60 AI calls: 40 of 52 promising parts were analysed."

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `source_type` | Text, required, one of `document`, `text`, `website` | Uploaded file, pasted text or a crawled website (CHECK `ck_knowledge_sources_type_valid`, `KnowledgeSourceType`; `website` added by migration 0047, T-611). |
| `name` | Text (255), required | File name, the label given to the pasted text, or the host of a website. Display only; never part of a storage path. |
| `content_hash` | Text (64), required | SHA-256 of the file bytes (document), of the cleaned pasted text, or of the normalised start URL (website, so the same start URL is not added twice). Unique among sources with `retired_at` empty (partial unique index `uq_knowledge_sources_active_content_hash`). |
| `size_bytes` | Integer, required, at least 0 | Size of the file or the text in bytes (limit `KNOWLEDGE_UPLOAD_MAX_BYTES`, default 10 MB); 0 for a website. |
| `start_url` | Text, optional | Websites only (migration 0047, T-611): the normalised address the crawl starts from, for example `https://alphaleo.tech/`. Empty for documents and text. |
| `storage_key` | Text (64), optional | Server-made key of the stored file under `UPLOAD_DIR/knowledge`; empty for pasted text and after retiring. |
| `text_body` | Text, optional | The pasted text itself; empty for documents. |
| `status` | Text, required, default `uploaded`, one of `uploaded`, `extracting`, `chunked`, `ready`, `failed` | Pipeline stage (CHECK, `KnowledgeSourceStatus`). |
| `error_message` | Text, optional | Readable reason for a failure, for example "no text layer, OCR not supported". Fixed wording; never document text. |
| `note` | Text, optional | Readable note when a cap cut the work short (too many chunks, pages or AI calls), or progress text while a crawl runs ("Fetched 23 of up to 100 pages."), or a flag that pages vanished after a re-sync. |
| `chunk_count` | Integer, required, default 0, at least 0 | Number of chunks stored (a re-sync adds the chunks of changed pages to the earlier ones). |
| `created_by` | UUID, optional, foreign key to `users.id` (SET NULL) | The admin who added it. Indexed. |
| `retired_at` | DateTime (timezone), optional | When it was retired (final). |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 67. KnowledgeChunk

**Model Overview:** One piece of a source's text, stored redacted. Raw material only.

**File Location:** `BD_BACKEND/app/content/models.py` (class `KnowledgeChunk`, table `knowledge_chunks`; migration 0046, `page_id` added by 0047).

**Purpose:** The AI reads a source chunk by chunk (about 600 to 900 characters, at most 1,200, with about 100 characters of overlap; the section heading is repeated at the top). Chunks are never embedded and never sent to the email writer; they exist so the AI can be run on them and so the admin sees the source text next to each candidate. Emails, phone numbers and LinkedIn URLs are replaced before the chunk is saved, and `had_contact_details` records that. Deleted with their source. Example: location "Results - page 3", `proof_worthy` true.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `source_id` | UUID, required, foreign key to `knowledge_sources.id` (CASCADE) | The source. Part of the unique key below. |
| `page_id` | UUID, optional, foreign key to `knowledge_source_pages.id` (SET NULL), indexed | Websites only (migration 0047, T-611): the page this chunk was read from. It is emptied when the page changes and the chunk is kept (it still carries approved or rejected proof points). Empty for documents and text. |
| `chunk_index` | Integer, required | Position in the source, from 0 (a re-sync continues after the highest number). Unique together with `source_id` (`uq_knowledge_chunks_source_index`). |
| `text` | Text, required | The chunk text, already redacted. |
| `location` | Text (255), optional | Nearest heading and/or "page N"; for a website the heading plus the page URL. Display only. |
| `content_hash` | Text (64), required | SHA-256 of the stored text. |
| `had_contact_details` | Boolean, required, default false | True when redaction removed an email, phone or LinkedIn URL from this chunk. |
| `proof_worthy` | Boolean, required, default false | The rule-based pre-filter's verdict (numbers, results, clients, certifications, awards; not boilerplate; long enough). Only these chunks are sent to the AI. T-623: it is also the saved progress of the AI step: a chunk whose analysis found nothing (or only repeats), or that the AI-call cap left out, is set to false, so a repeat run does not analyse it again; a promising chunk with no candidate is still waiting. |
| `created_at` | DateTime (timezone), required | When the chunk was stored. |

## 68. KnowledgeCandidate

**Model Overview:** One proof point the AI proposed from a chunk, with its filter result and the admin's decision.

**File Location:** `BD_BACKEND/app/content/models.py` (class `KnowledgeCandidate`, table `knowledge_candidates`; migration 0046).

**Purpose:** The AI only proposes; an admin decides once. `verdict` is the automatic filters' result (`pending` = survived and is shown, `auto_rejected` = hidden with an `auto_reason`; an admin can rescue it). `review_state` is the admin's decision (`pending`, `approved`, `rejected`, or `retired` when the source was retired before a decision). Approving creates an approved `knowledge_items` row of type `case_study` (the existing type, so no CHECK change) and stores its id here; only approved and embedded items reach the email writer. `content_hash` (hash of the normalised text as the AI wrote it) never changes, even when the admin edits `text`: it is the rejection memory, so a rejected, approved or still-waiting proof point is never created again from re-imported material. Example: text "Acme Test Co cut manual reporting time by 40% for 1,200 users.", verdict `pending`, review state `approved`.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `source_id` | UUID, required, foreign key to `knowledge_sources.id` (CASCADE) | The source. Indexed with `review_state`. |
| `chunk_id` | UUID, required, foreign key to `knowledge_chunks.id` (CASCADE) | The chunk it was written from (shown next to it). Indexed. |
| `text` | Text, required | The proof point (the admin's edit once edited). |
| `content_hash` | Text (64), required | SHA-256 of the normalised AI text (lower case, letters and digits only). The rejection memory key. Indexed. |
| `verdict` | Text, required, default `pending`, one of `pending`, `auto_rejected` | Automatic filter result (CHECK, `CandidateVerdict`). |
| `auto_reason` | Text, optional, one of `too_vague`, `not_useful`, `not_in_source`, `duplicate`, `not_judged` | Why it was hidden (CHECK, `AutoRejectReason`). Set exactly when `verdict` is `auto_rejected` (CHECK). |
| `review_state` | Text, required, default `pending`, one of `pending`, `approved`, `rejected`, `retired` | The admin's decision (CHECK, `CandidateReviewState`). |
| `knowledge_item_id` | UUID, optional, foreign key to `knowledge_items.id` (SET NULL) | The knowledge item created on approval. Indexed. |
| `reviewed_by` | UUID, optional, foreign key to `users.id` (SET NULL) | The admin who approved or rejected it. |
| `reviewed_at` | DateTime (timezone), optional | When. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

## 69. KnowledgeSourcePage

**Model Overview:** One web page of a website source and what the last crawl did with it (Stage 2 of the company knowledge RAG, T-611). Never stores page text.

**File Location:** `BD_BACKEND/app/content/models.py` (class `KnowledgeSourcePage`, table `knowledge_source_pages`; migration 0047).

**Purpose:** Lets the admin see which pages were read, skipped (with the reason), failed or vanished, and lets a re-sync send only new or changed pages to the AI. `content_hash` is the hash of the page's readable text as last read; `analysed_hash` is the hash whose proof points were written. A page needs analysis exactly when the two differ, which also makes a crashed job safe to repeat. A page that disappeared is marked `vanished`; its chunks and approved items are kept. Counts on the source are computed from this table. Deleted with its source. Example: url `https://alphaleo.tech/case-studies/acme`, state `ok`, http_status 200; or url `https://alphaleo.tech/brochure.pdf`, state `skipped`, reason "Not an HTML page (file, image or download)."

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id. |
| `source_id` | UUID, required, foreign key to `knowledge_sources.id` (CASCADE) | The website source. Unique together with `url` (`uq_knowledge_source_pages_source_url`). |
| `url` | Text, required | The normalised page address (no fragment, no tracking parameters, no trailing slash). |
| `content_hash` | Text (64), optional | SHA-256 of the page's readable paragraphs when it was last read; empty for pages never read. |
| `analysed_hash` | Text (64), optional | The `content_hash` whose chunks reached the AI and were saved with their candidates; empty until then. |
| `last_fetched_at` | DateTime (timezone), optional | When the page was last requested (application clock). |
| `http_status` | Integer, optional | Last HTTP status. |
| `state` | Text, required, one of `ok`, `skipped`, `failed`, `vanished` | What the last crawl did (CHECK `ck_knowledge_source_pages_state_valid`, `KnowledgePageState`). |
| `reason` | Text (200), optional | Fixed-wording reason for `skipped`, `failed` and `vanished` pages. |
| `created_at` | DateTime (timezone), required | From `TimestampMixin`. |
| `updated_at` | DateTime (timezone), required | From `TimestampMixin`. |

# Mail module: open tracking (`app/mail/models.py`)

## 70. OutreachMessageOpen

**Model Overview:** One load of the tracked company logo in a sent email, treated as a possible open.

**File Location:** `BD_BACKEND/app/mail/models.py` (class `OutreachMessageOpen`, table `outreach_message_opens`; migration 0050, T-629).

**Purpose:** When `OPEN_TRACKING_ENABLED` is on, the signature logo of each email points at `/t/o/<signed token>.png`. Each time a mail client loads that image, the public route adds one row here, so the Outbox and timeline can show whether a lead opened an email. Only the kind of client is kept, never the raw user agent or IP address. Proxy and bot loads are stored but flagged so counts can leave them out. Example: Ada opens the email in Outlook on Monday (`other`) and Gmail's image proxy fetched it on delivery (`proxy`): two rows for the same email. Deleting the queue row (erase-person, D-099) deletes its opens.

| Field Name | Type | Description |
|---|---|---|
| `id` | UUID (primary key) | Unique id (`gen_random_uuid()`). |
| `outreach_message_id` | UUID, required, foreign key to `outreach_messages.id` (CASCADE) | The sent email whose logo was loaded. Indexed together with `opened_at`. |
| `opened_at` | DateTime (timezone), required | When the logo was loaded (application clock). |
| `client_kind` | Text, required, one of `proxy`, `bot`, `other` | What fetched the image (CHECK, `OpenClientKind`). `other` includes real mail clients and anything we cannot tell apart (for example Apple Mail Privacy Protection). |

# Keeping this file current

Whenever a `models.py` file or a migration changes a table or column, update the matching section here in the same task (see `CLAUDE.md`, "Workflow for every task").
