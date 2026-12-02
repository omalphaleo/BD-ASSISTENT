"""add the Retail industry profile and fill the default industry guidance

Schema change: widens ck_industry_profiles_key_valid to allow 'retail'. Data change: creates the
Retail profile if missing and, for Manufacturing, Real Estate, Retail and General, writes the
approved default guidance (T-203) but only into a profile whose five guidance texts are all still
empty, so nothing an admin wrote is overwritten. Each filled profile gets the next config_versions
snapshot so it shows in "Show history". Needed because the seed script is run by hand and an
existing database would otherwise keep empty industry profiles and have no Retail.

Risks:
- Locking: a CHECK constraint swap on a tiny table (a few rows); the table scan is instant.
- Data: only empty profiles are filled; edited ones are left alone. Idempotent on a re-run.
- Reversibility: downgrade() removes the Retail profile (and its versions) and restores the old
  constraint; it FAILS if any other row still uses 'retail'. The filled guidance of the other
  industries is left in place because it cannot be told apart from later admin edits.
- created_at / updated_at use the database clock: migrations run outside the app (core.clock).
- Never edit this migration after it is applied; further changes need a new migration.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-01
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KEYS = ("manufacturing", "real_estate", "hospitality", "healthcare", "it_services", "general")
NEW_KEYS = (
    "manufacturing",
    "real_estate",
    "retail",
    "hospitality",
    "healthcare",
    "it_services",
    "general",
)
FIELDS = ("pain_points", "offerings", "tone", "avoid", "example_phrases")
CONSTRAINT = "ck_industry_profiles_key_valid"

# Must equal app.content.defaults.DEFAULT_INDUSTRY_PROFILES (a migration must not import app code
# that may change later).
DEFAULTS: dict[str, dict[str, str]] = {'manufacturing': {'name': 'Manufacturing',
                   'pain_points': 'Leads, RFQs, and enquiries scattered across teams; no '
                                  'pipeline visibility or reliable forecasting; manual '
                                  'follow-ups and approvals; disconnected ERP systems.',
                   'offerings': 'Salesforce CRM for leads, RFQs, and opportunities; pipeline '
                                'visibility and forecasting; workflow automation; real-time '
                                'dashboards; ERP integration.',
                   'tone': 'Professional, polite, and consultative. Semi-formal, concise, with '
                           'a soft call to action.',
                   'avoid': 'Pushy language, Salesforce jargon, guaranteed results or ROI '
                            'claims, implying ERP replacement, mentioning competitors.',
                   'example_phrases': 'Are you getting full visibility into your manufacturing '
                                      'sales pipeline?\n'
                                      'Salesforce can help bring these processes into one '
                                      'platform.\n'
                                      'Would you be open to a brief 15-minute discovery '
                                      'discussion next week?'},
 'real_estate': {'name': 'Real Estate',
                 'pain_points': 'Property inquiries and leads scattered across channels; poor '
                                'tracking of buyer journeys, brokers, and inventory; slow '
                                'follow-ups; limited visibility into bookings and team '
                                'performance.',
                 'offerings': 'Salesforce CRM for inquiries, leads, and buyer journeys; '
                              'centralized customer, broker, and project management; pipeline '
                              'and bookings visibility; automated reminders and lead '
                              'assignment; reporting and insights.',
                 'tone': 'Professional, friendly, and consultative. Semi-formal, concise, with '
                         'a soft call to action.',
                 'avoid': 'Pushy language, Salesforce jargon, guaranteed results or ROI '
                          'claims, long feature lists, mentioning competitors.',
                 'example_phrases': 'Exploring Salesforce CRM for your real estate business.\n'
                                    'Streamline sales and customer management using Salesforce '
                                    'CRM.\n'
                                    'Respond faster and close deals more efficiently.\n'
                                    'Happy to schedule a quick 15-minute discussion to '
                                    'understand your current process.'},
 'retail': {'name': 'Retail',
            'pain_points': 'Fragmented customer data; manual order tracking; limited inventory '
                           'visibility; delayed follow-ups; poor coordination across sales, '
                           'operations, and supply chain.',
            'offerings': 'Salesforce for end-to-end visibility (lead, order, inventory, '
                         'delivery); centralized customer, vendor, and partner data; inventory '
                         'and order management; automated follow-ups and approvals; real-time '
                         'sales and store dashboards; scalability across locations and '
                         'channels.',
            'tone': 'Professional, friendly, and consultative. Semi-formal, concise, with a '
                    'soft call to action.',
            'avoid': 'Pushy language, Salesforce jargon, guaranteed results or ROI claims, '
                     'long feature lists, mentioning competitors.',
            'example_phrases': 'Still exploring ways to improve sales visibility?\n'
                               'Streamline sales operations, improve inventory visibility, and '
                               'enhance customer experience.\n'
                               'Bring everything into one centralized platform.\n'
                               "I'd love to understand how you're currently managing your "
                               'sales and operations.\n'
                               'Would you be open to a quick 15-20 minute conversation next '
                               'week?'},
 'general': {'name': 'General',
             'pain_points': 'Scattered data; manual tracking; limited visibility into sales '
                            'activities; missed follow-ups.',
             'offerings': 'Salesforce for end-to-end sales cycle visibility; unified customer, '
                          'partner, and internal data; automated follow-ups and processes; '
                          'real-time pipeline and performance tracking; scalable setup for '
                          'growth.',
             'tone': 'Professional, polite, and consultative. Semi-formal, concise, with a '
                     'soft call to action.',
             'avoid': 'Pushy language, Salesforce jargon, guaranteed results or ROI claims, '
                      'long feature lists, mentioning competitors.',
             'example_phrases': 'Improving sales visibility and 360° customer experience with '
                                'Salesforce.\n'
                                'Improve sales visibility, process efficiency, and team '
                                'coordination.\n'
                                "I'd be glad to understand how you're currently managing your "
                                'sales and operations.\n'
                                'Would you be open to a quick 15-20 minute conversation?'}}


def _in_list(keys: Sequence[str]) -> str:
    """The CHECK expression limiting key to the given constant values."""
    return "key IN (" + ", ".join(f"'{key}'" for key in keys) + ")"


def upgrade() -> None:
    """Allow 'retail', create Retail if missing, and fill the still-empty default profiles."""
    op.drop_constraint(CONSTRAINT, "industry_profiles", type_="check")
    op.create_check_constraint(CONSTRAINT, "industry_profiles", _in_list(NEW_KEYS))
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT INTO industry_profiles (id, key, name, pain_points, offerings, tone, avoid, "
            "example_phrases, created_at, updated_at) SELECT gen_random_uuid(), 'retail', "
            "'Retail', '', '', '', '', '', now(), now() "
            "WHERE NOT EXISTS (SELECT 1 FROM industry_profiles WHERE key = 'retail')"
        )
    )
    for key, texts in DEFAULTS.items():
        row = bind.execute(
            sa.text(
                "SELECT id FROM industry_profiles WHERE key = :key AND pain_points = '' "
                "AND offerings = '' AND tone = '' AND avoid = '' AND example_phrases = ''"
            ),
            {"key": key},
        ).first()
        if row is None:
            continue  # Missing (seed will create it) or already written by an admin.
        bind.execute(
            sa.text(
                "UPDATE industry_profiles SET pain_points = :pain_points, offerings = :offerings, "
                "tone = :tone, avoid = :avoid, example_phrases = :example_phrases, "
                "updated_at = now() WHERE id = :id"
            ),
            {**{field: texts[field] for field in FIELDS}, "id": row.id},
        )
        snapshot = {"key": key, "name": texts["name"], **{field: texts[field] for field in FIELDS}}
        bind.execute(
            sa.text(
                "INSERT INTO config_versions (config_type, config_id, version_number, snapshot, "
                "created_by, created_at) VALUES ('industry_profile', :id, "
                "COALESCE((SELECT MAX(version_number) FROM config_versions "
                "WHERE config_type = 'industry_profile' AND config_id = :id), 0) + 1, "
                "CAST(:snapshot AS jsonb), NULL, now())"
            ),
            {"id": row.id, "snapshot": json.dumps(snapshot)},
        )


def downgrade() -> None:
    """Remove Retail and its versions, then restore the old key constraint."""
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM config_versions WHERE config_type = 'industry_profile' AND config_id IN "
            "(SELECT id FROM industry_profiles WHERE key = 'retail')"
        )
    )
    bind.execute(sa.text("DELETE FROM industry_profiles WHERE key = 'retail'"))
    op.drop_constraint(CONSTRAINT, "industry_profiles", type_="check")
    op.create_check_constraint(CONSTRAINT, "industry_profiles", _in_list(OLD_KEYS))
