"""
FastAPI APIRouter for the shop owner dashboard.

Routes:
    GET  /dashboard/signup                   — signup form
    POST /dashboard/signup                   — create shop + owner account
    GET  /dashboard/login                    — login form
    POST /dashboard/login                    — process login
    GET  /dashboard/logout                   — clear session + redirect
    GET  /dashboard                          — today's bookings
    GET  /dashboard/conversations            — conversation list
    GET  /dashboard/conversations/{phone}    — HTMX partial: message thread
    GET  /dashboard/settings                 — settings form
    POST /dashboard/settings                 — save settings
    GET  /dashboard/billing                  — billing / plan page
    POST /dashboard/billing/checkout         — start Stripe Checkout
    POST /dashboard/billing/portal           — open Stripe Customer Portal
"""
import os
from datetime import date, timedelta
from urllib.parse import quote, unquote

from fastapi import APIRouter, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from auth import login_with_password, signup_with_password, require_login
from billing import (
    TIERS,
    is_shop_active,
    trial_days_remaining,
    create_checkout_session,
    create_portal_session,
)
from database import (
    get_shop_by_owner_email,
    get_shop_by_id,
    get_conversations_summary,
    load_conversation,
    update_shop_settings,
    set_shop_barbers,
    create_shop,
)
from calendar_tools import get_today_appointments, get_appointments_for_date

router = APIRouter(prefix="/dashboard")

_here = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(_here, "templates"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _redirect_login():
    return RedirectResponse("/dashboard/login", status_code=302)


def _get_shop(request: Request):
    """Auth check only. Returns (shop, None) or (None, redirect)."""
    shop = require_login(request)
    if shop is None:
        return None, _redirect_login()
    return shop, None


def _get_active_shop(request: Request):
    """Auth + subscription check. Redirects to billing if trial expired / canceled."""
    shop, redirect = _get_shop(request)
    if redirect:
        return None, redirect
    if not is_shop_active(shop):
        return None, RedirectResponse("/dashboard/billing", status_code=302)
    return shop, None


def _flatten_messages(raw_messages: list) -> list[dict]:
    """Convert DB conversation rows into [{role, text}] for display."""
    out = []
    for msg in raw_messages:
        content = msg["content"]
        if isinstance(content, str):
            out.append({"role": msg["role"], "text": content})
        elif isinstance(content, list):
            for block in content:
                btype = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
                btext = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
                if btype == "text" and btext:
                    out.append({"role": msg["role"], "text": btext})
    return out


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

TIMEZONES = [
    "America/New_York", "America/Chicago", "America/Denver",
    "America/Los_Angeles", "America/Phoenix", "America/Anchorage",
    "America/Honolulu", "Europe/London", "Europe/Paris",
    "Europe/Madrid", "Europe/Rome", "Europe/Lisbon",
    "America/Sao_Paulo", "America/Mexico_City", "America/Bogota",
    "America/Toronto", "America/Vancouver",
]


@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    if request.session.get("shop_id"):
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse(
        "signup.html",
        {"request": request, "error": None, "timezones": TIMEZONES},
    )


@router.post("/signup", response_class=HTMLResponse)
def signup_submit(
    request: Request,
    shop_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    timezone: str = Form(...),
    open_hour: int = Form(...),
    close_hour: int = Form(...),
    barbers: str = Form(...),
):
    def _err(msg):
        return templates.TemplateResponse(
            "signup.html",
            {"request": request, "error": msg, "timezones": TIMEZONES,
             "prev": {"shop_name": shop_name, "email": email,
                      "timezone": timezone, "open_hour": open_hour,
                      "close_hour": close_hour, "barbers": barbers}},
            status_code=400,
        )

    if close_hour <= open_hour:
        return _err("Closing hour must be after opening hour.")

    barber_names = [b.strip() for b in barbers.split(",") if b.strip()]
    if not barber_names:
        return _err("Enter at least one barber name.")

    # Check email not already in use
    if get_shop_by_owner_email(email):
        return _err("An account with that email already exists.")

    # Create Supabase user
    ok, err_msg = signup_with_password(email, password)
    if not ok:
        return _err(err_msg)

    shop_id = create_shop(
        name=shop_name,
        owner_email=email,
        timezone=timezone,
        open_hour=open_hour,
        close_hour=close_hour,
        barber_names=barber_names,
    )

    request.session["shop_id"] = shop_id
    return RedirectResponse("/dashboard/setup", status_code=302)


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request):
    shop, redirect = _get_shop(request)
    if redirect:
        return redirect
    return templates.TemplateResponse("setup.html", {"request": request, "shop": shop})


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if request.session.get("shop_id"):
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse("login.html", {"request": request, "error": None})


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
):
    if not login_with_password(email, password):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Invalid email or password."},
            status_code=401,
        )

    shop = get_shop_by_owner_email(email)
    if not shop:
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "No shop linked to this account. Contact support."},
            status_code=403,
        )

    request.session["shop_id"] = shop["id"]
    return RedirectResponse("/dashboard", status_code=302)


@router.get("/logout")
def logout(request: Request):
    request.session.clear()
    return _redirect_login()


# ---------------------------------------------------------------------------
# Today's bookings
# ---------------------------------------------------------------------------

