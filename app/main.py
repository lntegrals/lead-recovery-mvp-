from fastapi import FastAPI, Depends, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session
from sqlalchemy import select
from datetime import datetime, timezone, timedelta

from .db import get_db
from .config import settings
from .models import Client, Lead, DNC
from .schemas import ClientCreate, LeadEvent
from .services.normalize import normalize_phone
from .services import messaging as msg

app = FastAPI(title="Lead Recovery MVP", version="0.1.0")

def require_admin(x_admin_key: str | None):
    if not x_admin_key or x_admin_key != settings.ADMIN_KEY:
        raise HTTPException(status_code=401, detail="Invalid admin key.")

def get_client_by_key(db: Session, client_key: str) -> Client:
    c = db.execute(select(Client).where(Client.client_key == client_key)).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=401, detail="Invalid client key.")
    return c

def is_dnc(db: Session, client_id: int, phone_e164: str) -> bool:
    d = db.execute(select(DNC).where(DNC.client_id == client_id, DNC.phone_e164 == phone_e164)).scalar_one_or_none()
    return d is not None

@app.get("/health")
def health():
    return {"ok": True, "version": app.version}

# -------------------- Admin APIs --------------------

@app.post("/admin/clients")
def admin_create_client(payload: ClientCreate, db: Session = Depends(get_db), x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    existing = db.execute(select(Client).where(Client.client_key == payload.client_key)).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=400, detail="client_key already exists.")
    c = Client(
        name=payload.name,
        timezone=payload.timezone,
        twilio_number=payload.twilio_number,
        booking_url=payload.booking_url,
        client_key=payload.client_key,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return {"id": c.id, "name": c.name, "timezone": c.timezone, "twilio_number": c.twilio_number, "booking_url": c.booking_url, "client_key": c.client_key}

@app.get("/admin/leads")
def admin_list_leads(db: Session = Depends(get_db), x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    items = db.execute(select(Lead).order_by(Lead.id.desc())).scalars().all()
    return [{
        "id": l.id,
        "client_id": l.client_id,
        "phone_e164": l.phone_e164,
        "first_name": l.first_name,
        "source": l.source,
        "status": l.status,
        "followup_stage": l.followup_stage,
        "last_outbound_at": l.last_outbound_at,
        "last_inbound_at": l.last_inbound_at,
        "last_contact_at": l.last_contact_at,
        "created_at": l.created_at,
    } for l in items]

@app.post("/admin/leads/{lead_id}/mark-booked")
def admin_mark_booked(lead_id: int, db: Session = Depends(get_db), x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found.")
    lead.status = "booked"
    db.commit()
    return {"ok": True, "lead_id": lead_id, "status": "booked"}

@app.post("/admin/leads/{lead_id}/mark-handled")
def admin_mark_handled(lead_id: int, db: Session = Depends(get_db), x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found.")
    lead.status = "handed_off"
    db.commit()
    return {"ok": True, "lead_id": lead_id, "status": "handed_off"}

# -------------------- Event APIs (client key) --------------------

@app.post("/event/missed-call")
def event_missed_call(payload: LeadEvent, db: Session = Depends(get_db), x_client_key: str | None = Header(default=None)):
    if not x_client_key:
        raise HTTPException(status_code=401, detail="Missing X-Client-Key header.")
    client = get_client_by_key(db, x_client_key)

    phone = normalize_phone(payload.from_phone)
    if not phone:
        raise HTTPException(status_code=400, detail="Missing from_phone.")
    if is_dnc(db, client.id, phone):
        return {"ok": True, "skipped": "DNC"}

    lead = db.execute(select(Lead).where(Lead.client_id == client.id, Lead.phone_e164 == phone)).scalar_one_or_none()
    if not lead:
        lead = Lead(client_id=client.id, phone_e164=phone, first_name=payload.first_name, source=payload.source, status="active", followup_stage=0)
        db.add(lead)
        db.commit()
        db.refresh(lead)

    if lead.status != "active":
        return {"ok": True, "lead_id": lead.id, "status": lead.status, "skipped": "not active"}

    body = msg.build_message_1(client.name, client.booking_url, lead.first_name)
    try:
        tw_sid = msg.twilio_send_sms(lead.phone_e164, body)
    except Exception as e:
        tw_sid = None  # demo mode / Twilio not configured

    msg.log_outbound(db, lead, body, tw_sid)
    lead.followup_stage = max(lead.followup_stage, 1)
    db.commit()

    return {"ok": True, "lead_id": lead.id, "status": lead.status, "followup_stage": lead.followup_stage}

@app.post("/event/web-lead")
def event_web_lead(payload: LeadEvent, db: Session = Depends(get_db), x_client_key: str | None = Header(default=None)):
    payload.source = "web_form"
    return event_missed_call(payload, db, x_client_key)

# -------------------- Twilio inbound SMS webhook --------------------

@app.post("/twilio/inbound-sms", response_class=PlainTextResponse)
async def twilio_inbound_sms(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    from_phone = normalize_phone(str(form.get("From", "")))
    to_phone = normalize_phone(str(form.get("To", "")))
    body = str(form.get("Body", "")).strip()
    sid = str(form.get("MessageSid", "")).strip() or None

    client = None
    if to_phone:
        client = db.execute(select(Client).where(Client.twilio_number == to_phone)).scalar_one_or_none()

    if not client:
        all_clients = db.execute(select(Client).order_by(Client.id.asc())).scalars().all()
        if len(all_clients) == 1:
            client = all_clients[0]
        else:
            return ""

    lead = db.execute(select(Lead).where(Lead.client_id == client.id, Lead.phone_e164 == from_phone)).scalar_one_or_none()
    if not lead:
        lead = Lead(client_id=client.id, phone_e164=from_phone, first_name=None, source="inbound_sms", status="active", followup_stage=0)
        db.add(lead)
        db.commit()
        db.refresh(lead)

    msg.log_inbound(db, lead, body, sid)

    kind = msg.classify_inbound(body)

    if kind in {"stop", "wrong_number"}:
        reason = "STOP" if kind == "stop" else "WRONG_NUMBER"
        if not is_dnc(db, client.id, from_phone):
            db.add(DNC(client_id=client.id, phone_e164=from_phone, reason=reason))
            db.commit()
        lead.status = "stopped"
        db.commit()
        try:
            confirm = (f"Got it — we won’t text you again. – {client.name}" if kind == "stop"
                       else f"Sorry about that — we’ll remove your number. – {client.name}")
            tw_sid = msg.twilio_send_sms(from_phone, confirm)
            msg.log_outbound(db, lead, confirm, tw_sid)
        except Exception:
            pass
        return ""

    if kind == "wants_booking":
        reply = f"Perfect — you can book here: {client.booking_url}. If you prefer, reply with a day/time window."
    elif kind == "pricing":
        reply = f"Happy to help — pricing depends on the service. If you’d like, book here or reply with what you want done: {client.booking_url}"
    else:
        reply = f"Thanks! If you’d like to book, here’s the link: {client.booking_url}. If you have a question, tell me what you’re looking for."

    try:
        tw_sid = msg.twilio_send_sms(from_phone, reply)
        msg.log_outbound(db, lead, reply, tw_sid)
    except Exception:
        pass

    return ""

# -------------------- Follow-up runner (admin) --------------------

@app.post("/jobs/run-followups")
def run_followups(db: Session = Depends(get_db), x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    now = datetime.now(timezone.utc)

    leads = db.execute(select(Lead).where(Lead.status == "active")).scalars().all()
    sent = 0

    for lead in leads:
        client = db.get(Client, lead.client_id)
        if not client:
            continue
        if is_dnc(db, client.id, lead.phone_e164):
            continue
        if not lead.last_outbound_at:
            continue

        # If they replied after last outbound, do not auto-follow-up further.
        if lead.last_inbound_at and lead.last_outbound_at and lead.last_inbound_at > lead.last_outbound_at:
            continue

        age = now - lead.last_outbound_at

        if lead.followup_stage == 1 and age >= timedelta(hours=24):
            body = msg.build_message_2(client.booking_url)
            try:
                tw_sid = msg.twilio_send_sms(lead.phone_e164, body)
                msg.log_outbound(db, lead, body, tw_sid)
                lead.followup_stage = 2
                db.commit()
                sent += 1
            except Exception:
                continue

        elif lead.followup_stage == 2 and age >= timedelta(hours=72):
            body = msg.build_message_3(client.booking_url)
            try:
                tw_sid = msg.twilio_send_sms(lead.phone_e164, body)
                msg.log_outbound(db, lead, body, tw_sid)
                lead.followup_stage = 3
                db.commit()
                sent += 1
            except Exception:
                continue

    return {"ok": True, "followups_sent": sent}
