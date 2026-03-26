from dotenv import load_dotenv
load_dotenv()

import os
from fastapi import FastAPI, Form, Response, HTTPException, Request
from starlette.middleware.sessions import SessionMiddleware
from twilio.twiml.messaging_response import MessagingResponse
from twilio.request_validator import RequestValidator
from agent import BarberAgent
from billing import handle_webhook as handle_stripe_webhook, is_shop_active
from database import get_shop_by_twilio_number, update_shop_subscription
from dashboard import router as dashboard_router
from booking import router as booking_router
from elevenlabs_voice import router as elevenlabs_router
import uvicorn

app = FastAPI()

# SessionMiddleware must be added before routes are registered.
# SESSION_SECRET should be set in .env — generate with: openssl rand -hex 32
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SESSION_SECRET", "change-me-in-production"),
)

app.include_router(dashboard_router)
app.include_router(booking_router)
app.include_router(elevenlabs_router)

agent = BarberAgent()

TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")


def validate_twilio_request(request: Request, form_data: dict) -> bool:
    """Verify the request actually came from Twilio."""
    if not TWILIO_AUTH_TOKEN:
        return True  # Skip validation in dev if no token set
    validator = RequestValidator(TWILIO_AUTH_TOKEN)
    signature = request.headers.get("X-Twilio-Signature", "")
    url = str(request.url)
    return validator.validate(url, form_data, signature)


async def _handle_message(request: Request, From: str, To: str, Body: str) -> Response:
    """Shared handler for WhatsApp and SMS webhooks."""
    form_data = await request.form()
    if not validate_twilio_request(request, dict(form_data)):
        raise HTTPException(status_code=403, detail="Invalid Twilio signature")

    shop = get_shop_by_twilio_number(To)
    if not shop:
        raise HTTPException(status_code=404, detail=f"No shop configured for number {To}")

    if not is_shop_active(shop):
        resp = MessagingResponse()
        resp.message(
            "Sorry, this service is temporarily unavailable. "
            "Please contact the shop directly to book an appointment."
        )
        return Response(content=str(resp), media_type="application/xml")

    channel = "WhatsApp" if From.startswith("whatsapp:") else "SMS"
    print(f"[{channel}] Shop: {shop['name']} | From: {From} | Message: {Body}")

    reply_text = agent.handle_message(shop, From, Body)

    print(f"[{channel}] Reply: {reply_text}")

    resp = MessagingResponse()
    resp.message(reply_text)
    return Response(content=str(resp), media_type="application/xml")


@app.post("/webhook/whatsapp")
async def whatsapp_webhook(
    request: Request,
    From: str = Form(...),
    To: str = Form(...),
    Body: str = Form(...),
):
    return await _handle_message(request, From, To, Body)


@app.post("/webhook/sms")
async def sms_webhook(
    request: Request,
    From: str = Form(...),
    To: str = Form(...),
    Body: str = Form(...),
):
    return await _handle_message(request, From, To, Body)


@app.post("/webhook/stripe")
async def stripe_webhook(request: Request):
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    try:
        result = handle_stripe_webhook(payload, sig_header)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if result:
        update_shop_subscription(
            result["shop_id"],
            result["subscription_id"],
            result["status"],
            result["tier"],
        )

    return {"ok": True}


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=True)
