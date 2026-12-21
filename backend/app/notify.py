"""Tells people it's their turn. The "Waiting on you" list in the app is the
source of truth; this is a nudge, so a failure is logged and never blocks work."""
import logging
import time

import httpx

from .config import settings
from .models import ROLE_NAMES, STEPS, Version

log = logging.getLogger("notify")


def message(v: Version, comment: str = "") -> str | None:
    name = f"{v.artwork.code} v{v.number} ({v.artwork.product.name})"
    link = f"{settings.app_url}/artworks/{v.artwork_id}"
    if v.status == "in_review":
        return f"{name} is waiting for {ROLE_NAMES[STEPS[v.step]]}. {link}"
    if v.status == "rejected":
        return f"{name} was rejected at the {ROLE_NAMES[STEPS[v.step]]} step: {comment} {link}"
    if v.status == "ready_to_print":
        return f"{name} has every approval and is ready to print. {link}"
    if v.status == "check_failed":
        return f"The automated check failed for {name}. Open it to retry. {link}"
    return None


def send(text: str | None) -> None:
    url = settings.notify_webhook_url
    if not url or not text:
        return
    # allowed_mentions stops a comment like "@everyone" from pinging a whole server
    body = {"content": text[:1900], "allowed_mentions": {"parse": []}} if "discord" in url else {"text": text}
    for attempt in range(3):
        try:
            if httpx.post(url, json=body, timeout=10).is_success:
                return
        except httpx.HTTPError:
            pass
        time.sleep(2 ** attempt)
    log.warning("Notification could not be delivered")
