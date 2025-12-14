import re

def normalize_phone(phone: str) -> str:
    p = (phone or "").strip()
    p = re.sub(r"[\s\(\)\-\.]", "", p)
    if not p:
        return p
    if not p.startswith("+") and p.isdigit() and len(p) == 10:
        p = "+1" + p
    return p
