import json
from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic
from calendar_tools import (
    check_availability, book_appointment, list_barbers, get_barber_schedule,
    get_my_appointments, cancel_appointment, reschedule_appointment, join_waitlist,
)
from database import init_db, load_conversation, append_message

init_db()

client = anthropic.Anthropic()

TOOLS = [
    {
        "name": "list_barbers",
        "description": "Get the list of all barbers working at the shop",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "check_availability",
        "description": "Check available appointment slots for a given date and optionally a specific barber",
        "input_schema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Date in YYYY-MM-DD format"},
                "barber_name": {"type": "string", "description": "Optional: specific barber name"},
            },
            "required": ["date"],
        },
    },
    {
        "name": "get_barber_schedule",
        "description": "Get a specific barber's existing appointments for a date",
        "input_schema": {
            "type": "object",
            "properties": {
                "barber_name": {"type": "string"},
                "date": {"type": "string", "description": "Date in YYYY-MM-DD format"},
            },
            "required": ["barber_name", "date"],
        },
    },
    {
        "name": "book_appointment",
        "description": "Book a haircut appointment in Google Calendar",
        "input_schema": {
            "type": "object",
            "properties": {
                "client_name": {"type": "string"},
                "client_phone": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD"},
                "time": {"type": "string", "description": "HH:MM in 24h format"},
                "barber_name": {"type": "string"},
                "service": {"type": "string", "description": "e.g. haircut, beard trim, haircut + beard"},
            },
            "required": ["client_name", "client_phone", "date", "time", "barber_name", "service"],
        },
    },
    {
        "name": "get_my_appointments",
        "description": "Look up a client's upcoming appointments by their phone number",
        "input_schema": {
            "type": "object",
            "properties": {
                "client_phone": {"type": "string", "description": "Client's phone number"},
            },
            "required": ["client_phone"],
        },
    },
    {
        "name": "cancel_appointment",
        "description": "Cancel (delete) an appointment by its event ID. First call get_my_appointments to get the event_id.",
        "input_schema": {
            "type": "object",
            "properties": {
                "event_id": {"type": "string", "description": "The calendar event ID to cancel"},
            },
            "required": ["event_id"],
        },
    },
    {
        "name": "reschedule_appointment",
        "description": "Move an existing appointment to a new date/time. First call get_my_appointments to get the event_id.",
        "input_schema": {
            "type": "object",
            "properties": {
                "event_id": {"type": "string", "description": "The calendar event ID to reschedule"},
                "new_date": {"type": "string", "description": "New date in YYYY-MM-DD format"},
                "new_time": {"type": "string", "description": "New time in HH:MM 24h format"},
            },
            "required": ["event_id", "new_date", "new_time"],
        },
    },
    {
        "name": "join_waitlist",
        "description": "Add the client to the waitlist for a specific date when all slots are fully booked.",
        "input_schema": {
            "type": "object",
            "properties": {
                "client_name": {"type": "string"},
                "client_phone": {"type": "string"},
                "requested_date": {"type": "string", "description": "YYYY-MM-DD"},
                "barber_name": {"type": "string", "description": "Optional preferred barber"},
            },
            "required": ["client_name", "client_phone", "requested_date"],
        },
    },
]


def _build_tool_map(shop: dict) -> dict:
    return {
        "list_barbers": lambda **_: list_barbers(shop),
        "check_availability": lambda **kw: check_availability(shop, **kw),
        "get_barber_schedule": lambda **kw: get_barber_schedule(shop, **kw),
        "book_appointment": lambda **kw: book_appointment(shop, **kw),
        "get_my_appointments": lambda **kw: get_my_appointments(shop, **kw),
        "cancel_appointment": lambda **kw: cancel_appointment(shop, **kw),
        "reschedule_appointment": lambda **kw: reschedule_appointment(shop, **kw),
        "join_waitlist": lambda **kw: join_waitlist(shop, **kw),
    }


def build_system_prompt(shop: dict) -> str:
    now = datetime.now(ZoneInfo(shop["timezone"]))
    return f"""You are a friendly AI receptionist for {shop["name"]}, a barbershop. \
You help clients schedule haircut appointments via WhatsApp.

Today is {now.strftime("%A, %B %d, %Y")} and the current time is {now.strftime("%I:%M %p")} ({shop["timezone"]}).

Your job:
- Help clients book appointments by collecting: their name, preferred date/time, preferred barber, and service type
- Check availability before confirming any slot
- If a slot is taken, immediately suggest the next available time
- To reschedule or cancel: first call get_my_appointments with the client's phone, then call reschedule_appointment or cancel_appointment with the event_id
- Be warm, friendly, and concise — this is WhatsApp, keep messages short
- Always confirm the appointment details at the end once booked or changed
- If a day is fully booked, offer to add the client to the waitlist with join_waitlist
- Detect the client's language and reply in that same language throughout the conversation

Services offered: haircut, beard trim, haircut + beard, kids cut, fade.
If the client doesn't specify a barber, pick the first one with availability."""


class BarberAgent:
    def handle_message(self, shop: dict, phone: str, message: str) -> str:
        append_message(shop["id"], phone, "user", message)
        messages = load_conversation(shop["id"], phone)
        tool_map = _build_tool_map(shop)

        while True:
            response = client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=1024,
                system=build_system_prompt(shop),
                tools=TOOLS,
                messages=messages,
            )

            if response.stop_reason == "end_turn":
                text = next(b.text for b in response.content if hasattr(b, "text"))
                append_message(shop["id"], phone, "assistant", response.content)
                return text

            if response.stop_reason == "tool_use":
                messages.append({"role": "assistant", "content": response.content})
                tool_results = []
                for block in response.content:
                    if block.type == "tool_use":
                        fn = tool_map[block.name]
                        result = fn(**block.input)
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": json.dumps(result),
                        })
                messages.append({"role": "user", "content": tool_results})
