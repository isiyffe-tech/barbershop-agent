"""
Weekly stats email — run every Monday morning.

Sends each shop owner a summary of last week's appointments.

Cron example (Monday at 9 AM):
  0 9 * * 1 /usr/bin/python3 /path/to/barbershop-agent/stats.py

Required env vars:
  SMTP_HOST  — e.g. smtp.gmail.com
  SMTP_PORT  — e.g. 587
  SMTP_USER  — your email address / SMTP username
  SMTP_PASS  — app password or SMTP password
  SMTP_FROM  — From address (can equal SMTP_USER)
"""
from dotenv import load_dotenv
load_dotenv()

import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from database import init_db, get_all_shops
from calendar_tools import get_week_stats

init_db()

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_FROM = os.getenv("SMTP_FROM", SMTP_USER)


def send_email(to: str, subject: str, html: str):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = SMTP_FROM
    msg["To"]      = to
    msg.attach(MIMEText(html, "html"))

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.ehlo()
        server.starttls()
        server.login(SMTP_USER, SMTP_PASS)
        server.sendmail(SMTP_FROM, to, msg.as_string())


def build_email_html(shop_name: str, stats: dict) -> str:
    by_barber_rows = "".join(
        f"<tr><td style='padding:4px 12px 4px 0'>{barber}</td>"
        f"<td style='padding:4px 0'><strong>{count}</strong></td></tr>"
        for barber, count in sorted(stats["by_barber"].items(), key=lambda x: -x[1])
    )

    by_day_rows = "".join(
        f"<tr><td style='padding:4px 12px 4px 0'>{day}</td>"
        f"<td style='padding:4px 0'><strong>{count}</strong></td></tr>"
        for day, count in sorted(stats["by_day"].items(), key=lambda x: -x[1])
    )

    busiest = f"<p>📅 <strong>Busiest day:</strong> {stats['busiest_day']}</p>" if stats["busiest_day"] else ""

    return f"""
    <div style="font-family:sans-serif;max-width:520px;margin:0 auto;color:#111">
      <h2 style="margin-bottom:4px">✂ Weekly Report — {shop_name}</h2>
      <p style="color:#888;margin-top:0">{stats['week_start']} – {stats['week_end']}</p>

      <div style="background:#f9f9f9;border-radius:12px;padding:20px 24px;margin:20px 0">
        <p style="font-size:2rem;font-weight:700;margin:0">{stats['total']}</p>
        <p style="color:#555;margin:4px 0 0">total appointments</p>
      </div>

      {busiest}

      <h3 style="margin-bottom:8px">By barber</h3>
      <table style="border-collapse:collapse">{by_barber_rows}</table>

      <h3 style="margin-bottom:8px;margin-top:20px">By day</h3>
      <table style="border-collapse:collapse">{by_day_rows}</table>

      <p style="color:#aaa;font-size:12px;margin-top:32px">
        This report was generated automatically by your Barbershop AI agent.
      </p>
    </div>
    """


def send_stats_for_shop(shop: dict):
    owner_email = shop.get("owner_email")
    if not owner_email:
        print(f"No owner email for shop {shop['name']}, skipping.")
        return

    try:
        stats = get_week_stats(shop)
    except Exception as e:
        print(f"Could not fetch stats for {shop['name']}: {e}")
        return

    if stats["total"] == 0:
        print(f"No appointments last week for {shop['name']}, skipping email.")
        return

    subject = f"Weekly Report: {stats['total']} appointments — {shop['name']}"
    html = build_email_html(shop["name"], stats)

    try:
        send_email(owner_email, subject, html)
        print(f"Stats email sent to {owner_email} for shop {shop['name']}")
    except Exception as e:
        print(f"Failed to send stats email to {owner_email}: {e}")


if __name__ == "__main__":
    if not SMTP_HOST:
        print("SMTP_HOST not set — skipping stats email.")
    else:
        for shop in get_all_shops():
            send_stats_for_shop(shop)
