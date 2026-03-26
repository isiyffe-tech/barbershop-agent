"""
Public web booking — no auth required.

Routes:
    GET  /book/{slug}                         — booking form
    GET  /book/{slug}/slots                   — HTMX partial: available time slots
    POST /book/{slug}                         — submit booking
    GET  /book/{slug}/confirmed               — confirmation page
"""
import os
from datetime import date as _date, timedelta

from fastapi import APIRouter, Request, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from database import get_shop_by_slug
from billing import is_shop_active

router = APIRouter()

_here = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(_here, "templates"))

# How many days ahead to allow booking
BOOK_AHEAD_DAYS = 30


def _date_options(n: int = BOOK_AHEAD_DAYS) -> list[dict]:
    """Return the next n weekdays as {value: YYYY-MM-DD, label: Mon Mar 23}."""
    options = []
    d = _date.today() + timedelta(days=1)  # start tomorrow
    while len(options) < n:
        if d.weekday() < 6:  # Mon–Sat (skip Sunday = 6)
            options.append({
                "value": d.strftime("%Y-%m-%d"),
                "label": d.strftime("%a, %b %-d"),
            })
        d += timedelta(days=1)
    return options


def _get_slots(shop: dict, date_str: str, barber: str) -> list[str]:
    """Return available slots or empty list on any error."""
    try:
        from calendar_tools import check_availability
        result = check_availability(shop, date_str, barber if barber != "any" else None)
        return result.get("available_slots", [])
    except Exception:
        return []


@router.get("/book/{slug}", response_class=HTMLResponse)
def booking_page(request: Request, slug: str):
    shop = get_shop_by_slug(slug)
    if not shop:
        return HTMLResponse("<h1>Shop not found</h1>", status_code=404)
    if not is_shop_active(shop):
        return HTMLResponse(
            "<h1>Booking unavailable</h1><p>This shop's online booking is currently inactive.</p>",
            status_code=403,
        )
    return templates.TemplateResponse("book.html", {
        "request": request,
        "shop": shop,
        "dates": _date_options(),
        "error": None,
    })


@router.get("/book/{slug}/slots", response_class=HTMLResponse)
def booking_slots(
    request: Request,
    slug: str,
    date: str = Query(""),
    barber: str = Query("any"),
):
    shop = get_shop_by_slug(slug)
    if not shop:
        return HTMLResponse("")
    # Don't load slots until the customer has actually picked a date
    if not date:
        return templates.TemplateResponse("partials/slots.html", {
            "request": request,
            "slots": [],
            "date": "",
            "barber": barber,
        })
    slots = _get_slots(shop, date, barber)
    return templates.TemplateResponse("partials/slots.html", {
        "request": request,
        "slots": slots,
        "date": date,
        "barber": barber,
    })


@router.post("/book/{slug}", response_class=HTMLResponse)
def booking_submit(
    request: Request,
    slug: str,
    client_name: str = Form(...),
    client_phone: str = Form(...),
    service: str = Form(...),
    barber: str = Form(...),
    date: str = Form(...),
    time: str = Form(...),
):
    shop = get_shop_by_slug(slug)
    if not shop:
        return HTMLResponse("<h1>Shop not found</h1>", status_code=404)
    if not is_shop_active(shop):
        return HTMLResponse("<h1>Booking unavailable</h1>", status_code=403)

    def _err(msg):
        return templates.TemplateResponse("book.html", {
            "request": request,
            "shop": shop,
            "dates": _date_options(),
            "error": msg,
            "prev": {
                "client_name": client_name,
                "client_phone": client_phone,
                "service": service,
                "barber": barber,
                "date": date,
                "time": time,
            },
        }, status_code=400)

    if not client_name.strip():
        return _err("Please enter your name.")
    if not client_phone.strip():
        return _err("Please enter your phone number.")
    if not date or not time:
        return _err("Please select a date and time.")

    # Resolve "any" (No preference) to the first available barber
    resolved_barber = barber
    if barber == "any":
        barbers = shop.get("barbers") or []
        resolved_barber = barbers[0] if barbers else "any"

    try:
        from calendar_tools import book_appointment
        result = book_appointment(
            shop=shop,
            client_name=client_name.strip(),
            client_phone=client_phone.strip(),
            date=date,
            time=time,
            barber_name=resolved_barber,
            service=service.strip() or "Haircut",
        )
    except Exception as e:
        return _err(f"Booking failed: {e}")

    if not result.get("success"):
        return _err(result.get("error", "Booking failed. Please try a different time."))

    appt = result["appointment"]
    return templates.TemplateResponse("book_confirmed.html", {
        "request": request,
        "shop": shop,
        "appt": appt,
    })
