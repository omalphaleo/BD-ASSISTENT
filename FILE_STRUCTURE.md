# FILE_STRUCTURE.md

Where things live and where new things go. Module responsibilities and dependencies are in `ARCHITECTURE.md`; do not repeat them here. "Exists" means present today; "planned" is created by the milestone shown (`docs/plan.md` section 16). Update this file in the same change that adds, moves or removes a file or folder.

## Project root

```
BD ASSISTANT/                  # project root
├── CLAUDE.md                  # exists: rules and coding standards for Claude Code
├── README.md                  # exists: human entry point and setup
├── USERPROMPT.md              # exists: append-only development task history
├── PROMPT.md                  # exists: versioned AI SDK prompt registry
├── FILE_STRUCTURE.md          # exists: this file
├── filedescription.md         # exists: per-file purpose list (snapshot of tracked files)
├── ARCHITECTURE.md            # exists: how the system is built
├── database.md                # exists: beginner-friendly reference of every database model and field
├── Makefile                   # exists (B5): thin `make check` wrapper around scripts/check.sh
├── scripts/check.sh           # exists (B5): all lint, type and test steps; `bash scripts/check.sh` works without make
├── docker-compose.yml         # exists: local dev (db pgvector/pg17, api, worker, optional frontend profile)
├── .env.example               # exists: variables for compose (POSTGRES_*); real .env is git-ignored
├── .gitignore                 # exists
├── .claude/                   # exists: shared Claude Code config (settings.json, skills/ai-adapter, skills/outreach-compliance)
├── docs/
│   ├── plan.md                # exists: implementation plan (roadmap, rationale, open items)
│   ├── requirements/
│   │   ├── Q-A.md             # exists: requirements source of truth (D-001…D-113)
│   │   └── BD-Ans-2026-10-23-R1.docx   # exists: original BD answers, superseded by Q-A.md
│   └── decisions/             # exists: one short file per significant technical decision (0001 = Docker for local dev, 0002 = A2 core tables decisions)
├── milestone/                 # exists: one detailed description per milestone (m1.md, m2.md, m3.md, m4.md; M5–M8 planned)
├── BD_BACKEND/                # exists: backend (see below)
└── BD_FRONTEND/               # exists: Next.js + TypeScript app (see below)
```

## BD_BACKEND (M1)

