"""
Postgres persistence for multi-tenant barbershop agent.
"""
import json
import os
import psycopg2
import psycopg2.extras
from contextlib import contextmanager
from datetime import datetime

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://localhost/barbershop")


@contextmanager
def get_db():
    conn = psycopg2.connect(DATABASE_URL)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS shops (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    timezone TEXT NOT NULL DEFAULT 'America/New_York',
                    open_hour INTEGER NOT NULL DEFAULT 9,
                    close_hour INTEGER NOT NULL DEFAULT 18,
                    slot_minutes INTEGER NOT NULL DEFAULT 30,
                    twilio_number TEXT UNIQUE NOT NULL,
                    google_calendar_id TEXT NOT NULL DEFAULT 'primary',
                    google_token_b64 TEXT,
                    google_credentials_json TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS barbers (
                    id SERIAL PRIMARY KEY,
                    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    active BOOLEAN NOT NULL DEFAULT TRUE
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    id SERIAL PRIMARY KEY,
                    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    phone TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE INDEX IF NOT EXISTS idx_conversations_shop_phone
                    ON conversations (shop_id, phone);

                CREATE TABLE IF NOT EXISTS sent_reminders (
                    event_id TEXT NOT NULL,
                    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (event_id, shop_id)
                );
            """)
            # Sprint 3 migration — safe to run repeatedly
            cur.execute("""
                ALTER TABLE shops ADD COLUMN IF NOT EXISTS owner_email TEXT;
            """)
            # Sprint 4 migrations — safe to run repeatedly
            cur.execute("""
                ALTER TABLE shops ADD COLUMN IF NOT EXISTS stripe_customer_id TEXT;
                ALTER TABLE shops ADD COLUMN IF NOT EXISTS stripe_subscription_id TEXT;
                ALTER TABLE shops ADD COLUMN IF NOT EXISTS subscription_status TEXT NOT NULL DEFAULT 'trialing';
                ALTER TABLE shops ADD COLUMN IF NOT EXISTS subscription_tier TEXT;
                ALTER TABLE shops ADD COLUMN IF NOT EXISTS trial_ends_at TIMESTAMPTZ DEFAULT NOW() + INTERVAL '14 days';
            """)
            # Sprint 6 migrations — safe to run repeatedly
            cur.execute("""
                ALTER TABLE shops ADD COLUMN IF NOT EXISTS slug TEXT UNIQUE;
            """)

            # Sprint 5 migrations — safe to run repeatedly
            cur.execute("""
                ALTER TABLE shops ADD COLUMN IF NOT EXISTS google_review_url TEXT;

                CREATE TABLE IF NOT EXISTS sent_followups (
                    event_id TEXT NOT NULL,
                    shop_id  INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    sent_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (event_id, shop_id)
                );

                CREATE TABLE IF NOT EXISTS waitlist (
                    id             SERIAL PRIMARY KEY,
                    shop_id        INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
                    phone          TEXT NOT NULL,
                    client_name    TEXT NOT NULL,
                    requested_date TEXT NOT NULL,
                    barber_name    TEXT,
                    created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    notified_at    TIMESTAMPTZ
                );
            """)


def _load_barbers(cur, shop_id: int) -> list[str]:
    cur.execute(
        "SELECT name FROM barbers WHERE shop_id = %s AND active = TRUE ORDER BY id",
        (shop_id,),
    )
    return [r["name"] for r in cur.fetchall()]


def get_shop_by_twilio_number(twilio_number: str) -> dict | None:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM shops WHERE twilio_number = %s", (twilio_number,))
            row = cur.fetchone()
            if not row:
                return None
            shop = dict(row)
            shop["barbers"] = _load_barbers(cur, shop["id"])
    return shop


def get_all_shops() -> list[dict]:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM shops")
            shops = [dict(r) for r in cur.fetchall()]
            for shop in shops:
                shop["barbers"] = _load_barbers(cur, shop["id"])
    return shops


def get_shop_by_id(shop_id: int) -> dict | None:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM shops WHERE id = %s", (shop_id,))
            row = cur.fetchone()
            if not row:
                return None
            shop = dict(row)
            shop["barbers"] = _load_barbers(cur, shop["id"])
    return shop


def get_shop_by_owner_email(email: str) -> dict | None:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM shops WHERE owner_email = %s", (email,))
            row = cur.fetchone()
            if not row:
                return None
            shop = dict(row)
            shop["barbers"] = _load_barbers(cur, shop["id"])
    return shop


def get_conversations_summary(shop_id: int) -> list[dict]:
    """Return one row per unique phone: message count + timestamp of last message."""
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""
                SELECT
                    phone,
                    COUNT(*) AS message_count,
                    MAX(created_at) AS last_message_at
                FROM conversations
                WHERE shop_id = %s
                GROUP BY phone
                ORDER BY MAX(created_at) DESC
            """, (shop_id,))
            return [dict(r) for r in cur.fetchall()]


def update_shop_settings(
    shop_id: int,
    name: str,
    timezone: str,
    open_hour: int,
    close_hour: int,
    slot_minutes: int,
    twilio_number: str | None = None,
    google_review_url: str | None = None,
) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE shops
                SET name = %s, timezone = %s, open_hour = %s, close_hour = %s, slot_minutes = %s,
                    twilio_number = COALESCE(NULLIF(%s, ''), twilio_number),
                    google_review_url = NULLIF(%s, '')
                WHERE id = %s
            """, (name, timezone, open_hour, close_hour, slot_minutes,
                  twilio_number, google_review_url, shop_id))


def set_shop_barbers(shop_id: int, names: list[str]) -> None:
    """Replace the active barber list for a shop (soft-deletes removed names)."""
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT name FROM barbers WHERE shop_id = %s AND active = TRUE",
                (shop_id,),
            )
            existing = {r["name"] for r in cur.fetchall()}

        with conn.cursor() as cur:
            to_deactivate = existing - set(names)
            if to_deactivate:
                cur.execute(
                    "UPDATE barbers SET active = FALSE WHERE shop_id = %s AND name = ANY(%s)",
                    (shop_id, list(to_deactivate)),
                )
            for name in names:
                if name not in existing:
                    cur.execute(
                        "INSERT INTO barbers (shop_id, name) VALUES (%s, %s)",
                        (shop_id, name),
                    )


def load_conversation(shop_id: int, phone: str) -> list:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT role, content FROM conversations WHERE shop_id = %s AND phone = %s ORDER BY id",
                (shop_id, phone),
            )
            rows = cur.fetchall()
    return [{"role": r["role"], "content": json.loads(r["content"])} for r in rows]


def append_message(shop_id: int, phone: str, role: str, content) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO conversations (shop_id, phone, role, content) VALUES (%s, %s, %s, %s)",
                (shop_id, phone, role, json.dumps(content)),
            )


def reminder_already_sent(event_id: str, shop_id: int) -> bool:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM sent_reminders WHERE event_id = %s AND shop_id = %s",
                (event_id, shop_id),
            )
            return cur.fetchone() is not None


def mark_reminder_sent(event_id: str, shop_id: int) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO sent_reminders (event_id, shop_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (event_id, shop_id),
            )


# ---------------------------------------------------------------------------
# Sprint 5 — waitlist + follow-up helpers
# ---------------------------------------------------------------------------

def add_to_waitlist(
    shop_id: int, client_name: str, phone: str, requested_date: str, barber_name: str | None = None
) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO waitlist (shop_id, phone, client_name, requested_date, barber_name)
                   VALUES (%s, %s, %s, %s, %s)""",
                (shop_id, phone, client_name, requested_date, barber_name),
            )


