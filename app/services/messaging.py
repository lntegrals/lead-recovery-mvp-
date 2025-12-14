from datetime import datetime, timezone
from typing import Optional
from twilio.rest import Client as TwilioClient
from ..config import settings
from ..models import Message, Lead

STOP_KEYWORDS = {"stop","unsubscribe","cancel","quit","end"}
WRONG_NUMBER_PHRASES = ["wrong number", "not me", "not my number", "dont know", "do not know"]

def now_utc():
    return datetime.now(timezone.utc)

def build_message_1(business_name: str, booking_url: str, first_name: Optional[str]) -> str:
    prefix = f"Hi{f' {first_name}' if first_name else ''} — "
    return (
        f"{prefix}this is {business_name}. Sorry we missed your call. "
        f"Want to book an appointment? Here’s the link: {booking_url}"
    )

def build_message_2(booking_url: str) -> str:
    return f"Just checking in — would you like help scheduling a time? {booking_url}"

def build_message_3(booking_url: str) -> str:
    return f"Last quick follow-up — reply “1” and we’ll help you pick a time, or book here: {booking_url}"

def classify_inbound(body: str) -> str:
    b = (body or "").strip().lower()
    if any(k in b.split() for k in STOP_KEYWORDS) or b in STOP_KEYWORDS:
        return "stop"
    if any(phrase in b for phrase in WRONG_NUMBER_PHRASES):
        return "wrong_number"
    if b in {"1", "yes", "y", "book", "booking", "schedule", "appointment"}:
        return "wants_booking"
    if "price" in b or "cost" in b:
        return "pricing"
    return "other"

def twilio_send_sms(to_phone: str, body: str) -> Optional[str]:
    if not settings.TWILIO_ACCOUNT_SID or not settings.TWILIO_AUTH_TOKEN:
        raise RuntimeError("Twilio not configured (TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN).")
    tw = TwilioClient(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
    if settings.TWILIO_MESSAGING_SERVICE_SID:
        msg = tw.messages.create(to=to_phone, body=body, messaging_service_sid=settings.TWILIO_MESSAGING_SERVICE_SID)
    elif settings.TWILIO_FROM_NUMBER:
        msg = tw.messages.create(to=to_phone, body=body, from_=settings.TWILIO_FROM_NUMBER)
    else:
        raise RuntimeError("Set TWILIO_MESSAGING_SERVICE_SID or TWILIO_FROM_NUMBER.")
    return msg.sid

def log_outbound(db, lead: Lead, body: str, twilio_sid: Optional[str]):
    m = Message(lead_id=lead.id, direction="outbound", body=body, twilio_sid=twilio_sid)
    db.add(m)
    lead.last_outbound_at = now_utc()
    lead.last_contact_at = now_utc()
    db.commit()

def log_inbound(db, lead: Lead, body: str, twilio_sid: Optional[str]):
    m = Message(lead_id=lead.id, direction="inbound", body=body, twilio_sid=twilio_sid)
    db.add(m)
    lead.last_inbound_at = now_utc()
    lead.last_contact_at = now_utc()
    db.commit()