Exists today: `pyproject.toml`, `.env.example`, `alembic.ini`, `Dockerfile`, `.dockerignore`, `temp.md` (empty scratch), `migrations/` (also `migrations.md`) (env, template, `0001` enabling pgvector, `0002` users table and `user_role` enum, `0003` sessions table, `0004` append-only `audit_log` table with triggers, `0005` settings, clock_offsets and job_locks tables, `0006` the 16 leads tables, `0007` the six imports tables, the `raw_rows` immutability trigger and `quarantine_records.raw_row_id`, `0008` the four compliance tables and the seeded gate and checklist rows, `0009` the nine content tables, `0010` the five campaigns tables, `0011` the three outreach tables, `0012` the six mail tables, `0013` the two notifications tables), `app/{main,config,db,worker}.py`, `app/export_openapi.py` (writes/checks the committed `openapi.json`, the frontend's API contract), `openapi.json`, `app/core/api.py` (`/health`, `/auth/login`, `/auth/logout`, `/auth/me`, and the `/users` routes of M1 task A7), `app/core/user_services.py` (user list, create, change role, deactivate, reactivate with admin safeguards and audit; A7), `app/core/clock.py` (`now()` with test offset), `app/core/model_helpers.py` (shared `enum_column`, `in_check`, `TimestampMixin`, `uuid_pk`), `app/core/models.py` (`User`, `UserRole`, `UserSession`, `Setting`, `ClockOffset`, `JobLock`), `app/core/passwords.py` (Argon2id hashing), `app/core/login_throttle.py` (failed-login limits per account and address, counted from audit rows; M1 task A9), `app/core/csrf.py` (CSRF token, Origin check and the app-level `verify_csrf` guard; M1 task A8), `app/core/schemas.py` (`LoginRequest`, `UserResponse`, `SessionUserResponse`, `UserDetailResponse`, `CreateUserRequest`, `ChangeRoleRequest`, `ValidationErrorResponse`, `ErrorResponse`), `app/core/cookies.py` (set and clear the session cookie), `app/core/errors.py` (422 handler that never echoes submitted values; fixed 403 handler), `app/core/permissions.py` (central permission module: `Permission` table, `require_permission`, `public_route`, owner-only check, OpenAPI 401/403; M1 task A6), `app/core/services.py` (session create, lookup and revoke; `login`, `logout`, `normalize_email`), `app/core/dependencies.py` (`get_current_session`, `get_current_user`, `CurrentUser`), `app/models.py` (registry importing every module's `models.py` so Alembic and tests see the whole schema; frozen after M1 task A0), `app/audit/{__init__,models,services}.py` (`AuditLog`, `AuditAction`, `record()`), `app/leads/models.py` (the 16 leads models: `Company`, `Person`, `PersonEmail`, `PersonPhone`, `SocialProfile`, `ContactChannel`, `QuarantineRecord`, `DuplicateCandidate`, `MergeRecord`, `Segment`, `LeadNote`, `LeadEvent`, `Touch`, `LeadStatusFlag`, `IndustryMapping`, `StateMapping`), `app/imports/models.py` (the six imports models: `SourceProfile`, `ImportFile`, `ColumnMapping`, `RawRow`, `ImportReport`, `ImportChange`, plus `ImportStatus`), `app/compliance/models.py` (the four compliance models: `OptOut`, `ComplianceGateStatus`, `ComplianceChecklistItem`, `ErasureRecord`, plus `OptOutSource`, `ChecklistItemKey`), `app/content/models.py` (the nine content models: `VoiceSetting`, `SizeProfile`, `IndustryProfile`, `KnowledgeItem`, `KnowledgeEmbedding`, `IndustryProfileItem`, `EmailStructure`, `StructureSection`, `ConfigVersion`, plus their enums), header-only stub packages `app/{campaigns,outreach,mail,notifications}/{__init__,models}.py`, `app/{imports,leads,compliance,content}/__init__.py`, `tests/factories/__init__.py` (empty package), and `tests/` (`conftest.py`, `test_migration_heads.py` (single Alembic head), `test_openapi_export.py` (`openapi.json` is current), health, config, migrations, clock, user model, user migration, `test_session_model.py`, `test_passwords.py`, `test_session_service.py`, `test_current_user.py`, `test_permissions.py`, `test_permission_matrix.py` (role-by-endpoint matrix), `test_users_api.py` (the `/users` API), `test_csrf.py` (CSRF token, Origin check and CORS), `csrf_client.py` (test client that adds the CSRF header), `test_audit_log.py`, `test_auth_routes.py`, `test_setting_model.py`, `test_clock_offset_model.py`, `test_job_lock_model.py`, `test_core_tables_migration.py`, `test_company_person_models.py`, `test_leads_review_models.py`, `test_leads_activity_models.py`, `test_leads_tables_migration.py`, `test_imports_models.py`, `test_imports_tables_migration.py`, `test_compliance_models.py`, `test_compliance_tables_migration.py`). Everything else in the tree below is planned.

