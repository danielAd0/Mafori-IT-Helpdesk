"""
Sending the helpdesk emails (owner: Jack).

Dan's outbox (EmailNotification) records every email. This module sends them
through Resend's HTTPS API, because Render's free plan blocks SMTP.

How it works:
  1. Something happens to a ticket (logged, assigned, taken, resolved, a new public reply).
     The notify_*() functions add outbox rows. If that fails, the error is logged and the
     page carries on: an email problem must never stop someone logging a ticket or
     changing one.
  2. After the database transaction commits, a background thread sends whatever is
     waiting, so a slow email service never slows the page down.
  3. Failed emails stay in the outbox and are retried the next time anything is sent,
     or with:  python manage.py send_emails

Settings come from environment variables (never from the code):
  RESEND_API_KEY       the API key from Resend
  EMAIL_FROM_ADDRESS   the sender address, on a domain verified in Resend
  EMAIL_FROM_NAME      shown as the sender name (default: Mafori IT Helpdesk)
  SITE_URL             e.g. https://mafori-helpdesk.onrender.com, used for the link in emails

With no key set (your laptop, the tests) nothing is sent and the emails stay waiting.

Only send_email() knows which email service is used, so changing service later means
changing that one function and the setting names above.
"""

import json
import logging
import os
import threading
import urllib.error
import urllib.request
from email.utils import formataddr

from django.db import connection, transaction
from django.template.loader import render_to_string
from django.urls import reverse

from .models import EmailNotification

logger = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"
USER_AGENT = "mafori-it-helpdesk/1.0"  # Resend refuses requests that don't say who is calling
TIMEOUT_SECONDS = 10

TEMPLATES = {
    EmailNotification.Kind.NEW_TICKET: "emails/new_ticket.txt",
    EmailNotification.Kind.ASSIGNED: "emails/assigned.txt",
    EmailNotification.Kind.RESOLVED: "emails/resolved.txt",
    EmailNotification.Kind.COMMENT: "emails/comment.txt",
    EmailNotification.Kind.TAKEN: "emails/taken.txt",
}


class EmailError(Exception):
    """The email service didn't accept the email. The message is stored on the outbox row."""


def is_configured():
    return bool(os.environ.get("RESEND_API_KEY") and os.environ.get("EMAIL_FROM_ADDRESS"))


def build_body(note):
    """The plain-text email for one outbox row (the wording lives in templates/emails/).

    Template variables: ticket, recipient, link, agent (who the ticket is assigned to), and
    comment (only for "new reply" emails). An internal note is never put in an email,
    whatever the outbox row says.
    """
    ticket = note.ticket
    comment = None
    if note.kind == EmailNotification.Kind.COMMENT:
        comment = note.comment
        if comment is None or comment.is_internal:
            raise EmailError("A reply email needs a public comment; internal notes are never emailed.")
    site = os.environ.get("SITE_URL", "").rstrip("/")
    link = f"{site}{reverse('tickets:ticket_detail', args=[ticket.pk])}" if site else ""
    agent = ticket.assigned_to
    context = {"ticket": ticket, "recipient": note.recipient, "link": link, "comment": comment, "agent": agent}
    return render_to_string(TEMPLATES[note.kind], context)


def send_email(to_email, subject, text):
    """Send one email through Resend. Raises EmailError if it can't."""
    sender = formataddr((os.environ.get("EMAIL_FROM_NAME", "Mafori IT Helpdesk"), os.environ["EMAIL_FROM_ADDRESS"]))
    payload = {
        "from": sender,
        "to": [to_email],
        "subject": subject,
        "text": text,
    }
    request = urllib.request.Request(
        RESEND_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {os.environ['RESEND_API_KEY']}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:300]
        raise EmailError(f"Resend refused the email (HTTP {error.code}): {detail}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise EmailError(f"Couldn't reach Resend: {error}") from error


def send_waiting():
    """Send everything in the outbox that is waiting or due a retry. Returns how many were sent."""
    waiting = EmailNotification.objects.to_send()
    if not is_configured():
        logger.warning(
            "The email service isn't set up (RESEND_API_KEY and EMAIL_FROM_ADDRESS), so %s email(s) are waiting.",
            waiting.count(),
        )
        return 0

    sent = 0
    for pk in list(waiting.values_list("pk", flat=True)):
        with transaction.atomic():
            # Lock the row so two senders running at once can't send the same email twice
            note = (
                EmailNotification.objects.to_send()
                .select_for_update(skip_locked=True, of=("self",))
                .filter(pk=pk)
                .first()
            )
            if note is None:
                continue  # someone else has it, or it was sent in the meantime
            try:
                send_email(note.to_email, note.subject, build_body(note))
            except Exception as error:
                note.mark_failed(error)
                logger.warning("Email %s to %s failed: %s", note.pk, note.to_email, error)
            else:
                note.mark_sent()
                sent += 1
    return sent


def _send_in_background():
    try:
        send_waiting()
    except Exception:
        logger.exception("Sending the waiting emails failed.")
    finally:
        connection.close()  # this thread has its own database connection


def _start_background_send():
    threading.Thread(target=_send_in_background, daemon=True).start()


def send_after_commit():
    """Send the waiting emails once the current transaction has committed (straight away if there isn't one)."""
    transaction.on_commit(_start_background_send)


def notify_new_ticket(ticket):
    try:
        with transaction.atomic():
            EmailNotification.objects.queue_new_ticket(ticket)
    except Exception:
        logger.exception("Couldn't queue the new-ticket emails for %s.", ticket.reference)
        return
    send_after_commit()


def notify_assigned(ticket, agent, actor):
    try:
        with transaction.atomic():
            EmailNotification.objects.queue_assigned(ticket, agent=agent, by=actor)
    except Exception:
        logger.exception("Couldn't queue the assigned email for %s.", ticket.reference)
        return
    send_after_commit()


def notify_taken(ticket, agent, actor):
    """Tell the requester and the rest of IT who will attend to the ticket (Dan's helper decides who)."""
    try:
        with transaction.atomic():
            EmailNotification.objects.queue_taken(ticket, agent=agent, by=actor)
    except Exception:
        logger.exception("Couldn't queue the 'taken' emails for %s.", ticket.reference)
        return
    send_after_commit()


def notify_resolved(ticket, actor):
    """Tell whoever logged the ticket that it was resolved (Dan's helper skips them if they did it or opted out)."""
    try:
        with transaction.atomic():
            EmailNotification.objects.queue_resolved(ticket, by=actor)
    except Exception:
        logger.exception("Couldn't queue the resolved email for %s.", ticket.reference)
        return
    send_after_commit()


def notify_comment(comment):
    """Tell the other side about a new public comment (Dan's helper ignores internal notes and the writer)."""
    try:
        with transaction.atomic():
            EmailNotification.objects.queue_comment(comment)
    except Exception:
        logger.exception("Couldn't queue the reply emails for comment %s.", comment.pk)
        return
    send_after_commit()
