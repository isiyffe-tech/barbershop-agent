"""
ElevenLabs Conversational AI — voice receptionist integration.

Routes
------
GET  /api/elevenlabs/token[/{shop_slug}]
    Returns a short-lived signed conversation token so the web widget
    never exposes the raw API key or agent ID to the browser.

POST /webhook/elevenlabs/tool[/{shop_slug}]
    ElevenLabs calls this when the voice agent needs to execute a tool
    (check_availability, book_appointment, etc.).
    Request body: {"tool_name": "...", "parameters": {...}, "conversation_id": "...", "call": {...}}
    Response:     {"result": "<plain string the AI reads aloud>"}

Setup checklist
---------------
1.  Set ELEVENLABS_API_KEY and ELEVENLABS_AGENT_ID in .env
2.  (Optional but recommended) set ELEVENLABS_WEBHOOK_SECRET in .env
    — copy the "Webhook secret" value from your agent's tool config on
      elevenlabs.io so requests are verified via HMAC-SHA256.
3.  In ElevenLabs dashboard → your agent → Tools, point every server tool's
    "Webhook URL" to:  https://<your-domain>/webhook/elevenlabs/tool/<shop_slug>
4.  Embed the widget in your landing page (see landing_pages/index.html).
    The widget's `signed-url` should point to /api/elevenlabs/token[/<shop_slug>].
"""

import hashlib
import hmac
import json
import os

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from billing import is_shop_active
from database import get_all_shops, get_shop_by_slug

router = APIRouter()

ELEVENLABS_API_KEY      = os.getenv("ELEVENLABS_API_KEY", "")
ELEVENLABS_AGENT_ID     = os.getenv("ELEVENLABS_AGENT_ID", "")
ELEVENLABS_WEBHOOK_SECRET = os.getenv("ELEVENLABS_WEBHOOK_SECRET", "")


# ---------------------------------------------------------------------------
# Signed token  (browser → server → ElevenLabs, no raw key in HTML)
# ---------------------------------------------------------------------------

@router.get("/api/elevenlabs/token")
@router.get("/api/elevenlabs/token/{shop_slug}")
async def get_conversation_token(shop_slug: str = None):
    """
    The web widget calls this URL to get a short-lived signed token.
    The agent ID and API key never leave the server.
    """
    if not ELEVENLABS_API_KEY or not ELEVENLABS_AGENT_ID:
        raise HTTPException(503, "ElevenLabs is not configured on this server.")

    if shop_slug:
        shop = get_shop_by_slug(shop_slug)
        if not shop:
            raise HTTPException(404, "Shop not found.")
        if not is_shop_active(shop):
            raise HTTPException(403, "This shop's subscription is inactive.")

    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(
            "https://api.elevenlabs.io/v1/convai/conversation/token",
            headers={"xi-api-key": ELEVENLABS_API_KEY},
            json={"agent_id": ELEVENLABS_AGENT_ID},
        )

    if resp.status_code != 200:
        raise HTTPException(502, f"ElevenLabs token request failed: {resp.text}")

    return resp.json()


# ---------------------------------------------------------------------------
# Tool call webhook
# ---------------------------------------------------------------------------