```
BD_BACKEND/
├── pyproject.toml             # exists: dependencies, ruff and pytest configuration
├── .env.example               # exists: every variable, no values; .env is git-ignored
├── alembic.ini                # exists
├── Dockerfile                 # exists: API/worker image
├── .dockerignore              # exists
├── openapi.json               # exists: committed API contract for the frontend (regenerated by app/export_openapi.py)
├── temp.md                    # exists: empty scratch file, not part of the product
├── migrations/                # exists: Alembic
│   ├── env.py, script.py.mako # exists
│   ├── migrations.md          # exists: plain-language explainer of migrations
<<<<<<< HEAD
│   └── versions/              # exists: 0001 pgvector, 0002 users, 0003 sessions, 0004 audit_log, 0005 core tables, 0006 leads tables, 0007 imports tables, 0008 compliance tables, 0009 content tables, 0010 campaigns tables, 0011 outreach tables, 0012 mail tables, 0013 notifications tables, 0014 import file storage columns, 0015 merge of the 0013 and 0014 branches, 0016 raw_rows outcome and reason_code (M2-A5), 0017 knowledge item embedding-failure columns (M4-A1); 0018+ planned
=======
│   └── versions/              # exists: 0001 pgvector, 0002 users, 0003 sessions, 0004 audit_log, 0005 core tables, 0006 leads tables, 0007 imports tables, 0008 compliance tables, 0009 content tables, 0010 campaigns tables, 0011 outreach tables, 0012 mail tables, 0013 notifications tables, 0014 import file storage columns, 0015 merge of the 0013 and 0014 branches, 0016 raw_rows outcome and reason_code (M2-A5), 0017 guidance and knowledge_item_ids on email_sequences (M4-B3); 0018+ planned
>>>>>>> 2f88c3d (wip: M4-B1, B2, B3 before rebase)
├── app/
│   ├── __init__.py            # exists
│   ├── main.py                # exists: FastAPI app and router registration
│   ├── config.py              # exists: settings from environment, fail fast
│   ├── db.py                  # exists: engine, session, base model
│   ├── worker.py              # exists: Procrastinate app and task registration
│   ├── export_openapi.py      # exists: writes/checks openapi.json
│   ├── models.py              # exists: registry importing every module's models (frozen after A0)
│   ├── core/                  # exists: api, clock, cookies, csrf, csv_safety (M3-A5), dependencies, errors, login_throttle, model_helpers, models, passwords, permissions, schemas, services, tasks (sample job, A10), user_services
│   ├── audit/                 # exists: models, services (append-only audit log)
│   ├── ai/                    # exists (M3-A6): adapter.py (provider interface, retries, validation), fake.py (test provider), gemini.py (the only google-genai user), nl_search.py (sentence to draft filters); contracts.py (M4-0: the engine seam between the two M4 workstreams); M4-A1: embeddings.py (embed an approved knowledge item), retrieval.py (at most five approved, embedded items), tasks.py (`ai.generate_embedding`), and an `embed` call on the adapter, Gemini and fake providers; M4-A3: validators.py (the nine draft checks, `run_validators`); M4-A4: payloads.py (the privacy-safe AI message), composer.py (final email text), drafting.py (one structured AI call), resilience.py (circuit breaker and concurrency cap), engine.py (the `DraftingEngine` implementation), and a `temperature` argument on the adapter, Gemini and fake providers; reply classification planned (M6)
│   ├── imports/               # exists: models (6 tables), wiring.py (returns the real `leads.ingest.ingest_row`, wired in M2-A7), tasks.py (`process_import`, M2-A3), M2-A1 upload: api, errors, storage, xlsx_safety, parsers, multipart, access, upload, schemas; M2-A2 mapping: layouts, conversion, mapping, preview, mapping_api; M2-A3 processing: pipeline, owners; M2-A4 owner assignment: assignment, assignment_api, raw_keys; M2-A5 report: reports, reports_api, downloads; M2-A6 profile admin: profiles, profiles_api
│   ├── leads/                 # exists: models (16 tables), contracts.py (M2 seam types); M2-B1: reference_data.py, normalization.py, validation.py, seed_reference_data.py (cleaning rules, starter lists, row validation, mapping seed); M2-B2: quarantine.py, schemas.py, quarantine_api.py (quarantine service, models and endpoints); M2-B3: matching.py, engagement.py (person and company matching, possible duplicates, source engagement rules); M2-B4: merge.py, row_fields.py, ingest.py (merge, row parsing and the real `ingest_row`); M2-B5 and M2-B6: duplicates.py, duplicate_schemas.py, duplicates_api.py, mappings.py, mapping_schemas.py, mappings_api.py (duplicate review and mapping admin); M3-A2: filters.py, search_schemas.py, search.py, search_api.py (FilterSet, search service, `POST /search/leads` and `GET /search/filter-options`); M3-A4: segment_schemas.py, segments.py, segments_api.py (saved segments, `GET`/`POST /segments`, `PATCH`/`DELETE /segments/{id}`); M3-A5: export.py (lead CSV export, `POST /search/leads/export.csv` in search_api.py); M3-A6: `POST /search/nl-interpret` in search_api.py (sentence to draft filters; the only `leads` file that imports `app.ai`); M3-B2: flags.py, record_schemas.py, people_api.py (lead status flags); M3-B3: assignment.py (owner assignment, unassigned pool); M3-B4: notes.py, history.py (lead notes, contact history); M3-B5: records.py, companies_api.py (company and lead pages)
│   ├── compliance/            # exists: models (4 tables: opt-outs, gate status, checklist items, erasure records), contracts.py and eligibility.py (eligibility service, M3-A1), opt_outs.py, compliance_schemas.py, opt_outs_api.py (opt-out list, add and remove, M3-B1), erasure.py and erasure_api.py (erase person and its route, M3-B6), eligibility_api.py (eligibility route, M3-B7); planned: gate service and api
<<<<<<< HEAD
│   ├── content/               # exists: models (9 tables: voice, size and industry profiles, knowledge items and embeddings, profile-item link, email structures and sections, config versions); M4-A1: knowledge.py (lifecycle, queue by task name), knowledge_api.py (`/knowledge-items`), content_schemas.py; M4-A2: defaults.py (built-in voice, profiles, structures), seed_defaults.py (idempotent seed), versions.py (snapshots and audit), voice_profiles.py, structures.py, guidance.py (`resolve_profiles`), config_schemas.py, config_api.py (`/content`)
│   ├── campaigns/             # exists: api.py, review_api.py (M4-0, empty routers), tasks.py (M4-0, no tasks yet) and wiring.py (M4-0, stub engine); models (5 tables: campaigns, campaign leads, email sequences, email drafts, validation results); planned: services (creation, selection, drafting, review queue), api
│   ├── outreach/              # exists: models (3 tables: mailboxes, outreach messages, send attempts); planned: services (plan messages, scheduler, limits, retries), api
│   ├── mail/                  # exists: models (6 tables: mail threads, outbox copies, inbound replies, delta cursors, reply classifications, bounces); planned: Sender interface, MockSender, GraphSender, reply monitor, threading
│   └── notifications/         # exists: models (2 tables: notifications, SLA reminders); planned: in-app and email notifications, SLA reminders, dashboard queries
└── tests/                     # exists: flat test_*.py files, conftest.py, factories/ (`__init__`, `common`, `core`, `leads`, `imports`, `compliance` since A11, `search` since M3-A1; `content`, `campaigns`, `outreach`, `mail`, `notifications` since B11), test_factories.py, `test_import_*.py` (M2-A1 to A7, incl. `test_import_contract.py` and `test_import_e2e.py`), `test_leads_normalization.py`, `test_leads_validation.py`, `test_leads_reference_seed.py` (M2-B1), `test_leads_quarantine.py`, `test_leads_quarantine_api.py` (M2-B2), `test_leads_matching.py`, `test_leads_engagement.py` (M2-B3), `test_leads_ingest.py`, `test_leads_merge.py` (M2-B4), `test_leads_duplicates.py`, `test_leads_mappings.py` (M2-B5, M2-B6), `test_eligibility_*.py` (rules, parity, import guard; M3-A1), `test_search_*.py` (filters, query, default view, pagination, badges, api; M3-A2; `test_search_segments_api.py`, M3-A4; `test_search_export.py`, M3-A5), `test_csv_safety.py` (M3-A5), `test_ai_adapter.py`, `test_ai_nl_search.py`, `test_ai_imports.py` and `test_search_nl_api.py` (M3-A6), `test_opt_outs_api.py`, `test_opt_outs_service.py` (M3-B1), `test_lead_records_flags.py` (M3-B2), `test_lead_records_assignment.py` (M3-B3), `test_lead_records_notes_history.py` (M3-B4), `test_lead_records_pages.py` (M3-B5), `test_erase_person.py` (M3-B6), `test_m3_scaffold.py`, `test_m3_lane_isolation.py` (M3-0), `test_m4_scaffold.py`, `test_m4_lane_isolation.py`, `test_m4_seam_imports.py` (M4-0), `matrix_routes_w1.py`, `matrix_routes_w2.py` (M4-0, the lanes' permission-matrix route lists), `fixtures/validators/cases.json` (M4-A3; the folder and `fixtures/drafting/` were created empty in M4-0), `factories/ai.py`, `test_ai_validators_checks.py`, `test_ai_validators_run.py` (M4-A3), `test_kb_api.py`, `test_kb_queue_and_names.py`, `test_kb_migration.py`, `test_ai_embedding_service.py`, `test_ai_retrieval.py` (M4-A1), `test_ai_payload_privacy.py`, `test_ai_composer_render.py`, `test_ai_drafting_call.py`, `test_ai_resilience.py`, `test_ai_engine_sequence.py` (M4-A4), `test_content_config_seed.py`, `test_content_config_guidance.py`, `test_content_config_api.py` (M4-A2), test_b_factories.py, test_b_schema_gaps.py, test_schema_rule_gaps.py, test_sample_job.py; per-module folders planned
=======
│   ├── content/               # exists: knowledge_api.py and config_api.py (M4-0, empty routers); models (9 tables: voice, size and industry profiles, knowledge items and embeddings, profile-item link, email structures and sections, config versions); planned: services (knowledge lifecycle, embedding, retrieval, versioning), api
│   ├── campaigns/             # exists: api.py (M4-B1, B3: create, submit, retry, list, detail, leads), schemas.py, selection.py and services.py (M4-B1, B3), drafting.py (M4-B3, draft job service) and tasks.py (M4-B3, `campaigns.draft_sequence`), review_api.py (M4-0, empty router) and wiring.py (M4-0, stub engine); models (5 tables: campaigns, campaign leads, email sequences, email drafts, validation results); planned: drafting and review services
│   ├── outreach/              # exists: models (3 tables: mailboxes, outreach messages, send attempts); planned: services (plan messages, scheduler, limits, retries), api
│   ├── mail/                  # exists: models (6 tables: mail threads, outbox copies, inbound replies, delta cursors, reply classifications, bounces); planned: Sender interface, MockSender, GraphSender, reply monitor, threading
│   └── notifications/         # exists: models (2 tables: notifications, SLA reminders); planned: in-app and email notifications, SLA reminders, dashboard queries
└── tests/                     # exists: flat test_*.py files, conftest.py, factories/ (`__init__`, `common`, `core`, `leads`, `imports`, `compliance` since A11, `search` since M3-A1; `content`, `campaigns`, `outreach`, `mail`, `notifications` since B11), test_factories.py, `test_import_*.py` (M2-A1 to A7, incl. `test_import_contract.py` and `test_import_e2e.py`), `test_leads_normalization.py`, `test_leads_validation.py`, `test_leads_reference_seed.py` (M2-B1), `test_leads_quarantine.py`, `test_leads_quarantine_api.py` (M2-B2), `test_leads_matching.py`, `test_leads_engagement.py` (M2-B3), `test_leads_ingest.py`, `test_leads_merge.py` (M2-B4), `test_leads_duplicates.py`, `test_leads_mappings.py` (M2-B5, M2-B6), `test_eligibility_*.py` (rules, parity, import guard; M3-A1), `test_search_*.py` (filters, query, default view, pagination, badges, api; M3-A2; `test_search_segments_api.py`, M3-A4; `test_search_export.py`, M3-A5), `test_csv_safety.py` (M3-A5), `test_ai_adapter.py`, `test_ai_nl_search.py`, `test_ai_imports.py` and `test_search_nl_api.py` (M3-A6), `test_opt_outs_api.py`, `test_opt_outs_service.py` (M3-B1), `test_lead_records_flags.py` (M3-B2), `test_lead_records_assignment.py` (M3-B3), `test_lead_records_notes_history.py` (M3-B4), `test_lead_records_pages.py` (M3-B5), `test_erase_person.py` (M3-B6), `test_m3_scaffold.py`, `test_m3_lane_isolation.py` (M3-0), `test_campaign_create_api.py` (M4-B1), `test_campaign_draft_service.py`, `test_campaign_draft_race.py`, `test_campaign_submit_jobs.py`, `test_campaign_sequences_migration.py` (M4-B3), `test_m4_scaffold.py`, `test_m4_lane_isolation.py`, `test_m4_seam_imports.py` (M4-0), `matrix_routes_w1.py`, `matrix_routes_w2.py` (M4-0, the lanes' permission-matrix route lists), `fixtures/{validators,drafting}/` (M4-0, empty), test_b_factories.py, test_b_schema_gaps.py, test_schema_rule_gaps.py, test_sample_job.py; per-module folders planned
>>>>>>> 2f88c3d (wip: M4-B1, B2, B3 before rebase)
```

