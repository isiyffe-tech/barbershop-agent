# Barbershop AI Agent — Claude Code Project Guide

## What This Is
An AI receptionist for barbershops delivered via WhatsApp. Clients text to book/reschedule/cancel haircut appointments. The agent (powered by Claude) handles the full conversation and writes bookings directly to Google Calendar. Shop owners get a 24/7 receptionist with zero overhead.

**Stack:** Python · FastAPI · Twilio WhatsApp · Claude API (tool use) · Google Calendar API

---

## Project Structure
```
barbershop-agent/
├── main.py            # FastAPI server, Twilio webhook handler
├── agent.py           # BarberAgent class — agentic loop with Claude
├── calendar_tools.py  # Google Calendar integration (7 tools)
├── database.py        # SQLite persistence (conversations + reminder dedup)
├── reminder.py        # Cron script — sends WhatsApp reminders 1hr before appointments
├── requirements.txt
├── .env.example       # Copy to .env and fill in
└── CLAUDE.md          # This file
```

---

## Setup

### 1. Environment
```bash
cd barbershop-agent
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill in .env with real values (see Keys section below)
```

### 2. Required Keys (.env)
| Variable | Where to get it |
|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com |
| `TWILIO_ACCOUNT_SID` | console.twilio.com |
| `TWILIO_AUTH_TOKEN` | console.twilio.com |
| `DATABASE_URL` | Postgres connection string, e.g. `postgresql://user:pass@host/dbname` |
| `SUPABASE_URL` | From Supabase project settings |
| `SUPABASE_KEY` | Supabase anon/public key |
| `SESSION_SECRET` | Random string: `openssl rand -hex 32` |
| `STRIPE_SECRET_KEY` | Stripe dashboard → Developers → API keys |
| `STRIPE_WEBHOOK_SECRET` | `stripe listen --forward-to localhost:8000/webhook/stripe` |
| `STRIPE_PRICE_STARTER` | Stripe dashboard → Products → create $29/mo price |
| `STRIPE_PRICE_PRO` | Stripe dashboard → Products → create $79/mo price |
| `STRIPE_PRICE_STUDIO` | Stripe dashboard → Products → create $149/mo price |
| `SMTP_HOST` | e.g. smtp.gmail.com (for weekly stats email) |
| `SMTP_PORT` | e.g. 587 |
| `SMTP_USER` | SMTP username / sender address |
| `SMTP_PASS` | SMTP password or app password |
| `SMTP_FROM` | From address (defaults to SMTP_USER) |

### 3. Google Calendar OAuth
- Place `credentials.json` (OAuth2 client secret from Google Cloud Console) in project root
- On first run, a browser window opens to authorize — creates `token.pickle`
- Scopes needed: `https://www.googleapis.com/auth/calendar`

### 4. Dashboard Setup (Sprint 3)

**Supabase — create a shop owner account:**
1. Supabase dashboard → Authentication → Users → Add User
2. Enter the owner's email + password

**Link the Supabase user to the shop:**
```sql
UPDATE shops SET owner_email = 'owner@example.com' WHERE id = 1;
```

The login flow: Supabase verifies the password → app looks up shop by `owner_email` → stores `shop_id` in a signed session cookie.

Dashboard URL: `https://<your-domain>/dashboard`

---

### 5. Add a Shop to the Database

All shop config lives in Postgres now. Insert a row into `shops` and `barbers`:

```sql
INSERT INTO shops (name, timezone, open_hour, close_hour, slot_minutes,
                   twilio_number, google_calendar_id, google_token_b64, google_credentials_json)
VALUES (
    'My Barbershop',
    'America/New_York',
    9, 18, 30,
    'whatsapp:+14155238886',   -- your Twilio WhatsApp number
    'primary',                  -- or your calendar ID
    '<base64 token>',           -- from: base64 -i token.pickle | tr -d '\n'
    '<credentials json>'        -- raw contents of credentials.json
) RETURNING id;

-- then insert barbers (use the shop id returned above)
INSERT INTO barbers (shop_id, name) VALUES (1, 'Carlos'), (1, 'Miguel'), (1, 'Jose');
```