def _verify_signature(body: bytes, sig_header: str) -> bool:
    """Verify the ElevenLabs-Signature header (sha256=<hex>)."""
    if not ELEVENLABS_WEBHOOK_SECRET:
        return True  # skip verification in dev when secret not set
    expected = "sha256=" + hmac.new(
        ELEVENLABS_WEBHOOK_SECRET.encode(), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(sig_header, expected)


@router.post("/webhook/elevenlabs/tool")
@router.post("/webhook/elevenlabs/tool/{shop_slug}")
async def elevenlabs_tool_webhook(request: Request, shop_slug: str = None):
    """
    Called by ElevenLabs when the voice agent needs to run a tool.
    Always returns {"result": "<string>"} — the AI speaks this text.
    """
    body = await request.body()

    sig = request.headers.get("ElevenLabs-Signature", "")
    if not _verify_signature(body, sig):
        raise HTTPException(403, "Invalid webhook signature.")

    data: dict = json.loads(body)
    tool_name: str = data.get("tool_name", "")
    params: dict  = dict(data.get("parameters", {}))  # copy so we can mutate

    # Resolve shop  — from URL slug, or fallback to the first shop in DB
    slug = shop_slug or params.pop("shop_slug", None)
    shop = get_shop_by_slug(slug) if slug else _first_shop()

    if not shop:
        return JSONResponse({"result": "I'm sorry, I couldn't find the shop in the system. Please try again later."})

    try:
        result_text = _dispatch(tool_name, params, shop, data)
    except Exception as exc:
        result_text = (
            f"I ran into a technical problem: {exc}. "
            "Please speak with a member of staff directly."
        )

    return JSONResponse({"result": result_text})


# ---------------------------------------------------------------------------
# Tool dispatcher
# ---------------------------------------------------------------------------

def _dispatch(tool_name: str, params: dict, shop: dict, raw: dict) -> str:
    from calendar_tools import (
        book_appointment,
        cancel_appointment,
        check_availability,
        get_my_appointments,
        list_barbers,
        reschedule_appointment,
    )

    # ── shop_info ──────────────────────────────────────────────────────────
    if tool_name == "shop_info":
        barbers = shop["barbers"]
        b_list = (
            ", ".join(barbers[:-1]) + f" and {barbers[-1]}"
            if len(barbers) > 1
            else barbers[0]
        )
        return (
            f"{shop['name']} is open Monday through Saturday, "
            f"{_hour(shop['open_hour'])} to {_hour(shop['close_hour'])}. "
            f"Our barbers are {b_list}. "
            f"Appointments are {shop['slot_minutes']} minutes each."
        )

    # ── list_barbers ───────────────────────────────────────────────────────
    elif tool_name == "list_barbers":
        barbers = shop["barbers"]
        if len(barbers) == 1:
            return f"Our barber is {barbers[0]}."
        return f"Our barbers are {', '.join(barbers[:-1])} and {barbers[-1]}."

    # ── check_availability ─────────────────────────────────────────────────
    elif tool_name == "check_availability":
        date = params.get("date")
        if not date:
            return "What date would you like to check? Please say the date."
        barber = params.get("barber_name")
        res = check_availability(shop, date, barber)
        slots = res.get("available_slots", [])
        if not slots:
            return (
                f"Unfortunately there are no open slots on {_readable_date(date)}. "
                "Would you like me to check a different day?"
            )
        readable = [_time(s) for s in slots]
        return (
            f"On {_readable_date(date)} I have openings at "
            f"{', '.join(readable)}. Which time works for you?"
        )

    # ── book_appointment ───────────────────────────────────────────────────
    elif tool_name == "book_appointment":
        missing = [f for f in ("client_name", "date", "time") if not params.get(f)]
        if missing:
            return f"I still need your {' and your '.join(missing.replace('_', ' ') for missing in missing)} to complete the booking."

        # Use caller's number when available (phone calls via ElevenLabs)
        caller_phone = (
            params.get("client_phone")
            or raw.get("call", {}).get("phone_number", "")
            or "web-booking"
        )
        barber = params.get("barber_name") or shop["barbers"][0]
        service = params.get("service", "Haircut")

        res = book_appointment(
            shop=shop,
            client_name=params["client_name"],
            client_phone=caller_phone,
            date=params["date"],
            time=params["time"],
            barber_name=barber,
            service=service,
        )
        if res.get("success"):
            a = res["appointment"]
            return (
                f"Perfect, you're booked! "
                f"{a['service']} with {a['barber']} on {_readable_date(a['date'])} "
                f"at {_time(a['time'])}. "
                f"We'll send a reminder an hour before. See you then!"
            )
        err = res.get("error", "That slot isn't available.")
        nxt = res.get("next_available")
        if nxt:
            return f"{err} The next open time is {_time(nxt)}. Would you like that?"
        return f"{err} Would you like me to check a different time or date?"

    # ── get_my_appointments ────────────────────────────────────────────────
    elif tool_name == "get_my_appointments":
        phone = (
            params.get("client_phone")
            or raw.get("call", {}).get("phone_number", "")
        )
        if not phone:
            return "I need your phone number to look up your appointments."
        res = get_my_appointments(shop, phone)
        appts = res.get("appointments", [])
        if not appts:
            return "I don't see any upcoming appointments for that number. Would you like to book one?"
        lines = [
            f"{a['service']} with {a['barber']} on {_readable_date(a['date'])} at {_time(a['time'])}"
            for a in appts[:3]
        ]
        return "Your upcoming appointments: " + "; ".join(lines) + "."

    # ── cancel_appointment ─────────────────────────────────────────────────
    elif tool_name == "cancel_appointment":
        phone = (
            params.get("client_phone")
            or raw.get("call", {}).get("phone_number", "")
        )
        event_id = params.get("appointment_id")

        if not event_id and phone:
            res = get_my_appointments(shop, phone)
            appts = res.get("appointments", [])
            if not appts:
                return "I don't see any appointments to cancel for that number."
            event_id = appts[0]["event_id"]

        if not event_id:
            return "I need either your phone number or appointment ID to cancel."

        res2 = cancel_appointment(shop, event_id)
        if res2.get("success"):
            return "Done! Your appointment has been cancelled. Let us know whenever you'd like to rebook."
        return "I wasn't able to cancel that appointment. Please contact the shop directly."

    # ── reschedule_appointment ─────────────────────────────────────────────
    elif tool_name == "reschedule_appointment":
        missing = [f for f in ("date", "time") if not params.get(f)]
        if missing:
            return f"I need the new {' and '.join(missing)} to reschedule."

        phone = (
            params.get("client_phone")
            or raw.get("call", {}).get("phone_number", "")
        )
        event_id = params.get("appointment_id")

        if not event_id and phone:
            res = get_my_appointments(shop, phone)
            appts = res.get("appointments", [])
            if not appts:
                return "I don't see any appointments to reschedule for that number."
            event_id = appts[0]["event_id"]

        if not event_id:
            return "I need either your phone number or appointment ID to reschedule."

        res2 = reschedule_appointment(shop, event_id, params["date"], params["time"])
        if res2.get("success"):
            a = res2["appointment"]
            return f"Done! Rescheduled to {_readable_date(a['date'])} at {_time(a['time'])}. See you then!"
        return res2.get("error", "I couldn't reschedule that appointment. Please contact the shop.")

    # ── unknown tool ───────────────────────────────────────────────────────
    else:
        return (
            "I can help you check availability, book, reschedule, or cancel an appointment. "
            "What would you like to do?"
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _first_shop() -> dict | None:
    shops = get_all_shops()
    return shops[0] if shops else None


def _time(t: str) -> str:
    """'14:30' → '2:30 PM'"""
    try:
        h, m = map(int, t.split(":"))
        suffix = "AM" if h < 12 else "PM"
        return f"{h % 12 or 12}:{m:02d} {suffix}"
    except Exception:
        return t


def _hour(h: int) -> str:
    """9 → '9 AM', 18 → '6 PM'"""
    suffix = "AM" if h < 12 else "PM"
    return f"{h % 12 or 12} {suffix}"


def _readable_date(d: str) -> str:
    """'2024-03-25' → 'March 25th'  (best-effort)"""
    try:
        from datetime import datetime
        dt = datetime.strptime(d, "%Y-%m-%d")
        day = dt.day
        suffix = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
        return dt.strftime(f"%B {day}{suffix}")
    except Exception:
        return d
