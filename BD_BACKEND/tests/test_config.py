"""Tests for app.config.Settings: required values, derived URL and session/origin rules.

Needed so configuration problems (missing DATABASE_URL, malformed FRONTEND_ORIGIN, unsafe
production cookie settings) are proven to fail at startup instead of at run time.
Settings(_env_file=None) is used throughout so a developer's local .env cannot affect results.
"""

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app.config import MailProvider, Settings


def test_missing_database_url_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """No DATABASE_URL in the environment: Settings raises ValidationError."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_psycopg_conninfo_strips_driver_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    """A postgresql+psycopg:// URL becomes a plain postgresql:// URL for Procrastinate."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h:5432/d")
    assert Settings(_env_file=None).psycopg_conninfo == "postgresql://u:p@h:5432/d"


# --- Session / cookie / frontend-origin settings ---

# Every environment variable the session tests set; base_env clears them so a value exported
# in the developer's shell cannot change the expected defaults.
SESSION_ENV_VARS = (
    "APP_ENV",
    "SESSION_LIFETIME_HOURS",
    "SESSION_COOKIE_NAME",
    "SESSION_COOKIE_SECURE",
    "FRONTEND_ORIGIN",
)


@pytest.fixture
def base_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Set DATABASE_URL and clear all session-related variables for a clean environment."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h:5432/d")
    for name in SESSION_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    # A developer's own environment may set MAIL_PROVIDER=graph; these tests assume mock mode.
    monkeypatch.delenv("MAIL_PROVIDER", raising=False)
    return monkeypatch


def test_session_defaults(base_env: pytest.MonkeyPatch) -> None:
    """No overrides: lifetime 12h, cookie bd_session, secure on, localhost:3000 origin."""
    settings = Settings(_env_file=None)
    assert settings.session_lifetime_hours == 12
    assert settings.session_cookie_name == "bd_session"
    assert settings.session_cookie_secure is True
    assert settings.frontend_origin == "http://localhost:3000"


def test_session_settings_overridable_from_env(base_env: pytest.MonkeyPatch) -> None:
    """Each session setting is read from its environment variable."""
    base_env.setenv("SESSION_LIFETIME_HOURS", "4")
    base_env.setenv("SESSION_COOKIE_NAME", "custom_sid")
    base_env.setenv("SESSION_COOKIE_SECURE", "false")
    base_env.setenv("FRONTEND_ORIGIN", "https://bd.example.com")
    settings = Settings(_env_file=None)
    assert settings.session_lifetime_hours == 4
    assert settings.session_cookie_name == "custom_sid"
    assert settings.session_cookie_secure is False
    assert settings.frontend_origin == "https://bd.example.com"


@pytest.mark.parametrize("hours", ["0", "-1"])
def test_non_positive_session_lifetime_rejected(base_env: pytest.MonkeyPatch, hours: str) -> None:
    """Lifetime of 0 or a negative number is rejected."""
    base_env.setenv("SESSION_LIFETIME_HOURS", hours)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_empty_cookie_name_rejected(base_env: pytest.MonkeyPatch) -> None:
    """An empty SESSION_COOKIE_NAME is rejected."""
    base_env.setenv("SESSION_COOKIE_NAME", "")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:3000/",  # trailing slash counts as a path
        "https://bd.example.com/app",  # path
        "https://bd.example.com?x=1",  # query
        "bd.example.com",  # missing scheme
        "https://user@bd.example.com",  # credentials (username only)
        "https://user:pw@bd.example.com",  # credentials (username and password)
    ],
)
def test_malformed_frontend_origin_rejected(base_env: pytest.MonkeyPatch, origin: str) -> None:
    """Origins with a trailing slash, path, query, no scheme or credentials are rejected."""
    base_env.setenv("FRONTEND_ORIGIN", origin)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_frontend_origin_with_port_accepted(base_env: pytest.MonkeyPatch) -> None:
    """A valid origin with a port loads unchanged."""
    base_env.setenv("FRONTEND_ORIGIN", "http://localhost:8080")
    assert Settings(_env_file=None).frontend_origin == "http://localhost:8080"


