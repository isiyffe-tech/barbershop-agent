import base64
import os
import pickle
import tempfile
from datetime import datetime, timedelta, date as _date
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar"]


def get_calendar_service(shop: dict):
    from database import update_shop_token

    creds = None
    token_b64 = shop.get("google_token_b64")
    if token_b64:
        creds = pickle.loads(base64.b64decode(token_b64))

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            new_b64 = base64.b64encode(pickle.dumps(creds)).decode()
            update_shop_token(shop["id"], new_b64)
        else:
            creds_json = shop.get("google_credentials_json")
            if creds_json:
                with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp:
                    tmp.write(creds_json)
                    tmp_path = tmp.name
                flow = InstalledAppFlow.from_client_secrets_file(tmp_path, SCOPES)
                os.unlink(tmp_path)
            else:
                flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)
            new_b64 = base64.b64encode(pickle.dumps(creds)).decode()
            update_shop_token(shop["id"], new_b64)

    return build("calendar", "v3", credentials=creds)


def _get_events_for_date(shop: dict, date_str: str) -> list:
    cal = get_calendar_service(shop)
    tz = ZoneInfo(shop["timezone"])
    date = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=tz)
    time_min = date.replace(hour=0, minute=0, second=0).isoformat()
    time_max = date.replace(hour=23, minute=59, second=59).isoformat()

    result = cal.events().list(
        calendarId=shop["google_calendar_id"],
        timeMin=time_min,
        timeMax=time_max,
        singleEvents=True,
        orderBy="startTime",
    ).execute()
    return result.get("items", [])


def list_barbers(shop: dict) -> dict:
    return {"barbers": shop["barbers"]}


def get_barber_schedule(shop: dict, barber_name: str, date: str) -> dict:
    events = _get_events_for_date(shop, date)
    appointments = []
    for event in events:
        summary = event.get("summary", "")
        if barber_name.lower() in summary.lower():
            start = event["start"].get("dateTime", "")
            end = event["end"].get("dateTime", "")
            appointments.append({
                "time": datetime.fromisoformat(start).strftime("%H:%M"),
                "end_time": datetime.fromisoformat(end).strftime("%H:%M"),
                "summary": summary,
            })
    return {"barber": barber_name, "date": date, "appointments": appointments}


def check_availability(shop: dict, date: str, barber_name: str = None) -> dict:
    tz = ZoneInfo(shop["timezone"])
    open_hour = shop["open_hour"]
    close_hour = shop["close_hour"]
    slot_minutes = shop["slot_minutes"]

    date_obj = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=tz)
    all_slots = []
    current = date_obj.replace(hour=open_hour, minute=0, second=0, microsecond=0)
    close = date_obj.replace(hour=close_hour, minute=0, second=0, microsecond=0)
    while current < close:
        all_slots.append(current)
        current += timedelta(minutes=slot_minutes)

    events = _get_events_for_date(shop, date)
    if barber_name:
        events = [e for e in events if barber_name.lower() in e.get("summary", "").lower()]

    taken = set()
    for event in events:
        start_str = event["start"].get("dateTime", "")
        end_str = event["end"].get("dateTime", "")
        if not start_str:
            continue
        start_dt = datetime.fromisoformat(start_str)
        end_dt = datetime.fromisoformat(end_str)
        slot = date_obj.replace(hour=open_hour, minute=0, second=0, microsecond=0)
        while slot < close:
            if start_dt <= slot < end_dt:
                taken.add(slot.strftime("%H:%M"))
            slot += timedelta(minutes=slot_minutes)

    available = [s.strftime("%H:%M") for s in all_slots if s.strftime("%H:%M") not in taken]
    return {
        "date": date,
        "barber": barber_name or "any",
        "available_slots": available,
        "taken_slots": list(taken),
    }


