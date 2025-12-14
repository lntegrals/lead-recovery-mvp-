# Lead Recovery MVP (FastAPI + Twilio)

This is a credibility MVP that:
- accepts a missed-call or web-lead event
- sends an immediate SMS to the lead
- handles inbound SMS replies (STOP / wrong number / scheduling intent)
- runs follow-ups (24h and 72h) for leads who didn't respond
- provides a tiny admin API to create clients & mark leads handled/booked

## Quick start (local)

1) Create a virtualenv and install deps:
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
```

2) Copy env template and fill it:
```bash
cp .env.example .env
```

3) Init DB + run:
```bash
python -m app.init_db
uvicorn app.main:app --reload --port 8000
```

## Twilio webhooks

### Inbound SMS
Set your Twilio phone number "Messaging" webhook to:
`POST https://YOUR_PUBLIC_URL/twilio/inbound-sms`

### Missed calls
Recommended for MVP demos: call `/event/missed-call` (simulated trigger).

## Running follow-ups
Call:
`POST https://YOUR_PUBLIC_URL/jobs/run-followups`
with header `X-Admin-Key`.

Run every 15 minutes via cron in production.

## Minimal compliance
- Honors STOP/UNSUBSCRIBE/CANCEL/QUIT immediately (adds to DNC).
- Stops if "wrong number" is detected.
- Keep messaging non-medical.