def test_production_rejects_insecure_cookie(base_env: pytest.MonkeyPatch) -> None:
    """Production with SESSION_COOKIE_SECURE=false is rejected."""
    base_env.setenv("APP_ENV", "production")
    base_env.setenv("FRONTEND_ORIGIN", "https://bd.example.com")
    base_env.setenv("SESSION_COOKIE_SECURE", "false")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_production_rejects_http_origin(base_env: pytest.MonkeyPatch) -> None:
    """Production with an http:// frontend origin is rejected."""
    base_env.setenv("APP_ENV", "production")
    base_env.setenv("FRONTEND_ORIGIN", "http://bd.example.com")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_production_with_secure_cookie_and_https_origin_loads(base_env: pytest.MonkeyPatch) -> None:
    """Production with secure cookies and an https origin loads."""
    base_env.setenv("APP_ENV", "production")
    base_env.setenv("FRONTEND_ORIGIN", "https://bd.example.com")
    settings = Settings(_env_file=None)
    assert settings.session_cookie_secure is True


def test_development_allows_insecure_cookie_and_http_origin(base_env: pytest.MonkeyPatch) -> None:
    """Development with SESSION_COOKIE_SECURE=false and an http origin is accepted."""
    base_env.setenv("APP_ENV", "development")
    base_env.setenv("SESSION_COOKIE_SECURE", "false")
    base_env.setenv("FRONTEND_ORIGIN", "http://localhost:3000")
    assert Settings(_env_file=None).session_cookie_secure is False


# --- Staff-invite fallback sender (A7, T-470) ---


def test_system_sender_email_is_unset_by_default(base_env: pytest.MonkeyPatch) -> None:
    """No SYSTEM_SENDER_EMAIL: the setting is None (no fallback sender)."""
    base_env.delenv("SYSTEM_SENDER_EMAIL", raising=False)
    assert Settings(_env_file=None).system_sender_email is None


@pytest.mark.parametrize("raw", ["", "   "])
def test_blank_system_sender_email_is_treated_as_unset(
    base_env: pytest.MonkeyPatch, raw: str
) -> None:
    """A blank value (an empty .env or compose entry) reads as unset, not as an error."""
    base_env.setenv("SYSTEM_SENDER_EMAIL", raw)
    assert Settings(_env_file=None).system_sender_email is None


def test_system_sender_email_is_read_and_trimmed(base_env: pytest.MonkeyPatch) -> None:
    """A valid address is accepted and surrounding spaces are removed."""
    base_env.setenv("SYSTEM_SENDER_EMAIL", " no-reply@example.com ")
    assert Settings(_env_file=None).system_sender_email == "no-reply@example.com"


def test_system_sender_email_without_at_sign_fails_fast(base_env: pytest.MonkeyPatch) -> None:
    """A typo (no @) stops startup instead of failing at the first invite."""
    base_env.setenv("SYSTEM_SENDER_EMAIL", "not-an-address")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


# --- Alert-email sender mailbox (T-626) ---


def test_notification_mailbox_address_defaults_unset_and_reads_a_valid_address(
    base_env: pytest.MonkeyPatch,
) -> None:
    """Unset or blank means None; a valid address is trimmed; one without @ fails fast."""
    base_env.delenv("NOTIFICATION_MAILBOX_ADDRESS", raising=False)
    assert Settings(_env_file=None).notification_mailbox_address is None
    base_env.setenv("NOTIFICATION_MAILBOX_ADDRESS", "  ")
    assert Settings(_env_file=None).notification_mailbox_address is None
    base_env.setenv("NOTIFICATION_MAILBOX_ADDRESS", " alerts@example.com ")
    assert Settings(_env_file=None).notification_mailbox_address == "alerts@example.com"
    base_env.setenv("NOTIFICATION_MAILBOX_ADDRESS", "alerts")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


# --- Mail provider and Microsoft settings (M7-A0, T-471) ---

MICROSOFT_ENV_VARS = (
    "MAIL_PROVIDER",
    "MS_CLIENT_ID",
    "MS_CLIENT_SECRET",
    "MS_TENANT_ID",
    "MS_REDIRECT_URI",
    "MAIL_TOKEN_ENCRYPTION_KEY",
    "MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS",
    "MAIL_TOKEN_ENCRYPTION_KEY_VERSION",
)