def get_my_appointments(shop: dict, client_phone: str) -> dict:
    cal = get_calendar_service(shop)
    tz = ZoneInfo(shop["timezone"])
    now = datetime.now(tz)
    result = cal.events().list(
        calendarId=shop["google_calendar_id"],
        timeMin=now.isoformat(),
        maxResults=10,
        singleEvents=True,
        orderBy="startTime",
    ).execute()

    appointments = []
    for event in result.get("items", []):
        description = event.get("description", "")
        if client_phone not in description:
            continue
        start_str = event["start"].get("dateTime", "")
        end_str = event["end"].get("dateTime", "")
        lines = {
            line.split(":")[0].strip(): line.split(":", 1)[1].strip()
            for line in description.splitlines() if ":" in line
        }
        appointments.append({
            "event_id": event["id"],
            "summary": event.get("summary", ""),
            "date": datetime.fromisoformat(start_str).strftime("%Y-%m-%d") if start_str else "",
            "time": datetime.fromisoformat(start_str).strftime("%H:%M") if start_str else "",
            "end_time": datetime.fromisoformat(end_str).strftime("%H:%M") if end_str else "",
            "barber": lines.get("Barber", ""),
            "service": lines.get("Service", ""),
        })
    return {"phone": client_phone, "appointments": appointments}


def cancel_appointment(shop: dict, event_id: str) -> dict:
    cal = get_calendar_service(shop)
    try:
        cal.events().delete(calendarId=shop["google_calendar_id"], eventId=event_id).execute()
        return {"success": True, "event_id": event_id}
    except Exception as e:
        return {"success": False, "error": str(e)}


