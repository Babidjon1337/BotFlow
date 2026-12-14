"""Public addresses used by the buyer and the payment provider."""


def bot_link(bot):
    name = (getattr(bot, "username", None) or "").lstrip("@")
    if not name:
        return None
    host = "max.ru" if getattr(bot, "platform", None) == "max" else "t.me"
    return f"https://{host}/{name}"


def payment_callback(base, provider, bot):
    base = base.rstrip("/")
    if getattr(bot, "platform", None) == "max":
        return f"{base}/webhook/max-payments/{provider}/{bot.id}"
    return f"{base}/webhook/payments/{provider}/{bot.tg_bot_id}"
