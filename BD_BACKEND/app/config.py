"""Typed application settings read from environment variables (and a local .env file).

Needed so configuration never lives in code and a missing DATABASE_URL or an unsafe
production setting stops the process at startup; app.db, app.worker and the Alembic
environment all read their configuration through get_settings().
"""

import enum
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PRODUCTION_ENV = "production"
DEFAULT_SESSION_LIFETIME_HOURS = 12
DEFAULT_SESSION_COOKIE_NAME = "bd_session"
DEFAULT_FRONTEND_ORIGIN = "http://localhost:3000"
ALLOWED_ORIGIN_SCHEMES = ("http", "https")
DEFAULT_LOGIN_MAX_FAILURES_PER_ACCOUNT = 5
DEFAULT_LOGIN_MAX_FAILURES_PER_IP = 20
DEFAULT_LOGIN_THROTTLE_WINDOW_MINUTES = 15

# Import upload limits (M2-A1). The 20 MB and 50,000-row limits are D-110; the ZIP limits are
# the values approved on 2026-11-26 and guard against decompression bombs in XLSX files.
BYTES_PER_MEGABYTE = 1024 * 1024
DEFAULT_UPLOAD_DIR = "/srv/uploads"
DEFAULT_UPLOAD_MAX_BYTES = 20 * BYTES_PER_MEGABYTE
DEFAULT_UPLOAD_MAX_ROWS = 50_000
DEFAULT_XLSX_MAX_ENTRIES = 1_000
DEFAULT_XLSX_MAX_MEMBER_BYTES = 100 * BYTES_PER_MEGABYTE
DEFAULT_XLSX_MAX_TOTAL_BYTES = 200 * BYTES_PER_MEGABYTE
DEFAULT_XLSX_MAX_COMPRESSION_RATIO = 100

# Import processing (M2-A3). Rows per transaction: small enough that a crash loses little work
# and progress moves often, large enough to keep commit overhead low (approved 2026-11-27).
DEFAULT_IMPORT_CHUNK_SIZE = 500
# Days after contact before a person may enter a new campaign (D-082: 90 days); passed to
# ingest_row through ImportContext. No settings screen exists yet, so it is an env value.
DEFAULT_COOLING_OFF_DAYS = 90

# AI calls (M3-A6, approved 2026-11-28). NL search is an interactive request, so waits stay short:
# 10 s per attempt and at most 2 retries (3 attempts) for timeouts, 429 and 5xx.
DEFAULT_AI_TIMEOUT_SECONDS = 10
DEFAULT_AI_MAX_RETRIES = 2

# Local Ollama (AI_PROVIDER=ollama). The address suits a backend run natively; docker-compose.yml
# overrides it with host.docker.internal. Local inference is far slower than a hosted model, so it
# gets its own, much longer limit per attempt.
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434/v1"
DEFAULT_OLLAMA_MODEL = "qwen3.5:9b"
DEFAULT_OLLAMA_TIMEOUT_SECONDS = 120


# Shortest accepted open-tracking signing secret (T-629): HMAC-SHA256 keys shorter than this are
# guessable enough to forge tokens, so a short one stops startup instead of weakening the check.
OPEN_TRACKING_SECRET_MIN_LENGTH = 32

# Local embeddings (Stage 0 of the knowledge RAG, T-605). Embeddings run inside the worker with
# fastembed (ONNX, no API key); Groq has none. The model is 768-dimensional, which is the size of
# the stored pgvector column, so no migration is needed. The name is the one fastembed knows and
# the one saved with every vector (`knowledge_embeddings.model_name`).
# Size of every stored embedding vector (the pgvector column is vector(768)). Chosen for the
# embedding model's output size; changing it needs a new migration plus re-embedding (model_name
# and dimension are stored with each vector so a change is detectable). Lives here, not in
# app.content.models, so the Docker build check can use it without importing the database models.
EMBEDDING_DIMENSION = 768
DEFAULT_EMBEDDING_PROVIDER = "local"
DEFAULT_EMBEDDING_MODEL_NAME = "BAAI/bge-base-en-v1.5"
DEFAULT_EMBEDDING_BATCH_SIZE = 32

