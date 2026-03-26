"""
Generate 5 landing page templates for the Barbershop AI booking platform
using the Claude API (claude-opus-4-6), then save them to landing_pages/.
"""
import os
import re
import anthropic

client = anthropic.Anthropic()

PRODUCT = """
Product: Barbershop AI
Tagline options: "Your AI receptionist, 24/7", "Book smarter. Cut better.", etc.

What it does:
- SaaS platform for barbershop owners
- AI agent answers WhatsApp messages from clients automatically
- Clients can book, reschedule, cancel appointments via WhatsApp chat
- Owner dashboard: see today's bookings, conversations, settings
- Public booking link (/book/your-shop) for walk-in web booking
- Google Calendar integration — appointments sync automatically
- Twilio WhatsApp number for the AI agent
- 14-day free trial, then $49/month (hypothetical pricing)
- Setup takes < 10 minutes

Target audience: Independent barbershop owners in the US
Pain points solved:
- Missed calls and no-shows
- Spending time on the phone scheduling instead of cutting
- No-shows with no reminder system
- Clients texting at 2am wanting to book
"""

TEMPLATES = [
    {
        "name": "bold_dark",
        "style": "Bold dark hero — dark charcoal/black background, neon green or electric blue accent, large brutalist typography, strong contrast. Think high-end modern barber aesthetic. Includes: hero with headline + CTA, 3 feature cards, a 'How it works' section, and a pricing CTA.",
    },
    {
        "name": "clean_minimal",
        "style": "Ultra-clean minimal SaaS — all white/off-white background, black text, thin lines, lots of whitespace, small elegant sans-serif. Very Apple/Linear.app inspired. Includes: hero, social proof bar (mock numbers like '500+ shops'), 3 benefits, testimonial quote, pricing card.",
    },
    {
        "name": "warm_barbershop",
        "style": "Classic barbershop warmth — warm cream/tan background, deep burgundy and gold accents, serif headings with a barbershop pole icon, vintage feel mixed with modern SaaS. Includes: hero, features grid, 'Works with WhatsApp' section, and a signup CTA.",
    },
    {
        "name": "gradient_modern",
        "style": "Bold gradient SaaS — vibrant purple-to-blue gradient hero, glassmorphism feature cards, floating UI mockup screenshot area (draw a fake phone screen with chat bubbles in HTML/CSS), dark footer. Very Stripe/Vercel inspired. Includes: hero with fake phone mockup, animated-looking stats, features, pricing section.",
    },
    {
        "name": "mobile_first",
        "style": "Mobile-first conversational — looks like a chat app or messaging UI, uses chat bubble UI elements to explain the product, WhatsApp green accent on white, playful and approachable. Includes: hero explaining product as a conversation, how it works as a chat thread visual, feature list, CTA.",
    },
]

SYSTEM = """You are Stitch, Anthropic's expert UI/HTML designer. You produce complete, self-contained,
production-quality HTML landing pages with no external dependencies except Tailwind CSS CDN.
Rules:
- Output ONLY raw HTML — no markdown, no code fences, no explanation
- Use <script src="https://cdn.tailwindcss.com"></script> for styling
- All CSS must be inline Tailwind classes or a <style> block — no external CSS files
- Include a realistic, complete landing page: hero, features, CTA at minimum
- Use placeholder text that sounds real and specific to the product
- Include a sticky nav with logo and "Start free trial" CTA button
- Make it look polished and professional — this is a real product
- Use SVG icons inline where appropriate (scissors ✂, phone, calendar, WhatsApp)
- Include a footer with copyright
- The page should be ~100-200 lines of well-structured HTML
"""

def extract_html(text: str) -> str:
    """Strip any accidental markdown fences."""
    text = text.strip()
    # Remove ```html ... ``` if present
    text = re.sub(r'^```(?:html)?\s*', '', text)
    text = re.sub(r'\s*```$', '', text)
    return text.strip()

def generate(template: dict) -> str:
    prompt = f"""Generate a complete landing page for this product:

{PRODUCT}

Design style: {template['style']}

Remember: output ONLY the raw HTML, starting with <!DOCTYPE html>."""

    print(f"  Generating '{template['name']}' ...", end="", flush=True)

    with client.messages.stream(
        model="claude-opus-4-6",
        max_tokens=8000,
        system=SYSTEM,
        messages=[{"role": "user", "content": prompt}],
    ) as stream:
        html = stream.get_final_message().content[0].text

    html = extract_html(html)
    print(" done.")
    return html


def main():
    out_dir = os.path.join(os.path.dirname(__file__), "landing_pages")
    os.makedirs(out_dir, exist_ok=True)

    for t in TEMPLATES:
        html = generate(t)
        path = os.path.join(out_dir, f"{t['name']}.html")
        with open(path, "w") as f:
            f.write(html)
        print(f"  Saved → {path}")

    print(f"\nAll 5 templates saved to {out_dir}/")


if __name__ == "__main__":
    main()
