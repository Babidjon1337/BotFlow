"""The primary method stays in the legacy encrypted column."""
import hashlib
import re
from services.security import crypto


def valid_email(value):
    return bool(value and len(value) <= 254 and re.fullmatch(
        r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+", value
    ))


def cards(user):
    primary = user.subscription_payment_method_enc
    if not primary:
        return []
    return [{"token": primary.hex(), "title": user.subscription_payment_method_title or "Карта ЮKassa"},
            *(user.billing_cards or [])]


def card_id(card):
    return hashlib.sha256(bytes.fromhex(card["token"])).hexdigest()[:32]


def card_list(user):
    return [{"id": card_id(c), "title": c["title"], "primary": i == 0}
            for i, c in enumerate(cards(user))]


def save_cards(user, items):
    user.subscription_payment_method_enc = bytes.fromhex(items[0]["token"]) if items else None
    user.subscription_payment_method_title = items[0]["title"] if items else None
    user.billing_cards = items[1:]


def add_primary(user, token, title):
    previous = [c for c in cards(user)
                if crypto.decrypt(bytes.fromhex(c["token"])) != crypto.decrypt(token)]
    save_cards(user, [{"token": token.hex(), "title": title or "Карта ЮKassa"}, *previous])
