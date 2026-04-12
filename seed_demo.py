"""
Seed the demo shop (id=1) with realistic fake data for pitching.
Run once: python seed_demo.py

Seeds:
  - Barbers: Carlos, Miguel, Jose, Danny
  - WhatsApp conversations with AI booking exchanges
  - Extended trial (90 days)
"""
import json
import random
from datetime import datetime, timedelta, date
from database import get_db

SHOP_ID = 1

BARBERS = ["Carlos", "Miguel", "Jose", "Danny"]

SERVICES = ["Haircut", "Fade", "Haircut + Beard", "Beard Trim", "Kids Cut"]

CLIENT_NAMES = [
    "Marcus Williams", "Derek Johnson", "Anthony Rivera",
    "James Carter", "Kevin Thompson", "Miguel Santos",
    "Chris Brown", "David Lee", "Tyler Harris", "Jordan Moore",
    "Brandon Scott", "Eric Davis", "Jason Martinez", "Ryan Wilson",
    "Malik Robinson",
]

CLIENT_PHONES = [
    "+13055550101", "+13055550102", "+13055550103", "+13055550104",
    "+13055550105", "+13055550106", "+13055550107", "+13055550108",
    "+13055550109", "+13055550110", "+13055550111", "+13055550112",
    "+13055550113", "+13055550114", "+13055550115",
]


def seed_barbers():
    with get_db() as conn:
        with conn.cursor() as cur:
            # Deactivate all existing
            cur.execute("UPDATE barbers SET active = FALSE WHERE shop_id = %s", (SHOP_ID,))
            for name in BARBERS:
                cur.execute("SELECT id FROM barbers WHERE shop_id = %s AND name = %s", (SHOP_ID, name))
                if cur.fetchone():
                    cur.execute("UPDATE barbers SET active = TRUE WHERE shop_id = %s AND name = %s", (SHOP_ID, name))
                else:
                    cur.execute("INSERT INTO barbers (shop_id, name, active) VALUES (%s, %s, TRUE)", (SHOP_ID, name))
        conn.commit()
    print(f"✓ Seeded {len(BARBERS)} barbers")


def seed_conversations():
    """Insert realistic WhatsApp booking conversations."""
    templates = [
        # Happy path booking
        lambda name, barber, service, day, time: [
            ("user", f"Hi! I'd like to book a {service} with {barber}"),
            ("assistant", f"Hey {name.split()[0]}! I'd love to get you booked in. What day works for you?"),
            ("user", f"{day} at {time} if possible"),
            ("assistant", f"Perfect — let me check {barber}'s availability for {day} at {time}... ✅ That slot is open! Just to confirm:\n\n📅 {day}\n⏰ {time}\n✂️ {service}\n💈 with {barber}\n\nShall I lock that in for you?"),
            ("user", "Yes please!"),
            ("assistant", f"Done! You're booked for {day} at {time}. You'll get a reminder 1 hour before. See you then! 🙌"),
        ],
        # Reschedule
        lambda name, barber, service, day, time: [
            ("user", "Hey I need to move my appointment"),
            ("assistant", f"No problem! Let me look up your booking... I see you're scheduled for a {service}. What new time works for you?"),
            ("user", f"Can we do {day} instead at {time}?"),
            ("assistant", f"Let me check availability for {day} at {time}... ✅ That works! I've moved your appointment to {day} at {time} with {barber}. See you then!"),
        ],
        # Price enquiry + booking
        lambda name, barber, service, day, time: [
            ("user", f"How much is a {service}?"),
            ("assistant", f"A {service} is ${'35' if service == 'Fade' else '30' if service == 'Haircut' else '45' if 'Beard' in service and 'Trim' not in service else '20' if service == 'Beard Trim' else '25'}. Want to book one?"),
            ("user", f"Yeah, {day} at {time} with {barber}"),
            ("assistant", f"Got it! Booking you in for {day} at {time} with {barber} for a {service}. Your name?"),
            ("user", name),
            ("assistant", f"You're all set, {name.split()[0]}! See you {day} at {time}. 💈"),
        ],
    ]

    today = date.today()
    used = set()

    with get_db() as conn:
        for i, (phone, client) in enumerate(zip(CLIENT_PHONES[:12], CLIENT_NAMES[:12])):
            barber = random.choice(BARBERS)
            service = random.choice(SERVICES)
            # Spread over last 7 days
            appt_date = today - timedelta(days=random.randint(0, 6))
            day_label = appt_date.strftime("%A, %B %-d")
            hour = random.choice([9, 10, 11, 13, 14, 15, 16])
            time_label = f"{hour}:00 {'AM' if hour < 12 else 'PM'}"

            tpl = random.choice(templates)
            messages = tpl(client, barber, service, day_label, time_label)

            # Store conversation
            with conn.cursor() as cur:
                for role, text in messages:
                    content = json.dumps([{"type": "text", "text": text}])
                    cur.execute("""
                        INSERT INTO conversations (shop_id, phone, role, content, created_at)
                        VALUES (%s, %s, %s, %s, NOW() - %s * INTERVAL '1 hour')
                        ON CONFLICT DO NOTHING
                    """, (SHOP_ID, phone, role, content, random.randint(1, 168)))
        conn.commit()
    print(f"✓ Seeded conversations for {len(CLIENT_PHONES[:12])} clients")


def extend_trial():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE shops SET trial_ends_at = NOW() + INTERVAL '90 days' WHERE id = %s",
                (SHOP_ID,)
            )
        conn.commit()
    print("✓ Trial extended 90 days")


def update_shop_name():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE shops SET name = %s WHERE id = %s",
                ("Kings Cut Barbershop", SHOP_ID)
            )
        conn.commit()
    print("✓ Shop name set to Kings Cut Barbershop")


if __name__ == "__main__":
    print("Seeding demo data...")
    update_shop_name()
    seed_barbers()
    seed_conversations()
    extend_trial()
    print("\nDemo shop is ready. Log in at http://localhost:8000/dashboard/login")
    print("  Email: admin@test.com")
    print("  Password: test")