@pytest.fixture
def graph_env(base_env: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """A complete, valid MAIL_PROVIDER=graph environment; tests then break one thing at a time.

    The key is generated per run (never a real key) and the secret is a dummy string.
    """
    for name in MICROSOFT_ENV_VARS:
        base_env.delenv(name, raising=False)
    base_env.setenv("MAIL_PROVIDER", "graph")
    base_env.setenv("MS_CLIENT_ID", "00000000-0000-0000-0000-000000000000")
    base_env.setenv("MS_CLIENT_SECRET", "dummy-secret")
    base_env.setenv("MS_TENANT_ID", "11111111-1111-1111-1111-111111111111")
    base_env.setenv("MS_REDIRECT_URI", "http://localhost:8000/mailboxes/callback")
    base_env.setenv("MAIL_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    return base_env


def test_mail_provider_defaults_to_mock_without_microsoft_settings(
    base_env: pytest.MonkeyPatch,
) -> None:
    """No mail variables: the provider is mock and every Microsoft setting is unset."""
    for name in MICROSOFT_ENV_VARS:
        base_env.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    assert settings.mail_provider == MailProvider.MOCK
    assert settings.ms_client_id is None
    assert settings.mail_token_encryption_key is None


def test_blank_microsoft_settings_are_unset_in_mock_mode(base_env: pytest.MonkeyPatch) -> None:
    """Empty .env entries (as in .env.example) are read as unset and do not break startup."""
    for name in MICROSOFT_ENV_VARS:
        base_env.setenv(name, "")
    base_env.setenv("MAIL_PROVIDER", "mock")
    settings = Settings(_env_file=None)
    assert settings.ms_client_secret is None
    assert settings.mail_token_encryption_key_previous is None


def test_graph_provider_with_all_settings_starts(graph_env: pytest.MonkeyPatch) -> None:
    """A complete graph configuration is accepted and the secret stays out of repr."""
    settings = Settings(_env_file=None)
    assert settings.mail_provider == MailProvider.GRAPH
    assert "dummy-secret" not in repr(settings)


@pytest.mark.parametrize(
    "missing",
    [
        "MS_CLIENT_ID",
        "MS_CLIENT_SECRET",
        "MS_TENANT_ID",
        "MS_REDIRECT_URI",
        "MAIL_TOKEN_ENCRYPTION_KEY",
    ],
)
def test_graph_provider_fails_fast_when_a_setting_is_missing(
    graph_env: pytest.MonkeyPatch, missing: str
) -> None:
    """Each required Microsoft setting is checked at startup and named in the error."""
    graph_env.delenv(missing)
    with pytest.raises(ValidationError, match=missing):
        Settings(_env_file=None)


def test_graph_provider_rejects_a_malformed_redirect_uri(graph_env: pytest.MonkeyPatch) -> None:
    """A redirect URI without a scheme and host stops startup."""
    graph_env.setenv("MS_REDIRECT_URI", "localhost:8000/callback")
    with pytest.raises(ValidationError, match="MS_REDIRECT_URI"):
        Settings(_env_file=None)


def test_graph_provider_requires_https_redirect_in_production(
    graph_env: pytest.MonkeyPatch,
) -> None:
    """APP_ENV=production with an http redirect URI stops startup."""
    graph_env.setenv("APP_ENV", "production")
    graph_env.setenv("SESSION_COOKIE_SECURE", "true")
    graph_env.setenv("FRONTEND_ORIGIN", "https://bd.example.com")
    with pytest.raises(ValidationError, match="MS_REDIRECT_URI"):
        Settings(_env_file=None)


def test_graph_provider_rejects_an_invalid_encryption_key_without_echoing_it(
    graph_env: pytest.MonkeyPatch,
) -> None:
    """A key that is not a Fernet key fails fast; the error never contains the key."""
    graph_env.setenv("MAIL_TOKEN_ENCRYPTION_KEY", "not-a-fernet-key")
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)
    assert "MAIL_TOKEN_ENCRYPTION_KEY" in str(caught.value)
    assert "not-a-fernet-key" not in str(caught.value).replace("MAIL_TOKEN_ENCRYPTION_KEY", "")


def test_graph_provider_validates_the_previous_key_too(graph_env: pytest.MonkeyPatch) -> None:
    """The optional previous key (used during rotation) must also be a valid Fernet key."""
    graph_env.setenv("MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS", "bad")
    graph_env.setenv("MAIL_TOKEN_ENCRYPTION_KEY_VERSION", "2")
    with pytest.raises(ValidationError, match="MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS"):
        Settings(_env_file=None)


def test_key_version_defaults_to_one(graph_env: pytest.MonkeyPatch) -> None:
    """No MAIL_TOKEN_ENCRYPTION_KEY_VERSION: the current key is version 1."""
    assert Settings(_env_file=None).mail_token_encryption_key_version == 1


def test_key_version_below_one_is_rejected(graph_env: pytest.MonkeyPatch) -> None:
    """A key version of 0 stops startup (versions start at 1)."""
    graph_env.setenv("MAIL_TOKEN_ENCRYPTION_KEY_VERSION", "0")
    with pytest.raises(ValidationError, match="mail_token_encryption_key_version"):
        Settings(_env_file=None)


def test_previous_key_requires_version_two_or_more(graph_env: pytest.MonkeyPatch) -> None:
    """A previous key with version 1 is contradictory (it would be version 0) and fails fast."""
    graph_env.setenv("MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS", Fernet.generate_key().decode())
    with pytest.raises(ValidationError, match="KEY_VERSION >= 2"):
        Settings(_env_file=None)


def test_previous_key_with_version_two_is_accepted(graph_env: pytest.MonkeyPatch) -> None:
    """During a rotation (version 2 plus a previous key) the configuration is valid."""
    graph_env.setenv("MAIL_TOKEN_ENCRYPTION_KEY_PREVIOUS", Fernet.generate_key().decode())
    graph_env.setenv("MAIL_TOKEN_ENCRYPTION_KEY_VERSION", "2")
    assert Settings(_env_file=None).mail_token_encryption_key_version == 2


# --- Test-only Microsoft address overrides (M7-B9) -----------------------------------------------


def test_microsoft_address_overrides_default_to_the_real_addresses(
    base_env: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unset (or blank) overrides leave the real Microsoft addresses in use."""
    from app.mail import graph_client

    base_env.setenv("MS_AUTHORITY_URL", "  ")
    settings = Settings(_env_file=None)
    assert settings.ms_authority_url is None and settings.ms_graph_base_url is None
    monkeypatch.setattr(graph_client, "get_settings", lambda: settings)
    assert graph_client.graph_base_url() == "https://graph.microsoft.com/v1.0"
    assert graph_client.authority_url() == "https://login.microsoftonline.com"


def test_microsoft_address_overrides_are_used_without_a_trailing_slash(
    base_env: pytest.MonkeyPatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In development the overrides replace both addresses, trimmed of a trailing slash."""
    from app.mail import graph_client

    base_env.setenv("MS_AUTHORITY_URL", "http://localhost:9100/")
    base_env.setenv("MS_GRAPH_BASE_URL", "http://localhost:9100/graph/")
    settings = Settings(_env_file=None)
    monkeypatch.setattr(graph_client, "get_settings", lambda: settings)
    assert graph_client.authority_url() == "http://localhost:9100"
    assert graph_client.graph_base_url() == "http://localhost:9100/graph"


@pytest.mark.parametrize("name", ["MS_AUTHORITY_URL", "MS_GRAPH_BASE_URL"])
def test_production_refuses_a_microsoft_address_override(
    base_env: pytest.MonkeyPatch, name: str
) -> None:
    """Production with either test-only override set fails fast (tokens can't be redirected)."""
    base_env.setenv("APP_ENV", "production")
    base_env.setenv("FRONTEND_ORIGIN", "https://bd.example.com")
    base_env.setenv(name, "http://localhost:9100")
    with pytest.raises(ValidationError, match="test-only"):
        Settings(_env_file=None)