# Company knowledge sources (Stage 1 of the knowledge RAG, T-607). Documents and pasted text are
# split into chunks and turned into proof-point candidates by Groq; these values bound the cost,
# the Groq rate-limit use and the size of one source. Every one is an environment value.
DEFAULT_KNOWLEDGE_UPLOAD_MAX_BYTES = 10 * BYTES_PER_MEGABYTE
DEFAULT_KNOWLEDGE_TEXT_MAX_CHARS = 200_000
DEFAULT_KNOWLEDGE_MAX_CHUNKS_PER_SOURCE = 200
DEFAULT_KNOWLEDGE_MAX_AI_CALLS_PER_SOURCE = 60
DEFAULT_KNOWLEDGE_JUDGE_BATCH_SIZE = 8
# Least seconds between the starts of two knowledge Groq calls (T-623); 10 requests per minute
# at the provider needs 6 or more.
DEFAULT_KNOWLEDGE_AI_MIN_GAP_SECONDS = 7.0
DEFAULT_KNOWLEDGE_MIN_CHUNK_CHARS = 150
DEFAULT_KNOWLEDGE_NEAR_DUPLICATE_THRESHOLD = 0.8

# Company website import (Stage 2 of the knowledge RAG, T-611). The crawler may only visit hosts
# under the allowed domains (comma-separated; an admin cannot crawl anything else), and every limit
# bounds the load put on someone else's server or on Groq. Every one is an environment value.
DEFAULT_KNOWLEDGE_WEB_ALLOWED_DOMAINS = "alphaleo.tech"
DEFAULT_KNOWLEDGE_WEB_MAX_PAGES = 100
# Knowledge retrieval for drafting (T-618): the lowest cosine similarity an item may have to be
# supplied, and how many proof (case study) and offering (solution) items one draft receives.
DEFAULT_KNOWLEDGE_MIN_SIMILARITY = 0.45
DEFAULT_KNOWLEDGE_MAX_PROOF_ITEMS = 2
DEFAULT_KNOWLEDGE_MAX_OFFERING_ITEMS = 1
DEFAULT_KNOWLEDGE_WEB_MAX_DEPTH = 3
DEFAULT_KNOWLEDGE_WEB_REQUESTS_PER_SECOND = 1.0
DEFAULT_KNOWLEDGE_WEB_TIMEOUT_SECONDS = 10.0
DEFAULT_KNOWLEDGE_WEB_MAX_PAGE_BYTES = 2 * BYTES_PER_MEGABYTE
DEFAULT_KNOWLEDGE_WEB_MAX_REDIRECTS = 5
DEFAULT_KNOWLEDGE_WEB_MAX_TOTAL_SECONDS = 1200.0
DEFAULT_KNOWLEDGE_WEB_MAX_SITEMAP_URLS = 500
DEFAULT_KNOWLEDGE_WEB_MAX_CHUNKS = 600
DEFAULT_KNOWLEDGE_WEB_MAX_AI_CALLS = 150
DEFAULT_KNOWLEDGE_WEB_USER_AGENT = "AlphaleoKnowledgeBot/1.0"


class MailProvider(enum.StrEnum):
    """Which mail backend the app uses: the offline mock or Microsoft Graph (M7, T-471 decision 1).

    Lives here, not in `app.mail`, because `Settings` needs it and `config` imports nothing from
    the app. `app.mail.connection_contracts` re-exports it for the mail code.
    """

    MOCK = "mock"
    GRAPH = "graph"


class AiProviderName(enum.StrEnum):
    """Which model provider answers AI calls: hosted Groq or a local Ollama server (D-060)."""

    GROQ = "groq"
    OLLAMA = "ollama"