Each module folder holds `models.py`, `schemas.py`, `services.py`, `api.py` (router), and `tasks.py` if it has background jobs.

## BD_FRONTEND (skeleton since B1, generated API client since B2, layout, login and empty shells since B3, tests since B4, CSRF in the client since B12)

```
BD_FRONTEND/
├── package.json
├── next.config.ts
├── vitest.config.mts          # Vitest config (B4): jsdom, "@" alias, runs tests/unit only
├── vitest.setup.ts            # jest-dom matchers and cleanup after each test (B4)
├── playwright.config.ts       # Playwright config (B4): Chromium, starts the frontend, loads .env.local
├── openapi-ts.config.ts       # generator config (B2): reads ../BD_BACKEND/openapi.json
├── scripts/check-api.mjs      # fails when the generated client is stale (npm run check:api)
├── .env.local.example         # API base URL (+ optional server-side API_INTERNAL_URL); no secrets
├── src/
│   ├── app/                   # App Router routes
│   │   ├── globals.css        # the one global stylesheet (plain class names, no modules)
│   │   ├── login/             # public login page
│   │   └── (app)/             # route group: every signed-in screen; layout.tsx checks /auth/me server-side
<<<<<<< HEAD
│   │       └── leads/ campaigns/ review/ outbox/ admin/ users/ profile/   # empty shells (B3); M2-0 adds leads/{import,quarantine,duplicates}/ and admin/{source-profiles,mappings}/ shells; M3-0 adds leads/[personId]/, leads/unassigned/, companies/[companyId]/ and opt-outs/ (filled by M3-B1 to B6); M4-0 adds content/{knowledge,voice,profiles,structures}/, campaigns/new/, campaigns/[campaignId]/ and review/[sequenceId]/ shells (content pages filled by M4-A5; campaigns and review by M4-B2, M4-B5)
│   ├── components/            # shared UI: AppShell, NavBar, LoginForm, LogoutButton, PlaceholderPage; `import/` (M2-A1 to A6: UploadWizard, ImportWizard, ProfileStep, MappingStep, PreviewStep, ImportRunner, ImportProgress, UnmatchedOwnersPanel, ImportReport, ImportChangesList, SourceProfilesAdmin, SourceProfileDetail), `search/` (M3-A3: SearchScreen, FilterPanel, CheckboxGroup, TermInput, ActiveFilterChips, ResultsTable, BadgeList, Pagination, SelectionBar; M3-A4: SegmentPanel; M3-A5: ExportButton; M3-A6: NlSearchBox), `lead/` (M3-B2: FlagsControl; M3-B3: UnassignedScreen; M3-B4: NotesPanel, ContactHistoryPanel; M3-B5: LeadPage, CompanyPage, AssignControl, TimelinePanel; M3-B6: EraseAction; M3-B7: EligibilityPanel), `optouts/` (M3-B1: OptOutsScreen), `content/` (M4-A5: KnowledgeScreen, KnowledgeItemForm, VoiceScreen, ProfilesScreen, ProfileCard, StructuresScreen, StructureCard, VersionHistory, RestoreDefaultButton, Notice), `quality/` (M2-B2: QuarantineScreen, QuarantineEditor; M2-B5: DuplicatesScreen, DuplicateCompare), `admin/` (M2-B6: MappingsScreen, IndustryMappingsPanel, StateMappingsPanel); later tables, filter chips, email preview
=======
│   │       └── leads/ campaigns/ review/ outbox/ admin/ users/ profile/   # empty shells (B3; M4-B2 fills campaigns/, campaigns/new/ and campaigns/[campaignId]/); M2-0 adds leads/{import,quarantine,duplicates}/ and admin/{source-profiles,mappings}/ shells; M3-0 adds leads/[personId]/, leads/unassigned/, companies/[companyId]/ and opt-outs/ (filled by M3-B1 to B6); M4-0 adds content/{knowledge,voice,profiles,structures}/, campaigns/new/, campaigns/[campaignId]/ and review/[sequenceId]/ shells (filled by M4-A5, M4-B2, M4-B5)
│   ├── components/            # shared UI: AppShell, NavBar, LoginForm, LogoutButton, PlaceholderPage; `import/` (M2-A1 to A6: UploadWizard, ImportWizard, ProfileStep, MappingStep, PreviewStep, ImportRunner, ImportProgress, UnmatchedOwnersPanel, ImportReport, ImportChangesList, SourceProfilesAdmin, SourceProfileDetail), `search/` (M3-A3: SearchScreen, FilterPanel, CheckboxGroup, TermInput, ActiveFilterChips, ResultsTable, BadgeList, Pagination, SelectionBar; M3-A4: SegmentPanel; M3-A5: ExportButton; M3-A6: NlSearchBox), `lead/` (M3-B2: FlagsControl; M3-B3: UnassignedScreen; M3-B4: NotesPanel, ContactHistoryPanel; M3-B5: LeadPage, CompanyPage, AssignControl, TimelinePanel; M3-B6: EraseAction; M3-B7: EligibilityPanel), `optouts/` (M3-B1: OptOutsScreen), `quality/` (M2-B2: QuarantineScreen, QuarantineEditor; M2-B5: DuplicatesScreen, DuplicateCompare), `admin/` (M2-B6: MappingsScreen, IndustryMappingsPanel, StateMappingsPanel); `campaigns/` (M4-B2: CampaignList, CampaignWizard, SegmentPicker, CampaignSummary, CampaignDetail); later tables, filter chips, email preview
>>>>>>> 2f88c3d (wip: M4-B1, B2, B3 before rebase)
│   └── lib/
│       ├── api/               # typed client generated from the FastAPI OpenAPI schema; never hand-edited
│       ├── api-client.ts      # hand-written setup (base URL, cookies, CSRF fetch, 401 redirect); pages import the API from here
│       ├── import/            # wording and helpers for the import screens (M2-A2 to A5: errors, messages, mapping-form, progress, report)
│       ├── search/            # filters, selection, formatting and data hooks for the Leads search screen (M3-A3); `segments.ts` and `use-segments.ts` for saved segments (M3-A4), `export.ts` for the CSV export (M3-A5), `nl-search.ts` for sentence search (M3-A6)
│       ├── quality/quarantine.ts  # labels, filter options and messages for the quarantine screen (M2-B2)
│       ├── quality/review.ts      # wording and merge-form helpers for the duplicate and mapping screens (M2-B5, M2-B6)
│       ├── optouts/optouts.ts     # labels, status choices and date wording for the Opt-outs screen (M3-B1)
<<<<<<< HEAD
│       ├── content/               # M4-A5: api.ts (the content calls and types, re-exported; api-client.ts is B's), messages.ts, useLoad.ts, knowledge.ts, config.ts, structures.ts (wording, filters and form helpers for the knowledge base, voice, profile and structure screens)
=======
│       ├── campaigns/             # M4-B2: api.ts (the screens' door to the generated client), campaigns.ts (labels, timing, date and failure wording), use-campaign.ts (detail data hook with polling)
>>>>>>> 2f88c3d (wip: M4-B1, B2, B3 before rebase)
│       ├── lead/flags.ts         # names and order of the six status flags (M3-B2); assignment.ts, history.ts, record.ts and eligibility.ts: wording for the Unassigned screen, the contact history, the lead page and the eligibility panel (M3-B3 to B7)
│       ├── csrf.ts            # in-memory CSRF token and the fetch that sends X-CSRF-Token (B12)
│       ├── auth-server.ts     # server-only session lookup (cookie forwarded per request)
│       ├── auth-context.tsx   # AuthProvider and useCurrentUser() for client components
│       └── nav-items.ts       # menu entries and the roles that see them (cosmetic)
└── tests/
<<<<<<< HEAD
    ├── unit/                  # Vitest tests (LoginForm, AppShell, nav-items, csrf, auth-and-logout, import-upload, import-mapping, import-preview, import-mapping-form, import-runner, import-progress, import-assignment, import-report, import-source-profiles, QuarantineScreen, quarantine-helpers, DuplicatesScreen, MappingsScreen, review-helpers (M2-B2, B5, B6), search-logic, search-screen (M3-A3), search-segments (M3-A4), search-export (M3-A5), search-nl (M3-A6), OptOutsScreen, optouts-helpers (M3-B1), FlagsControl (M3-B2), UnassignedScreen (M3-B3), NotesAndHistory (M3-B4), LeadPage, CompanyPage, lead-helpers, record-helpers (M3-B5, B6), content-helpers, content-knowledge, content-config-screens (M4-A5)); run by npm test
=======
    ├── unit/                  # Vitest tests (LoginForm, AppShell, nav-items, csrf, auth-and-logout, import-upload, import-mapping, import-preview, import-mapping-form, import-runner, import-progress, import-assignment, import-report, import-source-profiles, QuarantineScreen, quarantine-helpers, DuplicatesScreen, MappingsScreen, review-helpers (M2-B2, B5, B6), search-logic, search-screen (M3-A3), search-segments (M3-A4), search-export (M3-A5), search-nl (M3-A6), OptOutsScreen, optouts-helpers (M3-B1), FlagsControl (M3-B2), UnassignedScreen (M3-B3), NotesAndHistory (M3-B4), LeadPage, CompanyPage, lead-helpers, record-helpers (M3-B5, B6), campaigns-helpers, CampaignList, CampaignWizard, CampaignDetail (M4-B2)); run by npm test
>>>>>>> 2f88c3d (wip: M4-B1, B2, B3 before rebase)
    └── e2e/                   # Playwright journeys (login.spec.ts, import-journey.spec.ts (M2-A7), demo-journey.spec.ts (M3-B7), helpers.ts); run by npm run test:e2e
```