@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def dashboard_home(request: Request):
    shop, redirect = _get_active_shop(request)
    if redirect:
        return redirect

    today = date.today()
    date_str = request.query_params.get("date", today.strftime("%Y-%m-%d"))
    try:
        view_date = date.fromisoformat(date_str)
    except ValueError:
        view_date = today

    prev_date = (view_date - timedelta(days=1)).strftime("%Y-%m-%d")
    next_date = (view_date + timedelta(days=1)).strftime("%Y-%m-%d")
    is_today = view_date == today

    try:
        appointments = get_appointments_for_date(shop, view_date.strftime("%Y-%m-%d"))
        error = None
    except Exception as e:
        appointments = []
        error = str(e)

    return templates.TemplateResponse("bookings.html", {
        "request": request,
        "shop": shop,
        "appointments": appointments,
        "error": error,
        "active": "bookings",
        "view_date": view_date,
        "prev_date": prev_date,
        "next_date": next_date,
        "is_today": is_today,
    })


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------

@router.get("/conversations", response_class=HTMLResponse)
def conversations_list(request: Request):
    shop, redirect = _get_active_shop(request)
    if redirect:
        return redirect

    summaries = get_conversations_summary(shop["id"])
    for s in summaries:
        s["phone_encoded"] = quote(s["phone"], safe="")

    return templates.TemplateResponse("conversations.html", {
        "request": request,
        "shop": shop,
        "summaries": summaries,
        "active": "conversations",
    })


@router.get("/conversations/{phone_encoded}", response_class=HTMLResponse)
def conversation_thread(request: Request, phone_encoded: str):
    shop, redirect = _get_active_shop(request)
    if redirect:
        return redirect

    phone = unquote(phone_encoded)
    raw = load_conversation(shop["id"], phone)
    messages = _flatten_messages(raw)

    return templates.TemplateResponse("partials/thread.html", {
        "request": request,
        "phone": phone,
        "messages": messages,
    })


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    shop, redirect = _get_active_shop(request)
    if redirect:
        return redirect

    return templates.TemplateResponse("settings.html", {
        "request": request,
        "shop": shop,
        "saved": False,
        "error": None,
        "active": "settings",
    })


@router.post("/settings", response_class=HTMLResponse)
async def settings_submit(
    request: Request,
    name: str = Form(...),
    timezone: str = Form(...),
    open_hour: int = Form(...),
    close_hour: int = Form(...),
    slot_minutes: int = Form(...),
    twilio_number: str = Form(""),
    google_review_url: str = Form(""),
):
    shop, redirect = _get_active_shop(request)
    if redirect:
        return redirect

    try:
        # barber_name[] is a multi-value field — read from raw form data
        form = await request.form()
        barber_names = [v.strip() for v in form.getlist("barber_name[]") if v.strip()]
        if not barber_names:
            raise ValueError("At least one barber is required.")
        if open_hour >= close_hour:
            raise ValueError("Open hour must be earlier than close hour.")

        update_shop_settings(
            shop["id"], name, timezone, open_hour, close_hour, slot_minutes,
            twilio_number=twilio_number or None,
            google_review_url=google_review_url or None,
        )
        set_shop_barbers(shop["id"], barber_names)

        shop = get_shop_by_id(shop["id"])
        return templates.TemplateResponse("settings.html", {
            "request": request,
            "shop": shop,
            "saved": True,
            "error": None,
            "active": "settings",
        })
    except Exception as e:
        return templates.TemplateResponse("settings.html", {
            "request": request,
            "shop": shop,
            "saved": False,
            "error": str(e),
            "active": "settings",
        })


# ---------------------------------------------------------------------------
# Billing
# ---------------------------------------------------------------------------

@router.get("/billing", response_class=HTMLResponse)
def billing_page(request: Request):
    shop, redirect = _get_shop(request)  # auth only — expired shops must reach this page
    if redirect:
        return redirect

    return templates.TemplateResponse("billing.html", {
        "request": request,
        "shop": shop,
        "tiers": TIERS,
        "days_remaining": trial_days_remaining(shop),
        "active": "billing",
        "success": request.query_params.get("success") == "1",
    })


@router.post("/billing/checkout", response_class=HTMLResponse)
def billing_checkout(request: Request, tier: str = Form(...)):
    shop, redirect = _get_shop(request)
    if redirect:
        return redirect

    try:
        base_url = str(request.base_url).rstrip("/")
        url = create_checkout_session(
            shop,
            tier,
            success_url=f"{base_url}/dashboard/billing?success=1",
            cancel_url=f"{base_url}/dashboard/billing",
        )
        return RedirectResponse(url, status_code=303)
    except Exception as e:
        return templates.TemplateResponse("billing.html", {
            "request": request,
            "shop": shop,
            "tiers": TIERS,
            "days_remaining": trial_days_remaining(shop),
            "active": "billing",
            "success": False,
            "error": str(e),
        })


@router.post("/billing/portal")
def billing_portal(request: Request):
    shop, redirect = _get_shop(request)
    if redirect:
        return redirect

    base_url = str(request.base_url).rstrip("/")
    url = create_portal_session(shop, return_url=f"{base_url}/dashboard/billing")
    return RedirectResponse(url, status_code=303)
