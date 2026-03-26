"""
Cron script — run every 15 minutes.

Handles two post-booking tasks for every shop:

1. Post-visit follow-up: messages clients ~1 hour after their appointment ends
   asking for a Google Review (only if shop.google_review_url is set).

2. Waitlist notifications: checks availability for each pending waitlist entry
   and messages the client if a slot has opened up.

Cron example (every 15 min):
  */15 * * * * /usr/bin/python3 /path/to/barbershop-agent/followup.py
"""
from dotenv import load_dotenv
load_dotenv()

import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from twilio.rest import Client
from calendar_tools import get_calendar_service, check_availability
from database import (
    init_db,
    get_all_shops,
    followup_already_sent,
    mark_followup_sent,
    get_pending_waitlist,
    mark_waitlist_notified,
)

init_db()

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN  = os.getenv("TWILIO_AUTH_TOKEN")

twilio_client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)


def _send(from_number: str, to_phone: str, body: str):
    """Send WhatsApp or SMS depending on the phone number format."""
    to = to_phone if to_phone.startswith("whatsapp:") else f"whatsapp:{to_phone}"
    twilio_client.messages.create(from_=from_number, to=to, body=body)


# ---------------------------------------------------------------------------
# 1. Post-visit follow-ups
# ---------------------------------------------------------------------------

def send_followups_for_shop(shop: dict):
    if not shop.get("google_review_url"):
        return  # Follow-up requires a review URL

    tz = ZoneInfo(shop["timezone"])
    now = datetime.now(tz)
    # Target appointments that ended 55–75 minutes ago
    window_start = now - timedelta(minutes=75)
    window_end   = now - timedelta(minutes=55)

    cal = get_calendar_service(shop)
    result = cal.events().list(
        calendarId=shop["google_calendar_id"],
        timeMin=window_start.isoformat(),
        timeMax=window_end.isoformat(),
        singleEvents=True,
        orderBy="startTime",
    ).execute()

    for event in result.get("items", []):
        event_id = event.get("id", "")
        if followup_already_sent(event_id, shop["id"]):
            continue

        description = event.get("description", "")
        lines = {
            l.split(":")[0].strip(): l.split(":", 1)[1].strip()
            for l in description.splitlines() if ":" in l
        }
        phone = lines.get("Phone")
        client_name = lines.get("Client", "there")
        if not phone:
            continue

        message = (
            f"Hi {client_name}! Thanks for visiting {shop['name']} today ✂️\n\n"
            f"We hope you loved your look! If you have a moment, a quick review "
            f"would mean the world to us:\n{shop['google_review_url']}"
        )
        try:
            _send(shop["twilio_number"], phone, message)
            mark_followup_sent(event_id, shop["id"])
            print(f"Follow-up sent to {phone} for shop {shop['name']}")
        except Exception as e:
            print(f"Failed to send follow-up to {phone}: {e}")


# ---------------------------------------------------------------------------
# 2. Waitlist notifications
# ---------------------------------------------------------------------------

def notify_waitlist_for_shop(shop: dict):
    pending = get_pending_waitlist(shop["id"])
    if not pending:
        return

    for entry in pending:
        try:
            avail = check_availability(shop, entry["requested_date"], entry.get("barber_name"))
        except Exception as e:
            print(f"Availability check failed for waitlist entry {entry['id']}: {e}")
            continue

        if not avail["available_slots"]:
            continue  # Still fully booked

        slot = avail["available_slots"][0]
        barber_hint = f" with {entry['barber_name']}" if entry.get("barber_name") else ""
        message = (
            f"Hi {entry['client_name']}! Great news — a slot has opened up at "
            f"{shop['name']}{barber_hint} on {entry['requested_date']} at {slot}. "
            f"Reply to this message to book it before it's gone!"
        )
        try:
            _send(shop["twilio_number"], entry["phone"], message)
            mark_waitlist_notified(entry["id"])
            print(f"Waitlist notification sent to {entry['phone']}")
        except Exception as e:
            print(f"Failed to send waitlist notification to {entry['phone']}: {e}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    for shop in get_all_shops():
        print(f"Processing follow-ups for shop: {shop['name']}")
        send_followups_for_shop(shop)
        notify_waitlist_for_shop(shop)
