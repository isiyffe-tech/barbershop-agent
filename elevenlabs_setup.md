# ElevenLabs Voice Receptionist — Setup Guide

Customers call (or click "Talk to AI") and are immediately connected to an AI
that can check availability, book, reschedule, and cancel appointments — the
same logic the WhatsApp agent uses, but fully voice-native.

---

## How it works

```
Visitor clicks widget  ──▶  Browser WebRTC  ──▶  ElevenLabs Voice Agent
                                                         │
                                             calls your webhook tool
                                                         │
                              POST /webhook/elevenlabs/tool/{slug}
                                                         │
                                              calendar_tools.py
                                                         │
                                           Google Calendar API
```

For **real phone calls**: ElevenLabs lets you assign a Twilio number to your
agent. Customers call a regular phone number, ElevenLabs answers, and the
same webhook flow runs.

---

## Step 1 — Get your ElevenLabs API key

1. Sign up / log in at https://elevenlabs.io
2. Go to **Profile → API Keys** → create a new key
3. Copy it into `.env`:
   ```
   ELEVENLABS_API_KEY=sk_...
   ```

---

## Step 2 — Create a Conversational AI agent

1. ElevenLabs dashboard → **Conversational AI → Agents → + Create agent**
2. Pick **Blank template**
3. **First message** (what the AI says immediately):
   ```
   Hey! Welcome to [Shop Name]. I'm your AI receptionist.
   I can check availability, book, reschedule, or cancel an appointment.
   How can I help you today?
   ```
4. **System prompt** — paste this, filling in your shop details:

   ```
   You are the AI receptionist for [Shop Name], a barbershop.
   You speak in a friendly, professional tone.
   Keep answers brief — this is a phone call.

   Shop hours: Monday–Saturday, 9 AM to 6 PM.
   Services offered: Haircut ($30), Fade ($35), Haircut + Beard ($45),
                     Beard Trim ($20), Kids Cut ($25).
   Barbers: Carlos, Miguel, Jose.

   When booking you MUST collect:
   - Client's first and last name
   - Preferred date (confirm "2025-03-25" format before calling the tool)
   - Preferred time
   - Service (default to Haircut if not specified)
   - Barber preference (default to first available)

   Always confirm the details aloud before calling book_appointment.
   Today's date: use the current date context provided in each call.
   Date format for tools: YYYY-MM-DD.  Time format: HH:MM (24h).
   ```

5. **Voice**: pick any voice you like (recommended: Aria or Charlie for approachable tone)
6. **Language**: English (add more if needed)
7. Save → copy the **Agent ID** → add to `.env`:
   ```
   ELEVENLABS_AGENT_ID=agent_...
   ```

---

## Step 3 — Add tools to the agent

In the agent editor → **Tools** tab → **+ Add tool** → **Webhook** for each
of the following. All tools point to the same webhook URL:

```
https://<your-domain>/webhook/elevenlabs/tool/<shop-slug>
```

Replace `<your-domain>` with your Railway/Fly URL and `<shop-slug>` with the
`slug` value in your `shops` table (e.g. `elite-cuts`).

### Tool 1 — shop_info
```
Name:         shop_info
Description:  Returns shop hours, barber list, and service duration.
Method:       POST
URL:          https://<your-domain>/webhook/elevenlabs/tool/<shop-slug>
Parameters:   (none)
```

### Tool 2 — list_barbers
```
Name:         list_barbers
Description:  Returns the names of all available barbers.
Method:       POST
URL:          https://<your-domain>/webhook/elevenlabs/tool/<shop-slug>
Parameters:   (none)
```

### Tool 3 — check_availability
```
Name:         check_availability
Description:  Returns available appointment slots for a given date.
              Call this before booking so you know which times are open.
Method:       POST
URL:          https://<your-domain>/webhook/elevenlabs/tool/<shop-slug>
Parameters:
  date         string  required  Date in YYYY-MM-DD format (e.g. 2025-03-25)
  barber_name  string  optional  Barber to check for (omit for any barber)
```

### Tool 4 — book_appointment
```
Name:         book_appointment
Description:  Books an appointment. Always call check_availability first.
Method:       POST
URL:          https://<your-domain>/webhook/elevenlabs/tool/<shop-slug>
Parameters:
  client_name  string  required  Customer's full name
  date         string  required  YYYY-MM-DD
  time         string  required  HH:MM (24h, e.g. 14:30)
  barber_name  string  optional  Barber name (defaults to first available)
  service      string  optional  Service name (defaults to "Haircut")
  client_phone string  optional  Customer phone (auto-filled for phone calls)
```

