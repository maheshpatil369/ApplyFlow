"""Conservative classification of inbound messages: reply, auto-reply, bounce, opt-out."""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from email.utils import parseaddr
from typing import Any

BOUNCE_SENDERS = re.compile(r"^(?:mailer-daemon|postmaster|mail-daemon|mailerdaemon)@", re.I)
BOUNCE_SUBJECT = re.compile(
    r"delivery status notification|undeliver(?:able|ed)|delivery (?:has )?failed|returned mail|"
    r"mail delivery (?:failed|subsystem)|failure notice|address not found|message not delivered",
    re.I,
)
HARD_BOUNCE_TEXT = re.compile(
    r"\b5\.\d\.\d+\b|address not found|user unknown|no such user|mailbox (?:unavailable|not found|does not exist)|"
    r"does not exist|recipient (?:address )?rejected|invalid recipient|account (?:has been )?disabled|"
    r"unrouteable|domain not found|couldn't be found|wasn't delivered.*(?:not found|doesn't exist)",
    re.I,
)
SOFT_BOUNCE_TEXT = re.compile(r"\b4\.\d\.\d+\b|mailbox (?:is )?full|over quota|temporar(?:y|ily)|try again later|delayed|will retry", re.I)
AUTO_REPLY_SUBJECT = re.compile(r"^(?:auto(?:matic)?[\s-]?reply|out of (?:the )?office|ooo\b|away from|on leave|vacation)", re.I)
AUTO_ACK = re.compile(r"\b(?:this is an automated|do not reply to this|we have received your (?:application|email|resume))\b", re.I)
OPT_OUT = re.compile(
    r"\b(?:unsubscribe|remove me|do not (?:contact|email) me|don'?t (?:contact|email) me|stop (?:emailing|contacting|sending)|"
    r"take me off|no further (?:emails|contact))\b",
    re.I,
)


@dataclass
class Classification:
    label: str  # reply|auto_reply|hard_bounce|soft_bounce|opt_out|unrelated
    reason: str
    failed_recipient: str = ""


def headers_of(message: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in (message.get("payload") or {}).get("headers", []):
        out.setdefault(h.get("name", "").lower(), h.get("value", ""))
    return out


def body_text_of(message: dict[str, Any], limit: int = 20000) -> str:
    """Concatenate decoded text/* and message/delivery-status parts of a Gmail 'full' message."""
    chunks: list[str] = []

    def walk(part: dict[str, Any]) -> None:
        mime = part.get("mimeType", "")
        data = (part.get("body") or {}).get("data")
        if data and (mime.startswith("text/") or mime in ("message/delivery-status", "message/rfc822-headers", "text/rfc822-headers")):
            try:
                chunks.append(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace"))
            except (ValueError, TypeError):
                pass
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(message.get("payload") or {})
    text = "\n".join(chunks) or str(message.get("snippet", ""))
    return text[:limit]


def classify(headers: dict[str, str], body: str, own_address: str) -> Classification:
    sender = parseaddr(headers.get("from", ""))[1].lower()
    subject = headers.get("subject", "")
    if own_address and sender == own_address.lower():
        return Classification("unrelated", "Sent by you")
    is_bounce_sender = bool(BOUNCE_SENDERS.match(sender))
    if is_bounce_sender or (BOUNCE_SUBJECT.search(subject) and ("x-failed-recipients" in headers or "delivery-status" in body.lower())):
        failed = headers.get("x-failed-recipients", "").split(",")[0].strip().lower()
        if not failed:
            m = re.search(r"(?:final-recipient|original-recipient):\s*rfc822;\s*([^\s;]+)", body, re.I)
            failed = m.group(1).lower() if m else ""
        if HARD_BOUNCE_TEXT.search(body) or HARD_BOUNCE_TEXT.search(subject):
            return Classification("hard_bounce", "Permanent delivery failure reported by mail server", failed)
        if SOFT_BOUNCE_TEXT.search(body):
            return Classification("soft_bounce", "Temporary delivery problem reported (not a permanent bounce)", failed)
        if is_bounce_sender:
            return Classification("soft_bounce", "Delivery notification without a clear permanent failure; review manually", failed)
    auto_hdr = headers.get("auto-submitted", "").lower()
    if (
        (auto_hdr and auto_hdr != "no")
        or headers.get("x-autoreply")
        or headers.get("precedence", "").lower() in ("auto_reply", "bulk", "junk")
    ):
        return Classification("auto_reply", "Automatic reply header present")
    if AUTO_REPLY_SUBJECT.search(subject) or AUTO_ACK.search(body[:1500]):
        return Classification("auto_reply", "Looks like an automatic reply or acknowledgement")
    if OPT_OUT.search(body[:3000]) or OPT_OUT.search(subject):
        return Classification("opt_out", "Recipient asked not to be contacted")
    return Classification("reply", "Message from another person in the application thread")


def referenced_message_ids(body: str) -> list[str]:
    return re.findall(r"^message-id:\s*(<[^>]+>)", body, re.I | re.M)
