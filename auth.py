"""
Supabase authentication + session dependency for the dashboard.

Required env vars:
    SUPABASE_URL  — e.g. https://xxxx.supabase.co
    SUPABASE_KEY  — anon/public key
    SESSION_SECRET — random string, e.g. `openssl rand -hex 32`
"""
import os
from fastapi import Request
from supabase import create_client, Client

SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")

_supabase: Client | None = None


def _get_supabase() -> Client:
    global _supabase
    if _supabase is None:
        if not SUPABASE_URL or not SUPABASE_KEY:
            raise RuntimeError("SUPABASE_URL and SUPABASE_KEY must be set in .env")
        _supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
    return _supabase


def login_with_password(email: str, password: str) -> bool:
    """Returns True if Supabase accepts the credentials, False otherwise."""
    # DEV BYPASS: if Supabase is not configured, accept a hardcoded test account
    if not SUPABASE_URL or not SUPABASE_KEY:
        return email == "admin@test.com" and password == "test"
    try:
        resp = _get_supabase().auth.sign_in_with_password({"email": email, "password": password})
        return resp.user is not None
    except Exception:
        return False


def signup_with_password(email: str, password: str) -> tuple[bool, str]:
    """
    Create a Supabase user. Returns (success, error_message).
    In dev (no Supabase configured), always succeeds.
    """
    if not SUPABASE_URL or not SUPABASE_KEY:
        return True, ""
    try:
        resp = _get_supabase().auth.sign_up({"email": email, "password": password})
        if resp.user is None:
            return False, "Sign-up failed. Try a different email."
        return True, ""
    except Exception as e:
        msg = str(e)
        if "already registered" in msg.lower() or "already exists" in msg.lower():
            return False, "An account with that email already exists."
        return False, "Sign-up failed. Please try again."


def require_login(request: Request) -> dict | None:
    """
    Returns the current shop dict if the session is valid, None otherwise.
    Each protected route calls this and redirects if None is returned.
    """
    from database import get_shop_by_id
    shop_id = request.session.get("shop_id")
    if not shop_id:
        return None
    return get_shop_by_id(int(shop_id))