## Where new things go

| You are adding | Put it in | Notes |
|---|---|---|
| Business logic | `BD_BACKEND/app/<module>/services.py` | Never in `api.py` or `tasks.py` |
| API endpoint | `BD_BACKEND/app/<module>/api.py`, schemas in `schemas.py` | Declare its permission; the role-by-endpoint matrix test fails otherwise |
| Background job | `BD_BACKEND/app/<module>/tasks.py`, registered in `worker.py` | Thin wrapper over a service; idempotent |
| Database table or column | `models.py` in the owning module, plus a new file in `BD_BACKEND/migrations/` | Never edit an applied migration |
| New backend module | `BD_BACKEND/app/<name>/` with the standard files | Add it to the dependency order in `ARCHITECTURE.md` first |
| Cross-module helper | `BD_BACKEND/app/core/` | Only if it holds no business rules |
| AI provider call | `BD_BACKEND/app/ai/` | Must reference a prompt ID and version from `PROMPT.md` |
| Prompt text or schema | `PROMPT.md` (new version, old ones kept); code loader in `BD_BACKEND/app/ai/` | Never a string literal in a service |
| Sender or mail integration | `BD_BACKEND/app/mail/` | Microsoft 365 code stays here |
| Backend test | `BD_BACKEND/tests/<module>/test_*.py`, mirroring `app/` | Cross-module flows in `BD_BACKEND/tests/integration/` |
| Test data and factories | `BD_BACKEND/tests/factories/` | Synthetic only |
| Frontend page | `BD_FRONTEND/src/app/<route>/` | No business rules |
| Frontend component | `BD_FRONTEND/src/components/` | Reusable only; page-specific parts stay beside the page |
| Frontend test | `BD_FRONTEND/tests/` | Playwright journeys in `BD_FRONTEND/tests/e2e/` |
| Seed data (mappings, structures, default voice) | `BD_BACKEND/app/<module>/seed/`, loaded idempotently | |
| Documentation | The owner in the ownership table in `CLAUDE.md` | Link instead of copying |
| Technical decision record | `docs/decisions/NNNN-title.md` | Requirements stay in `docs/requirements/Q-A.md` |

Names inside `BD_BACKEND/app/` and `BD_FRONTEND/src/` are proposals from the plan; if M1 chooses different names, update this file then.