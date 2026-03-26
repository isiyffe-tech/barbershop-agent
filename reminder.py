"""
Run this script as a cron job every 15 minutes to send WhatsApp reminders
1 hour before each appointment.

Cron example (every 15 min):
  */15 * * * * /usr/bin/python3 /path/to/barbershop-agent/reminder.py
"""
from dotenv import load_dotenv
load_dotenv()

import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from twilio.rest import Client
from calendar_tools import get_calendar_service
from database import init_db, get_all_shops, reminder_already_sent, mark_reminder_sent

init_db()

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")

twilio_client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)


def send_reminder(from_number: str, to_phone: str, client_name: str, barber: str, time_str: str):
    message = (
        f"Hi {client_name}! This is a reminder that your appointment with {barber} "
        f"is in 1 hour at {time_str}. See you soon!"
    )
    twilio_client.messages.create(
        from_=from_number,
        to=f"whatsapp:{to_phone}",
        body=message,
    )
    print(f"Reminder sent to {to_phone}")


def check_and_send_reminders_for_shop(shop: dict):
    tz = ZoneInfo(shop["timezone"])
    now = datetime.now(tz)
    window_start = now + timedelta(minutes=55)
    window_end = now + timedelta(minutes=75)

    cal = get_calendar_service(shop)
    result = cal.events().list(
        calendarId=shop["google_calendar_id"],
        timeMin=window_start.isoformat(),
        timeMax=window_end.isoformat(),
        singleEvents=True,
        orderBy="startTime",
    ).execute()

    for event in result.get("items", []):
        description = event.get("description", "")
        lines = {
            line.split(":")[0].strip(): line.split(":", 1)[1].strip()
            for line in description.splitlines() if ":" in line
        }

        phone = lines.get("Phone")
        if not phone:
            continue

        event_id = event.get("id", "")
        if reminder_already_sent(event_id, shop["id"]):
            print(f"Reminder already sent for event {event_id}, skipping.")
            continue

        client_name = lines.get("Client", "there")
        barber = lines.get("Barber", "your barber")
        start_str = event["start"].get("dateTime", "")
        time_str = datetime.fromisoformat(start_str).strftime("%I:%M %p") if start_str else "your appointment"

        try:
            send_reminder(shop["twilio_number"], phone, client_name, barber, time_str)
            mark_reminder_sent(event_id, shop["id"])
        except Exception as e:
            print(f"Failed to send reminder to {phone}: {e}")


if __name__ == "__main__":
    for shop in get_all_shops():
        print(f"Checking reminders for shop: {shop['name']}")
        check_and_send_reminders_for_shop(shop)
