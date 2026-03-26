"""
Stripe billing integration.

Env vars:
    STRIPE_SECRET_KEY     — sk_live_... or sk_test_...
    STRIPE_WEBHOOK_SECRET — whsec_...
    STRIPE_PRICE_STARTER  — price_... ($29/mo)
    STRIPE_PRICE_PRO      — price_... ($79/mo)
    STRIPE_PRICE_STUDIO   — price_... ($149/mo)
"""
import os
from datetime import datetime, timezone

import stripe

stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")
WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")

PRICE_IDS = {
    "starter": os.getenv("STRIPE_PRICE_STARTER", ""),
    "pro":     os.getenv("STRIPE_PRICE_PRO", ""),
    "studio":  os.getenv("STRIPE_PRICE_STUDIO", ""),
}

TIERS = {
    "starter": {
        "name": "Starter",
        "price": 29,
        "max_barbers": 2,
        "description": "Perfect for solo barbers",
        "features": ["Up to 2 barbers", "Unlimited bookings", "24/7 WhatsApp agent", "Appointment reminders"],
    },
    "pro": {
        "name": "Pro",
        "price": 79,
        "max_barbers": 5,
        "description": "For growing shops",
        "features": ["Up to 5 barbers", "Unlimited bookings", "24/7 WhatsApp agent", "Appointment reminders"],
    },
    "studio": {
        "name": "Studio",
        "price": 149,
        "max_barbers": None,
        "description": "For large studios",
        "features": ["Unlimited barbers", "Unlimited bookings", "24/7 WhatsApp agent", "Appointment reminders"],
    },
}


def is_shop_active(shop: dict) -> bool:
    """Returns True if the shop has an active subscription or valid trial."""
    status = shop.get("subscription_status", "trialing")
    if status == "active":
        return True
    if status == "trialing":
        trial_end = shop.get("trial_ends_at")
        if not trial_end:
            return True  # No end date set — treat as active
        if trial_end.tzinfo is None:
            trial_end = trial_end.replace(tzinfo=timezone.utc)
        return trial_end > datetime.now(timezone.utc)
    return False


def trial_days_remaining(shop: dict) -> int | None:
    """Returns days left in trial, or None if not in trial."""
    if shop.get("subscription_status") != "trialing":
        return None
    trial_end = shop.get("trial_ends_at")
    if not trial_end:
        return None
    if trial_end.tzinfo is None:
        trial_end = trial_end.replace(tzinfo=timezone.utc)
    delta = trial_end - datetime.now(timezone.utc)
    return max(0, delta.days)


def get_or_create_customer(shop: dict) -> str:
    """Returns existing Stripe customer ID, or creates a new one."""
    from database import update_shop_stripe_customer
    if shop.get("stripe_customer_id"):
        return shop["stripe_customer_id"]
    customer = stripe.Customer.create(
        email=shop.get("owner_email") or "",
        name=shop["name"],
        metadata={"shop_id": str(shop["id"])},
    )
    update_shop_stripe_customer(shop["id"], customer.id)
    return customer.id


def create_checkout_session(shop: dict, tier: str, success_url: str, cancel_url: str) -> str:
    """Creates a Stripe Checkout Session and returns the redirect URL."""
    price_id = PRICE_IDS.get(tier)
    if not price_id:
        raise ValueError(f"No Stripe price configured for tier '{tier}'")
    customer_id = get_or_create_customer(shop)
    session = stripe.checkout.Session.create(
        customer=customer_id,
        mode="subscription",
        line_items=[{"price": price_id, "quantity": 1}],
        success_url=success_url,
        cancel_url=cancel_url,
        subscription_data={"metadata": {"shop_id": str(shop["id"]), "tier": tier}},
        allow_promotion_codes=True,
    )
    return session.url


def create_portal_session(shop: dict, return_url: str) -> str:
    """Creates a Stripe Customer Portal session and returns the redirect URL."""
    customer_id = get_or_create_customer(shop)
    session = stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=return_url,
    )
    return session.url


def handle_webhook(payload: bytes, sig_header: str) -> dict | None:
    """
    Validates and parses a Stripe webhook event.
    Returns {shop_id, subscription_id, status, tier} for events that require a DB update,
    or None if no action is needed.
    Raises ValueError on invalid signature.
    """
    try:
        event = stripe.Webhook.construct_event(payload, sig_header, WEBHOOK_SECRET)
    except stripe.error.SignatureVerificationError as e:
        raise ValueError(f"Invalid Stripe signature: {e}")

    if event.type in ("customer.subscription.created", "customer.subscription.updated"):
        sub = event.data.object
        shop_id = sub.metadata.get("shop_id")
        if not shop_id:
            return None
        return {
            "shop_id": int(shop_id),
            "subscription_id": sub.id,
            "status": sub.status,
            "tier": sub.metadata.get("tier", "starter"),
        }

    if event.type == "customer.subscription.deleted":
        sub = event.data.object
        shop_id = sub.metadata.get("shop_id")
        if not shop_id:
            return None
        return {
            "shop_id": int(shop_id),
            "subscription_id": sub.id,
            "status": "canceled",
            "tier": None,
        }

    if event.type == "invoice.payment_failed":
        invoice = event.data.object
        sub_id = invoice.get("subscription")
        if sub_id:
            from database import get_shop_by_subscription_id
            shop = get_shop_by_subscription_id(sub_id)
            if shop:
                return {
                    "shop_id": shop["id"],
                    "subscription_id": sub_id,
                    "status": "past_due",
                    "tier": shop.get("subscription_tier"),
                }

    return None