The webhook routes incoming messages by the `To` field (shop's Twilio number) → looks up the shop row.

**Enable Google Review follow-ups:**
```sql
UPDATE shops SET google_review_url = 'https://g.page/r/YOUR_PLACE_ID/review' WHERE id = 1;
```

**Enable SMS:** Point your Twilio SMS number's webhook to `https://<your-domain>/webhook/sms`. The shop lookup works the same way — match `To` to `shops.twilio_number`.

**Cron jobs (all scripts):**
```
*/15 * * * * python /path/to/reminder.py
*/15 * * * * python /path/to/followup.py
0 9 * * 1   python /path/to/stats.py
```

### 5. Run
```bash
uvicorn main:app --reload --port 8000
# Expose locally with: ngrok http 8000
# Set Twilio webhook URL to: https://<ngrok-url>/webhook/whatsapp
```

### 6. Deploy to Railway

**One-time prep (run locally first):**
```bash
# 1. Complete Google OAuth locally to generate token.pickle
python -c "from calendar_tools import get_calendar_service; get_calendar_service()"

# 2. Encode the token for Railway
base64 -i token.pickle | tr -d '\n'   # copy this output

# 3. Encode credentials.json (optional, if you want it in env too)
cat credentials.json | tr -d '\n'     # copy the raw JSON
```

**Railway setup:**
```bash
# Install Railway CLI
npm i -g @railway/cli

# Login and deploy
railway login
railway init        # creates a new project
railway up          # deploys from Dockerfile

# Set all env vars from .env.example
railway variables set ANTHROPIC_API_KEY=... TWILIO_ACCOUNT_SID=... (etc)
railway variables set GOOGLE_TOKEN_B64="<base64 output from above>"
railway variables set DB_PATH=/data/barbershop.db

# Add a persistent volume for SQLite
# Railway dashboard → your service → Volumes → Add volume → mount at /data
```

**After deploy:**
- Copy the Railway public URL
- Set Twilio webhook: `https://<your-railway-url>/webhook/whatsapp`

### 7. Reminder Cron
```bash
# Run manually
python reminder.py

# Or add to crontab (every 15 min):
# */15 * * * * /path/to/venv/bin/python /path/to/reminder.py
```

---

## Architecture

### Request Flow
```
WhatsApp client
    → Twilio
    → POST /webhook/whatsapp (main.py)
    → BarberAgent.handle_message(phone, body) (agent.py)
    → Claude API with 4 tools
    → calendar_tools.py → Google Calendar API
    → returns text reply
    → TwiML response back to Twilio
    → WhatsApp client receives reply
```

### BarberAgent (agent.py)
- Maintains per-phone conversation history in a dict (in-memory — resets on restart)
- Agentic loop: calls Claude, handles `tool_use` stop reason, feeds results back, repeats until `end_turn`
- System prompt includes current date/time and shop name from env
- Model: `claude-sonnet-4-6`

### Calendar Tools (calendar_tools.py)
| Tool | Description |
|---|---|
| `list_barbers()` | Returns barber names from env |
| `check_availability(date, barber_name?)` | Returns available + taken slots for a date |
| `get_barber_schedule(barber_name, date)` | Returns a barber's existing appointments |
| `book_appointment(client_name, client_phone, date, time, barber_name, service)` | Creates Google Calendar event |

---

## Current Limitations
- **Single-tenant** — all config is env vars, one shop per deployment (Sprint 2)

---

## Conversation Playbooks

The agent should reliably handle these flows:

### 1. New Booking (happy path)
Client says they want a haircut → agent collects name, date, time, barber → checks availability → confirms summary → books

### 2. Fully Booked
Agent finds no slots → immediately suggests next 2 available days

### 3. Reschedule (TODO)
"Move my appointment to Friday" → lookup existing by phone → cancel old → book new → confirm

### 4. Cancel (TODO)
"Cancel my appointment" → confirm which one → delete from calendar → confirm

### 5. Lookup (TODO)
"When is my appointment?" → query calendar by phone number → reply with details

### 6. Off-hours
Client messages at 11pm → agent still responds, books for next day minimum

### 7. Unknown intent
"Do you do cornrows?" → answer from shop info or redirect: "I handle bookings — want to schedule a visit?"

---

## Roadmap

### Sprint 1 — Harden MVP
- [x] Persistent conversations (SQLite — `database.py`)
- [x] `reschedule_appointment` tool
- [x] `cancel_appointment` tool
- [x] `get_my_appointments` tool (lookup by phone)
- [x] Reminder dedup (log sent reminders in `sent_reminders` table)
- [x] Deploy config (Railway + Dockerfile)

### Sprint 2 — Multi-tenant
- [x] Postgres schema: `shops`, `barbers`, `conversations`, `sent_reminders`
- [x] Per-shop config in DB (replace env vars)
- [x] Per-shop Google OAuth token storage
- [x] Webhook routing: Twilio number → shop

### Sprint 3 — Dashboard
- [x] Shop owner login (Supabase auth + signed session cookie)
- [x] Today's bookings view
- [x] Conversation log view (HTMX thread panel)
- [x] Settings: barbers, hours, services

### Sprint 4 — Billing
- [x] Stripe integration (Checkout + Customer Portal + webhooks)
- [x] Subscription tiers: Starter ($29), Pro ($79), Studio ($149)
- [x] Trial period (14 days, no card required)
- [x] Subscription gating (dashboard + WhatsApp agent)

### Sprint 5 — Growth
- [x] Post-visit follow-up + Google Review link (`followup.py`)
- [x] Multi-language (auto-detect, reply in kind — system prompt)
- [x] Waitlist feature (`join_waitlist` tool + `followup.py` notifications)
- [x] Weekly stats email to shop owners (`stats.py`)
- [x] SMS channel — `/webhook/sms` endpoint, shared handler with WhatsApp

---

## Key Decisions
| Decision | Choice | Reason |
|---|---|---|
| Conversation persistence | Postgres | Already need it for multi-tenant |
| Hosting | Railway or Fly.io | Easy deploys, HTTPS included |
| Dashboard | HTMX + FastAPI | Stay in Python, ship fast |
| Calendar backend | Google Calendar first | Abstract interface for future (Calendly, Square) |
| WhatsApp routing | One Twilio number per shop | Simpler UX |
| Auth | Supabase | Solves auth + DB hosting together |

---

## Testing Locally (without real WhatsApp)
You can test the agent directly in Python:
```python
from agent import BarberAgent
agent = BarberAgent()
print(agent.handle_message("+15551234567", "Hi, I want to book a haircut"))
```
Make sure `credentials.json` and a valid `.env` are present.