# Names of the Microsoft settings that must all be present when MAIL_PROVIDER=graph. Listed once
# so the startup check and its error message cannot drift apart.
GRAPH_REQUIRED_SETTINGS = (
    "ms_client_id",
    "ms_client_secret",
    "ms_tenant_id",
    "ms_redirect_uri",
    "mail_token_encryption_key",
)


class Settings(BaseSettings):
    """All runtime settings; field names map to upper-case environment variables.

    Raises:
        pydantic.ValidationError: On construction, if DATABASE_URL is missing or any
            value fails validation (including the production rules below).
    """

    # SQLAlchemy URL form: postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME
    database_url: str = Field(min_length=1)
    app_env: str = "development"

    # Session and cookie settings (env: SESSION_LIFETIME_HOURS, SESSION_COOKIE_NAME,
    # SESSION_COOKIE_SECURE, FRONTEND_ORIGIN). SameSite is fixed to Lax in the cookie code.
    session_lifetime_hours: int = Field(default=DEFAULT_SESSION_LIFETIME_HOURS, gt=0)
    session_cookie_name: str = Field(default=DEFAULT_SESSION_COOKIE_NAME, min_length=1)
    # Secure cookies are on by default; only local plain-HTTP development turns them off.
    session_cookie_secure: bool = True
    # Exact browser origin of the frontend: scheme + host (+ optional port), no path.
    frontend_origin: str = DEFAULT_FRONTEND_ORIGIN

    # Login throttling (env: LOGIN_MAX_FAILURES_PER_ACCOUNT, LOGIN_MAX_FAILURES_PER_IP,
    # LOGIN_THROTTLE_WINDOW_MINUTES): failed logins allowed inside the rolling window.
    login_max_failures_per_account: int = Field(
        default=DEFAULT_LOGIN_MAX_FAILURES_PER_ACCOUNT, gt=0
    )
    login_max_failures_per_ip: int = Field(default=DEFAULT_LOGIN_MAX_FAILURES_PER_IP, gt=0)
    login_throttle_window_minutes: int = Field(default=DEFAULT_LOGIN_THROTTLE_WINDOW_MINUTES, gt=0)

    # Import uploads (env: UPLOAD_DIR, UPLOAD_MAX_BYTES, UPLOAD_MAX_ROWS, XLSX_MAX_ENTRIES,
    # XLSX_MAX_MEMBER_BYTES, XLSX_MAX_TOTAL_BYTES, XLSX_MAX_COMPRESSION_RATIO). The directory
    # must be the same persistent volume in the api and worker containers.
    upload_dir: str = Field(default=DEFAULT_UPLOAD_DIR, min_length=1)
    upload_max_bytes: int = Field(default=DEFAULT_UPLOAD_MAX_BYTES, gt=0)
    upload_max_rows: int = Field(default=DEFAULT_UPLOAD_MAX_ROWS, gt=0)
    xlsx_max_entries: int = Field(default=DEFAULT_XLSX_MAX_ENTRIES, gt=0)
    xlsx_max_member_bytes: int = Field(default=DEFAULT_XLSX_MAX_MEMBER_BYTES, gt=0)
    xlsx_max_total_bytes: int = Field(default=DEFAULT_XLSX_MAX_TOTAL_BYTES, gt=0)
    xlsx_max_compression_ratio: int = Field(default=DEFAULT_XLSX_MAX_COMPRESSION_RATIO, gt=0)

    # Import processing (env: IMPORT_CHUNK_SIZE, COOLING_OFF_DAYS).
    import_chunk_size: int = Field(default=DEFAULT_IMPORT_CHUNK_SIZE, gt=0)
    cooling_off_days: int = Field(default=DEFAULT_COOLING_OFF_DAYS, ge=0)

    # AI provider (env: GROQ_API_KEY, AI_TIMEOUT_SECONDS, AI_MAX_RETRIES). The key is optional on
    # purpose: structured search must keep working without it, so a missing key means "AI
    # unavailable" at request time, not a startup failure (approved 2026-11-28). SecretStr keeps it
    # out of reprs and logs. Development uses a free-tier key on test data only (D-062).
    groq_api_key: SecretStr | None = None
    ai_timeout_seconds: int = Field(default=DEFAULT_AI_TIMEOUT_SECONDS, gt=0)
    ai_max_retries: int = Field(default=DEFAULT_AI_MAX_RETRIES, ge=0)

    # Provider choice (env: AI_PROVIDER, OLLAMA_BASE_URL, OLLAMA_MODEL, OLLAMA_TIMEOUT_SECONDS).
    # `groq` (default) needs GROQ_API_KEY; `ollama` needs a running local server and no key.
    ai_provider: AiProviderName = AiProviderName.GROQ
    ollama_base_url: str = Field(default=DEFAULT_OLLAMA_BASE_URL, min_length=1)
    ollama_model: str = Field(default=DEFAULT_OLLAMA_MODEL, min_length=1)
    ollama_timeout_seconds: int = Field(default=DEFAULT_OLLAMA_TIMEOUT_SECONDS, gt=0)

    @field_validator(
        "ai_provider",
        "ollama_base_url",
        "ollama_model",
        "ollama_timeout_seconds",
        mode="before",
    )
    @classmethod
    def _blank_ai_setting_is_default(cls, value: object, info: ValidationInfo) -> object:
        """A blank .env entry means "not set", so the field's default applies."""
        if isinstance(value, str) and not value.strip():
            return cls.model_fields[info.field_name or ""].default
        return value.strip() if isinstance(value, str) else value

    # Embedding provider (env: EMBEDDING_PROVIDER, EMBEDDING_MODEL_NAME, EMBEDDING_CACHE_DIR,
    # EMBEDDING_BATCH_SIZE, EMBEDDING_LOCAL_FILES_ONLY). Only "local" (fastembed) exists. The cache
    # directory holds the downloaded model: the Docker image bakes it in at build time and sets
    # EMBEDDING_LOCAL_FILES_ONLY=true so a running container never downloads anything. Unset, the
    # directory is fastembed's own default and the model may be downloaded on first use (dev).
    embedding_provider: Literal["local"] = DEFAULT_EMBEDDING_PROVIDER
    embedding_model_name: str = Field(default=DEFAULT_EMBEDDING_MODEL_NAME, min_length=1)
    embedding_cache_dir: str | None = None
    embedding_batch_size: int = Field(default=DEFAULT_EMBEDDING_BATCH_SIZE, gt=0)
    embedding_local_files_only: bool = False

    # Company knowledge sources (env: KNOWLEDGE_UPLOAD_MAX_BYTES, KNOWLEDGE_TEXT_MAX_CHARS,
    # KNOWLEDGE_MAX_CHUNKS_PER_SOURCE, KNOWLEDGE_MAX_AI_CALLS_PER_SOURCE,
    # KNOWLEDGE_JUDGE_BATCH_SIZE, KNOWLEDGE_MIN_CHUNK_CHARS, KNOWLEDGE_NEAR_DUPLICATE_THRESHOLD).
    # Documents are stored under UPLOAD_DIR/knowledge. When a cap is hit the source gets a
    # readable note instead of failing silently.
    knowledge_upload_max_bytes: int = Field(default=DEFAULT_KNOWLEDGE_UPLOAD_MAX_BYTES, gt=0)
    knowledge_text_max_chars: int = Field(default=DEFAULT_KNOWLEDGE_TEXT_MAX_CHARS, gt=0)
    knowledge_max_chunks_per_source: int = Field(
        default=DEFAULT_KNOWLEDGE_MAX_CHUNKS_PER_SOURCE, gt=0
    )
    knowledge_max_ai_calls_per_source: int = Field(
        default=DEFAULT_KNOWLEDGE_MAX_AI_CALLS_PER_SOURCE, gt=1
    )
    knowledge_judge_batch_size: int = Field(default=DEFAULT_KNOWLEDGE_JUDGE_BATCH_SIZE, gt=0)
    # env: KNOWLEDGE_AI_MIN_GAP_SECONDS (T-623): pacing of every knowledge pipeline AI call.
    knowledge_ai_min_gap_seconds: float = Field(
        default=DEFAULT_KNOWLEDGE_AI_MIN_GAP_SECONDS, ge=1
    )
    knowledge_min_chunk_chars: int = Field(default=DEFAULT_KNOWLEDGE_MIN_CHUNK_CHARS, gt=0)
    knowledge_near_duplicate_threshold: float = Field(
        default=DEFAULT_KNOWLEDGE_NEAR_DUPLICATE_THRESHOLD, gt=0, le=1
    )

    # Website import (T-611; env KNOWLEDGE_WEB_ALLOWED_DOMAINS, KNOWLEDGE_WEB_MAX_PAGES,
    # KNOWLEDGE_WEB_MAX_DEPTH, KNOWLEDGE_WEB_REQUESTS_PER_SECOND, KNOWLEDGE_WEB_TIMEOUT_SECONDS,
    # KNOWLEDGE_WEB_MAX_PAGE_BYTES, KNOWLEDGE_WEB_MAX_REDIRECTS, KNOWLEDGE_WEB_MAX_TOTAL_SECONDS,
    # KNOWLEDGE_WEB_MAX_SITEMAP_URLS, KNOWLEDGE_WEB_MAX_CHUNKS, KNOWLEDGE_WEB_MAX_AI_CALLS,
    # KNOWLEDGE_WEB_USER_AGENT). A cap that is hit leaves a readable note on the source.
    knowledge_web_allowed_domains: str = DEFAULT_KNOWLEDGE_WEB_ALLOWED_DOMAINS
    knowledge_web_max_pages: int = Field(default=DEFAULT_KNOWLEDGE_WEB_MAX_PAGES, gt=0)
    knowledge_web_max_depth: int = Field(default=DEFAULT_KNOWLEDGE_WEB_MAX_DEPTH, ge=0)
    knowledge_web_requests_per_second: float = Field(
        default=DEFAULT_KNOWLEDGE_WEB_REQUESTS_PER_SECOND, gt=0
    )
    knowledge_web_timeout_seconds: float = Field(
        default=DEFAULT_KNOWLEDGE_WEB_TIMEOUT_SECONDS, gt=0
    )
    knowledge_web_max_page_bytes: int = Field(default=DEFAULT_KNOWLEDGE_WEB_MAX_PAGE_BYTES, gt=0)
    knowledge_web_max_redirects: int = Field(default=DEFAULT_KNOWLEDGE_WEB_MAX_REDIRECTS, ge=0)
    knowledge_web_max_total_seconds: float = Field(
        default=DEFAULT_KNOWLEDGE_WEB_MAX_TOTAL_SECONDS, gt=0
    )
    knowledge_web_max_sitemap_urls: int = Field(
        default=DEFAULT_KNOWLEDGE_WEB_MAX_SITEMAP_URLS, gt=0
    )
    # Drafting retrieval (T-618; env KNOWLEDGE_MIN_SIMILARITY, KNOWLEDGE_MAX_PROOF_ITEMS,
    # KNOWLEDGE_MAX_OFFERING_ITEMS). Tune the threshold with `python -m app.ai.knowledge_probe`.
    knowledge_min_similarity: float = Field(default=DEFAULT_KNOWLEDGE_MIN_SIMILARITY, ge=0, le=1)
    knowledge_max_proof_items: int = Field(default=DEFAULT_KNOWLEDGE_MAX_PROOF_ITEMS, ge=0)
    knowledge_max_offering_items: int = Field(default=DEFAULT_KNOWLEDGE_MAX_OFFERING_ITEMS, ge=0)
    knowledge_web_max_chunks: int = Field(default=DEFAULT_KNOWLEDGE_WEB_MAX_CHUNKS, gt=0)
    knowledge_web_max_ai_calls: int = Field(default=DEFAULT_KNOWLEDGE_WEB_MAX_AI_CALLS, gt=1)
    knowledge_web_user_agent: str = Field(
        default=DEFAULT_KNOWLEDGE_WEB_USER_AGENT, min_length=1, max_length=120
    )

    @property
    def knowledge_web_domains(self) -> tuple[str, ...]:
        """The allowed crawl domains as a tuple: lower case, no dots at the ends, no blanks."""
        raw = self.knowledge_web_allowed_domains.split(",")
        parts = (part.strip().strip(".").lower() for part in raw)
        return tuple(part for part in parts if part)

    # Fallback "From" address of staff invite emails (env: SYSTEM_SENDER_EMAIL), used when the
    # inviting admin has no linked mailbox, so user creation works before an admin connects
    # Outlook (A7, T-470). Optional on purpose: unset means "no fallback", and inviting then
    # needs a linked mailbox. Blank is read as unset so an empty .env entry is harmless.
    system_sender_email: str | None = None

    # Address of the connected, approved mailbox that sends every alert email (env:
    # NOTIFICATION_MAILBOX_ADDRESS, T-626). Needed because with MAIL_PROVIDER=graph an email can
    # only leave through a mailbox that holds a Microsoft token, which SYSTEM_SENDER_EMAIL does not.
    # Optional: unset means alert emails are not sent in graph mode (a warning is logged and the
    # in-app alert is unaffected). Ignored in mock mode.
    notification_mailbox_address: str | None = None

    @field_validator("system_sender_email", "notification_mailbox_address", mode="before")
    @classmethod
    def _blank_sender_is_unset(cls, value: object, info: ValidationInfo) -> object:
        """Treat a blank sender setting as unset and require an "@" in a given one.

        Raises:
            ValueError: If a non-blank value has no "@" (a typo would otherwise only show up
                when the first email is sent).
        """
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str) or "@" not in value:
            raise ValueError(f"{(info.field_name or '').upper()} must be an email address")
        return value.strip()

    # Mail backend (env: MAIL_PROVIDER). `mock` (default) keeps everything offline, exactly as in
    # M5/M6; `graph` sends and reads real Microsoft 365 mail and applies the Mailbox Approval
    # Gate (plan 11.4). Real prospect sending stays blocked by the M8 compliance gate either way.
    mail_provider: MailProvider = MailProvider.MOCK

    # Microsoft app registration, a confidential web client with PKCE (T-471 decision 8). Env:
    # MS_CLIENT_ID, MS_CLIENT_SECRET, MS_TENANT_ID, MS_REDIRECT_URI. All optional while the
    # provider is `mock`; all required, and checked at startup, when it is `graph`.
    ms_client_id: str | None = None
    ms_client_secret: SecretStr | None = None
    ms_tenant_id: str | None = None
    ms_redirect_uri: str | None = None

    # Test-only address overrides (M7-B9, decision 1). Env: MS_AUTHORITY_URL and MS_GRAPH_BASE_URL.
    # Unset (the default) means the real Microsoft addresses. They exist so the browser journey can
    # point the backend at a local fake Microsoft; the app refuses to start with either set when
    # APP_ENV=production, so they can never redirect real tokens.
    ms_authority_url: str | None = None
    ms_graph_base_url: str | None = None

    # Key that encrypts the stored Microsoft refresh tokens (env: MAIL_TOKEN_ENCRYPTION_KEY), a
    # Fernet key (32 url-safe base64 bytes). MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS is optional and
    # only set during a key rotation so tokens written under the old key can still be read
    # (T-471 decision 7). Never stored in the database or Git, never logged.
    mail_token_encryption_key: SecretStr | None = None
    mail_token_encryption_key_previous: SecretStr | None = None
    # Version number of the current key (env: MAIL_TOKEN_ENCRYPTION_KEY_VERSION, M7-A1). Each stored
    # token records the version that wrote it; the previous key is version minus 1. To rotate: set
    # PREVIOUS to the old key, raise this by 1, re-encrypt, then remove PREVIOUS.
    mail_token_encryption_key_version: int = Field(default=1, ge=1)

    @field_validator(
        "ms_client_id",
        "ms_client_secret",
        "ms_tenant_id",
        "ms_redirect_uri",
        "ms_authority_url",
        "ms_graph_base_url",
        "mail_token_encryption_key",
        "mail_token_encryption_key_previous",
        mode="before",
    )
    @classmethod
    def _blank_microsoft_setting_is_unset(cls, value: object) -> object:
        """Treat a blank or whitespace-only value as unset, so an empty .env entry is harmless."""
        if isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("mail_token_encryption_key_version", mode="before")
    @classmethod
    def _blank_key_version_is_default(cls, value: object) -> object:
        """A blank .env entry means "not set", so the version falls back to 1 instead of failing."""
        if isinstance(value, str) and not value.strip():
            return 1
        return value

    # Email open tracking (env: OPEN_TRACKING_ENABLED, OPEN_TRACKING_BASE_URL,
    # OPEN_TRACKING_SECRET).
    # Option A (T-629): the signature logo of every email points at
    # "<base URL>/t/o/<signed token>.png"; each load of that image records one open. Off by
    # default. When on, the base URL (public https origin of this API, no path) and a secret of at
    # least OPEN_TRACKING_SECRET_MIN_LENGTH characters are required, checked at startup. The secret
    # signs the tokens, so rotating it makes every logo link already sent stop being counted.
    open_tracking_enabled: bool = False
    open_tracking_base_url: str | None = None
    open_tracking_secret: SecretStr | None = None

    @field_validator("open_tracking_base_url", "open_tracking_secret", mode="before")
    @classmethod
    def _blank_open_tracking_setting_is_unset(cls, value: object) -> object:
        """Treat a blank or whitespace-only value as unset, so an empty .env entry is harmless."""
        if isinstance(value, str):
            return value.strip() or None
        return value

    # hide_input_in_errors: a failed startup check would otherwise print every raw input value in
    # the error text, including the Microsoft client secret, the encryption keys and the database
    # password. The messages still name the failing variable.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    @model_validator(mode="after")
    def _refuse_microsoft_overrides_in_production(self) -> "Settings":
        """Refuse the test-only Microsoft address overrides when APP_ENV=production.

        Raises:
            ValueError: If MS_AUTHORITY_URL or MS_GRAPH_BASE_URL is set in production.
        """
        if self.app_env == PRODUCTION_ENV and (self.ms_authority_url or self.ms_graph_base_url):
            raise ValueError(
                "MS_AUTHORITY_URL and MS_GRAPH_BASE_URL are test-only and not allowed "
                "when APP_ENV=production"
            )
        return self

    @model_validator(mode="after")
    def _validate_open_tracking_settings(self) -> "Settings":
        """Fail fast when OPEN_TRACKING_ENABLED=true and the tracker address or secret is unusable.

        Nothing is checked while tracking is off. The base URL must be https because the logo is
        only accepted as an https image address (company_rules.validate_logo_url) and mail clients
        block plain-http images; the error names the variable and never prints the secret.

        Raises:
            ValueError: If the base URL or secret is missing, the base URL is not an https origin
                (no path, query, fragment or credentials), or the secret is too short.
        """
        if not self.open_tracking_enabled:
            return self
        if self.open_tracking_base_url is None or self.open_tracking_secret is None:
            raise ValueError(
                "OPEN_TRACKING_ENABLED=true requires OPEN_TRACKING_BASE_URL "
                "and OPEN_TRACKING_SECRET"
            )
        parts = urlsplit(self.open_tracking_base_url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path.strip("/")
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                "OPEN_TRACKING_BASE_URL must be an https origin only (no path, query, fragment "
                "or credentials)"
            )
        if len(self.open_tracking_secret.get_secret_value()) < OPEN_TRACKING_SECRET_MIN_LENGTH:
            raise ValueError(
                "OPEN_TRACKING_SECRET must be at least "
                f"{OPEN_TRACKING_SECRET_MIN_LENGTH} characters"
            )
        return self

    @model_validator(mode="after")
    def _validate_graph_settings(self) -> "Settings":
        """Fail fast when MAIL_PROVIDER=graph and the Microsoft settings are missing or malformed.

        In `mock` mode nothing is checked, so a machine without Microsoft credentials still
        starts. The error names the missing variables but never prints a secret value.

        Raises:
            ValueError: If a required Microsoft setting is missing, the redirect URI is not an
                http(s) URL with a host (https in production), or an encryption key is not a
                valid Fernet key.
        """
        if self.mail_provider != MailProvider.GRAPH:
            return self
        missing = [name.upper() for name in GRAPH_REQUIRED_SETTINGS if getattr(self, name) is None]
        if missing:
            raise ValueError(f"MAIL_PROVIDER=graph requires: {', '.join(missing)}")
        assert self.ms_redirect_uri is not None  # narrowed by the missing-check above
        parts = urlsplit(self.ms_redirect_uri)
        if parts.scheme not in ALLOWED_ORIGIN_SCHEMES or not parts.hostname:
            raise ValueError("MS_REDIRECT_URI must be an http(s) URL that includes a host")
        # Microsoft allows plain http only for localhost; production must use https.
        if self.app_env == PRODUCTION_ENV and parts.scheme != "https":
            raise ValueError("MS_REDIRECT_URI must use https when APP_ENV=production")
        if self.mail_token_encryption_key_previous is not None and (
            self.mail_token_encryption_key_version < 2
        ):
            # The previous key is version minus 1, so version 1 can have no previous key.
            raise ValueError(
                "MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS requires MAIL_TOKEN_ENCRYPTION_KEY_VERSION >= 2"
            )
        for name in ("mail_token_encryption_key", "mail_token_encryption_key_previous"):
            key = getattr(self, name)
            if key is None:
                continue
            try:
                Fernet(key.get_secret_value())
            except ValueError as error:
                # The message names the variable only; the key itself is never echoed.
                raise ValueError(
                    f"{name.upper()} must be a Fernet key (32 url-safe base64-encoded bytes)"
                ) from error
        return self

    @model_validator(mode="after")
    def _validate_session_and_origin(self) -> "Settings":
        """Check frontend_origin shape and enforce HTTPS-only cookies/origin in production.

        Raises:
            ValueError: If frontend_origin is not a bare http(s) origin, or if production
                runs with insecure cookies or a non-https frontend origin.
        """
        parts = urlsplit(self.frontend_origin)
        if parts.scheme not in ALLOWED_ORIGIN_SCHEMES or not parts.hostname:
            raise ValueError(
                "FRONTEND_ORIGIN must start with http:// or https:// and include a host, "
                f"got {self.frontend_origin!r}"
            )
        # Credentials (user:pass@host) never belong in an origin and could leak into logs.
        if parts.username is not None or parts.password is not None:
            raise ValueError("FRONTEND_ORIGIN must not contain credentials (user@host)")
        # A trailing slash counts as a path: an origin must match the browser's Origin header.
        if parts.path or parts.query or parts.fragment:
            raise ValueError(
                "FRONTEND_ORIGIN must be an origin only (no path, trailing slash, query or "
                f"fragment), got {self.frontend_origin!r}"
            )
        if self.app_env == PRODUCTION_ENV:
            if not self.session_cookie_secure:
                raise ValueError("SESSION_COOKIE_SECURE must be true when APP_ENV=production")
            if parts.scheme != "https":
                raise ValueError("FRONTEND_ORIGIN must use https when APP_ENV=production")
        return self

    @property
    def psycopg_conninfo(self) -> str:
        """Plain libpq URL (no SQLAlchemy driver suffix), used by Procrastinate."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide Settings, built once and cached.

    Raises:
        pydantic.ValidationError: If required settings are missing or invalid.
    """
    return Settings()  # raises ValidationError if DATABASE_URL is missing
