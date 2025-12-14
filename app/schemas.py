from pydantic import BaseModel, Field
from typing import Optional

class ClientCreate(BaseModel):
    name: str
    timezone: str = "America/Chicago"
    twilio_number: Optional[str] = None
    booking_url: str
    client_key: str = Field(min_length=6, max_length=128)

class LeadEvent(BaseModel):
    from_phone: str
    first_name: Optional[str] = None
    source: str = "missed_call"