def get_pending_waitlist(shop_id: int) -> list[dict]:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """SELECT * FROM waitlist
                   WHERE shop_id = %s AND notified_at IS NULL
                   ORDER BY created_at""",
                (shop_id,),
            )
            return [dict(r) for r in cur.fetchall()]


def mark_waitlist_notified(waitlist_id: int) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE waitlist SET notified_at = NOW() WHERE id = %s",
                (waitlist_id,),
            )


def followup_already_sent(event_id: str, shop_id: int) -> bool:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM sent_followups WHERE event_id = %s AND shop_id = %s",
                (event_id, shop_id),
            )
            return cur.fetchone() is not None


def mark_followup_sent(event_id: str, shop_id: int) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO sent_followups (event_id, shop_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (event_id, shop_id),
            )


# ---------------------------------------------------------------------------
# Sprint 4 — Stripe helpers
# ---------------------------------------------------------------------------

def update_shop_stripe_customer(shop_id: int, customer_id: str) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE shops SET stripe_customer_id = %s WHERE id = %s",
                (customer_id, shop_id),
            )


def update_shop_subscription(shop_id: int, subscription_id: str, status: str, tier: str | None) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE shops
                   SET stripe_subscription_id = %s,
                       subscription_status = %s,
                       subscription_tier = %s
                   WHERE id = %s""",
                (subscription_id, status, tier, shop_id),
            )


def get_shop_by_subscription_id(subscription_id: str) -> dict | None:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM shops WHERE stripe_subscription_id = %s",
                (subscription_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            shop = dict(row)
            shop["barbers"] = _load_barbers(cur, shop["id"])
    return shop


def create_shop(
    name: str,
    owner_email: str,
    timezone: str,
    open_hour: int,
    close_hour: int,
    barber_names: list[str],
) -> int:
    """Create a new shop + initial barbers. Returns shop id."""
    import re
    slug_base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    with get_db() as conn:
        with conn.cursor() as cur:
            # Ensure unique slug
            cur.execute("SELECT slug FROM shops WHERE slug LIKE %s", (slug_base + "%",))
            existing_slugs = {r[0] for r in cur.fetchall()}
            slug = slug_base
            i = 2
            while slug in existing_slugs:
                slug = f"{slug_base}-{i}"
                i += 1

            cur.execute(
                """INSERT INTO shops
                       (name, owner_email, timezone, open_hour, close_hour,
                        slot_minutes, twilio_number, google_calendar_id, slug,
                        subscription_status, trial_ends_at)
                   VALUES (%s, %s, %s, %s, %s, 30, %s, 'primary', %s,
                           'trialing', NOW() + INTERVAL '14 days')
                   RETURNING id""",
                (name, owner_email, timezone, open_hour, close_hour,
                 f"pending-{slug}", slug),
            )
            shop_id = cur.fetchone()[0]

            for barber_name in barber_names:
                cur.execute(
                    "INSERT INTO barbers (shop_id, name) VALUES (%s, %s)",
                    (shop_id, barber_name),
                )
    return shop_id


def get_shop_by_slug(slug: str) -> dict | None:
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM shops WHERE slug = %s", (slug,))
            row = cur.fetchone()
            if not row:
                return None
            shop = dict(row)
            shop["barbers"] = _load_barbers(cur, shop["id"])
    return shop


def update_shop_token(shop_id: int, token_b64: str) -> None:
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE shops SET google_token_b64 = %s WHERE id = %s",
                (token_b64, shop_id),
            )