### Tool 5 — get_my_appointments
```
Name:         get_my_appointments
Description:  Looks up upcoming appointments for the caller's phone number.
Method:       POST
URL:          https://<your-domain>/webhook/elevenlabs/tool/<shop-slug>
Parameters:
  client_phone string  optional  Phone number (auto-filled for phone calls)
```

### Tool 6 — cancel_appointment
```
Name:         cancel_appointment
Description:  Cancels an appointment.
Method:       POST
URL:          https://<your-domain>/webhook/elevenlabs/tool/<shop-slug>
Parameters:
  client_phone    string  optional  Caller's phone (auto-filled)
  appointment_id  string  optional  Google Calendar event ID (if known)
```

### Tool 7 — reschedule_appointment
```
Name:         reschedule_appointment
Description:  Moves an existing appointment to a new date and time.
Method:       POST
URL:          https://<your-domain>/webhook/elevenlabs/tool/<shop-slug>
Parameters:
  date         string  required  New date YYYY-MM-DD
  time         string  required  New time HH:MM
  client_phone    string  optional  Caller's phone (auto-filled)
  appointment_id  string  optional  Google Calendar event ID (if known)
```

### Secure the webhook (recommended)
After adding all tools, ElevenLabs shows a **Webhook secret** at the top of
the Tools page. Copy it and add to `.env`:
```
ELEVENLABS_WEBHOOK_SECRET=whsec_...
```
This lets `elevenlabs_voice.py` verify requests are genuinely from ElevenLabs.

---

## Step 4 — Add the widget to your website

### Option A — Public agent ID (quick, fine for testing)

In `landing_pages/index.html`, find the `<elevenlabs-convai>` tag and replace
`REPLACE_WITH_YOUR_AGENT_ID` with your actual agent ID:

```html
<elevenlabs-convai agent-id="agent_xxxxxxxx" ...></elevenlabs-convai>
```

### Option B — Signed token (production, keeps agent ID server-side)

Replace the `agent-id` attribute with `signed-url`:

```html
<elevenlabs-convai
  signed-url="/api/elevenlabs/token"
  style="--11labs-button-bg:#25D366; --11labs-button-color:#fff;"
></elevenlabs-convai>
```

ElevenLabs will call `GET /api/elevenlabs/token` on your server to fetch a
short-lived token. Your agent ID never appears in the page source.

For multi-tenant (per-shop widget), use:
```html
signed-url="/api/elevenlabs/token/elite-cuts"
```

---

## Step 5 — Real phone calls (optional)

1. ElevenLabs dashboard → **Phone Numbers** → **+ Add number**
2. Either:
   - **Buy a new number** — ElevenLabs provisions a Twilio number for you
   - **Import your Twilio number** — provide your Twilio SID + Auth Token
3. Assign it to your agent
4. Done — when customers call that number, ElevenLabs answers and the agent
   runs exactly as it does on the web widget. The caller's phone number is
   passed to your webhook in `raw["call"]["phone_number"]`, so bookings are
   automatically linked to their number.

---

## Step 6 — Test it

```bash
# Test the token endpoint
curl http://localhost:8000/api/elevenlabs/token

# Test a tool call (simulates ElevenLabs calling your webhook)
curl -X POST http://localhost:8000/webhook/elevenlabs/tool/your-shop-slug \
  -H "Content-Type: application/json" \
  -d '{
    "tool_name": "check_availability",
    "parameters": {"date": "2025-03-25"},
    "conversation_id": "test-123",
    "agent_id": "test"
  }'
# Expected: {"result":"On March 25th I have openings at ..."}

curl -X POST http://localhost:8000/webhook/elevenlabs/tool/your-shop-slug \
  -H "Content-Type: application/json" \
  -d '{
    "tool_name": "shop_info",
    "parameters": {},
    "conversation_id": "test-123",
    "agent_id": "test"
  }'
```

---

## Required pip package

```bash
pip install httpx
```

Add `httpx` to `requirements.txt`.

---

## Environment variables summary

| Variable | Where to get it |
|---|---|
| `ELEVENLABS_API_KEY` | elevenlabs.io → Profile → API Keys |
| `ELEVENLABS_AGENT_ID` | Agent page URL: `elevenlabs.io/app/conversational-ai/<id>` |
| `ELEVENLABS_WEBHOOK_SECRET` | Agent → Tools → Webhook secret (after adding first tool) |