def reschedule_appointment(shop: dict, event_id: str, new_date: str, new_time: str) -> dict:
    cal = get_calendar_service(shop)
    tz = ZoneInfo(shop["timezone"])

    try:
        event = cal.events().get(calendarId=shop["google_calendar_id"], eventId=event_id).execute()
    except Exception as e:
        return {"success": False, "error": f"Event not found: {e}"}

    lines = {
        line.split(":")[0].strip(): line.split(":", 1)[1].strip()
        for line in event.get("description", "").splitlines() if ":" in line
    }
    barber_name = lines.get("Barber", "")

    if barber_name:
        availability = check_availability(shop, new_date, barber_name)
        if new_time not in availability["available_slots"]:
            next_slots = availability["available_slots"]
            return {
                "success": False,
                "error": f"{new_time} is not available for {barber_name} on {new_date}.",
                "next_available": next_slots[0] if next_slots else None,
            }

    start_dt = datetime.strptime(f"{new_date} {new_time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    end_dt = start_dt + timedelta(minutes=shop["slot_minutes"])

    event["start"] = {"dateTime": start_dt.isoformat(), "timeZone": shop["timezone"]}
    event["end"] = {"dateTime": end_dt.isoformat(), "timeZone": shop["timezone"]}

    updated = cal.events().update(
        calendarId=shop["google_calendar_id"], eventId=event_id, body=event
    ).execute()

    return {
        "success": True,
        "appointment": {
            "event_id": updated["id"],
            "summary": updated.get("summary", ""),
            "date": new_date,
            "time": new_time,
            "end_time": end_dt.strftime("%H:%M"),
        },
    }


def book_appointment(
    shop: dict,
    client_name: str,
    client_phone: str,
    date: str,
    time: str,
    barber_name: str,
    service: str,
) -> dict:
    cal = get_calendar_service(shop)
    tz = ZoneInfo(shop["timezone"])

    if barber_name not in shop["barbers"]:
        return {"success": False, "error": f"Barber '{barber_name}' not found. Available: {shop['barbers']}"}

    availability = check_availability(shop, date, barber_name)
    if time not in availability["available_slots"]:
        next_slots = availability["available_slots"]
        return {
            "success": False,
            "error": f"{time} is already taken for {barber_name}.",
            "next_available": next_slots[0] if next_slots else None,
        }

    start_dt = datetime.strptime(f"{date} {time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    end_dt = start_dt + timedelta(minutes=shop["slot_minutes"])

    event = {
        "summary": f"{service} - {client_name} with {barber_name}",
        "description": f"Client: {client_name}\nPhone: {client_phone}\nService: {service}\nBarber: {barber_name}",
        "start": {"dateTime": start_dt.isoformat(), "timeZone": shop["timezone"]},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": shop["timezone"]},
    }

    created = cal.events().insert(calendarId=shop["google_calendar_id"], body=event).execute()

    return {
        "success": True,
        "appointment": {
            "id": created["id"],
            "client": client_name,
            "barber": barber_name,
            "service": service,
            "date": date,
            "time": time,
            "end_time": end_dt.strftime("%H:%M"),
        },
    }


def join_waitlist(
    shop: dict,
    client_name: str,
    client_phone: str,
    requested_date: str,
    barber_name: str = None,
) -> dict:
    """Add a client to the waitlist for a date when no slots are available."""
    from database import add_to_waitlist
    add_to_waitlist(shop["id"], client_name, client_phone, requested_date, barber_name)
    return {
        "success": True,
        "message": f"Added {client_name} to the waitlist for {requested_date}. "
                   f"We'll message you if a slot opens up.",
    }


def get_week_stats(shop: dict) -> dict:
    """Return appointment stats for the past 7 days. Used by the weekly stats email."""
    from datetime import timedelta
    cal = get_calendar_service(shop)
    tz = ZoneInfo(shop["timezone"])
    today = _date.today()
    week_start = today - timedelta(days=7)
    time_min = datetime(week_start.year, week_start.month, week_start.day, tzinfo=tz).isoformat()
    time_max = datetime(today.year, today.month, today.day, 23, 59, 59, tzinfo=tz).isoformat()

    result = cal.events().list(
        calendarId=shop["google_calendar_id"],
        timeMin=time_min,
        timeMax=time_max,
        singleEvents=True,
        orderBy="startTime",
    ).execute()

    events = result.get("items", [])
    by_barber: dict[str, int] = {}
    by_day: dict[str, int] = {}

    for event in events:
        lines = {
            l.split(":")[0].strip(): l.split(":", 1)[1].strip()
            for l in event.get("description", "").splitlines() if ":" in l
        }
        barber = lines.get("Barber", "Unknown")
        by_barber[barber] = by_barber.get(barber, 0) + 1

        start_str = event["start"].get("dateTime", "")
        if start_str:
            day = datetime.fromisoformat(start_str).strftime("%A")
            by_day[day] = by_day.get(day, 0) + 1

    busiest_day = max(by_day, key=by_day.get) if by_day else None

    return {
        "total": len(events),
        "by_barber": by_barber,
        "by_day": by_day,
        "busiest_day": busiest_day,
        "week_start": week_start.strftime("%B %-d"),
        "week_end": today.strftime("%B %-d, %Y"),
    }


def get_appointments_for_date(shop: dict, date_str: str) -> list[dict]:
    """Return appointments for a given date (YYYY-MM-DD) formatted for the dashboard."""
    events = _get_events_for_date(shop, date_str)
    appointments = []
    for event in events:
        start_str = event["start"].get("dateTime", "")
        end_str = event["end"].get("dateTime", "")
        if not start_str:
            continue
        lines = {
            line.split(":")[0].strip(): line.split(":", 1)[1].strip()
            for line in event.get("description", "").splitlines() if ":" in line
        }
        appointments.append({
            "event_id": event["id"],
            "time": datetime.fromisoformat(start_str).strftime("%I:%M %p"),
            "end_time": datetime.fromisoformat(end_str).strftime("%I:%M %p") if end_str else "",
            "client": lines.get("Client", ""),
            "phone": lines.get("Phone", ""),
            "barber": lines.get("Barber", ""),
            "service": lines.get("Service", ""),
            "summary": event.get("summary", ""),
        })
    return appointments


def get_today_appointments(shop: dict) -> list[dict]:
    """Return today's appointments formatted for the dashboard."""
    return get_appointments_for_date(shop, _date.today().strftime("%Y-%m-%d"))
