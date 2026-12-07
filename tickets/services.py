"""
Ticket workflow rules (owner: Jack).

Every change to a ticket goes through one of these functions, never straight
through ticket.save() in a view. Each function:
  - checks who is allowed to do it (PermissionDenied if not),
  - checks the workflow allows it (WorkflowError if not; the message is safe to show),
  - writes the change and its TicketHistory rows in one transaction, so a failed
    change leaves nothing behind.

Workflow:
    OPEN -> ASSIGNED -> IN_PROGRESS -> RESOLVED -> CLOSED
    IN_PROGRESS <-> ON_HOLD
    A RESOLVED ticket can be reopened (back to IN_PROGRESS) by its requester only.
    A CLOSED ticket never changes again.
    IT staff can assign a ticket to anyone in IT, themselves included ("take it").

Response times: the first time IT responds to a ticket (a public comment, or any change
made by IT) the ticket's first_response_at is stamped, through Ticket.record_first_response().
An internal note is not a response, because the person who logged the ticket never sees it.
"""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from .emailing import notify_assigned, notify_comment, notify_resolved, notify_taken
from .models import Ticket, TicketComment, TicketHistory

Status = Ticket.Status
Priority = Ticket.Priority
Field = TicketHistory.Field

# Status changes an agent can make with change_status().
# (OPEN -> ASSIGNED happens through assign_ticket(); RESOLVED -> IN_PROGRESS through reopen_ticket().)
NEXT_STATUS = {
    Status.ASSIGNED: {Status.IN_PROGRESS},
    Status.IN_PROGRESS: {Status.ON_HOLD, Status.RESOLVED},
    Status.ON_HOLD: {Status.IN_PROGRESS},
    Status.RESOLVED: {Status.CLOSED},
}


class WorkflowError(Exception):
    """The workflow doesn't allow this change. The message can be shown to the user."""


def next_statuses(ticket):
    """The (value, label) pairs the status menu can offer for this ticket right now."""
    allowed = NEXT_STATUS.get(ticket.status, set())
    return [(status.value, status.label) for status in Status if status in allowed]


def _require_it_staff(user):
    if user is None or not user.is_authenticated or not user.is_active or not user.is_it_staff:
        raise PermissionDenied


def _lock(ticket):
    """Reload the ticket and lock its row so two agents can't change it at the same moment."""
    return Ticket.objects.select_for_update().get(pk=ticket.pk)


def _require_not_closed(ticket):
    if ticket.status == Status.CLOSED:
        raise WorkflowError("This ticket is closed and can't be changed.")


def _record(ticket, actor, field, old, new):
    TicketHistory.objects.create(
        ticket=ticket,
        changed_by=actor,
        field=field,
        old_value=old or "",
        new_value=new or "",
    )


@transaction.atomic
def assign_ticket(ticket, actor, agent):
    """Give a ticket to an agent. An OPEN ticket becomes ASSIGNED; reassigning keeps the status.

    Any IT person can assign a ticket to any active IT person, themselves included.

    Once the change has been saved, the agent is emailed (if they want that), and the person
    who logged the ticket and the rest of IT are told who will attend to it.
    """
    _require_it_staff(actor)
    if agent is None or not agent.is_active or not agent.is_it_staff:
        raise WorkflowError("Tickets can only be assigned to active IT staff.")
    ticket = _lock(ticket)
    _require_not_closed(ticket)
    if ticket.assigned_to_id == agent.pk:
        return ticket

    old_agent = ticket.assigned_to.email if ticket.assigned_to_id else ""
    ticket.assigned_to = agent
    fields = ["assigned_to", "updated_at"]
    _record(ticket, actor, Field.ASSIGNED_TO, old_agent, agent.email)

    if ticket.status == Status.OPEN:
        ticket.status = Status.ASSIGNED
        fields.append("status")
        _record(ticket, actor, Field.STATUS, Status.OPEN, Status.ASSIGNED)

    ticket.save(update_fields=fields)
    ticket.record_first_response()
    notify_assigned(ticket, agent, actor)
    notify_taken(ticket, agent, actor)
    return ticket


@transaction.atomic
def take_ticket(ticket, actor):
    """An IT person takes a ticket for themselves ("Take it"). Only a ticket nobody has taken yet.

    Taking a ticket you already have changes nothing. A ticket someone else has is
    refused: it has to be reassigned on purpose with assign_ticket().
    """
    _require_it_staff(actor)
    ticket = _lock(ticket)
    if ticket.assigned_to_id and ticket.assigned_to_id != actor.pk:
        owner = ticket.assigned_to.get_full_name() or ticket.assigned_to.email
        raise WorkflowError(f"This ticket is already assigned to {owner}.")
    return assign_ticket(ticket, actor, actor)


@transaction.atomic
def change_status(ticket, actor, new_status, resolution_note=""):
    """Move a ticket one step along the workflow. Resolving needs a resolution note.

    When a ticket is resolved, the person who logged it is emailed (if they want that)
    once the change has been saved.
    """
    _require_it_staff(actor)
    if new_status not in Status.values:
        raise WorkflowError("Unknown status.")
    ticket = _lock(ticket)
    _require_not_closed(ticket)
    if new_status not in NEXT_STATUS.get(ticket.status, set()):
        current = Status(ticket.status).label.lower()
        wanted = Status(new_status).label.lower()
        raise WorkflowError(f"A ticket that is {current} can't move to {wanted}.")

    fields = ["status", "updated_at"]
    if new_status == Status.RESOLVED:
        note = (resolution_note or "").strip()
        if not note:
            raise WorkflowError("Add a resolution note before resolving a ticket.")
        ticket.resolution_note = note
        ticket.resolved_at = timezone.now()
        fields += ["resolution_note", "resolved_at"]
    elif new_status == Status.CLOSED:
        ticket.closed_at = timezone.now()
        fields.append("closed_at")

    old_status = ticket.status
    ticket.status = new_status
    ticket.save(update_fields=fields)
    _record(ticket, actor, Field.STATUS, old_status, new_status)
    ticket.record_first_response()
    if new_status == Status.RESOLVED:
        notify_resolved(ticket, actor)
    return ticket


@transaction.atomic
def reopen_ticket(ticket, actor):
    """The person who logged a RESOLVED ticket can send it back to IN_PROGRESS."""
    if actor is None or not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied
    ticket = _lock(ticket)
    if ticket.requester_id != actor.pk:
        raise PermissionDenied
    if ticket.status != Status.RESOLVED:
        raise WorkflowError("Only a resolved ticket can be reopened.")

    ticket.status = Status.IN_PROGRESS
    ticket.resolved_at = None
    ticket.save(update_fields=["status", "resolved_at", "updated_at"])
    _record(ticket, actor, Field.STATUS, Status.RESOLVED, Status.IN_PROGRESS)
    return ticket


@transaction.atomic
def change_priority(ticket, actor, priority):
    _require_it_staff(actor)
    if priority not in Priority.values:
        raise WorkflowError("Unknown priority.")
    ticket = _lock(ticket)
    _require_not_closed(ticket)
    if ticket.priority == priority:
        return ticket

    old_priority = ticket.priority
    ticket.priority = priority
    ticket.save(update_fields=["priority", "updated_at"])
    _record(ticket, actor, Field.PRIORITY, old_priority, priority)
    ticket.record_first_response()
    return ticket


@transaction.atomic
def change_category(ticket, actor, category):
    """Re-categorise a ticket. Only IT staff, only into an active category, never on a closed ticket."""
    _require_it_staff(actor)
    if category is None or not category.is_active:
        raise WorkflowError("Choose an active category.")
    ticket = _lock(ticket)
    _require_not_closed(ticket)
    if ticket.category_id == category.pk:
        return ticket

    old_name = ticket.category.name
    ticket.category = category
    ticket.save(update_fields=["category", "updated_at"])
    _record(ticket, actor, Field.CATEGORY, old_name, category.name)
    ticket.record_first_response()
    return ticket


@transaction.atomic
def add_comment(ticket, author, body, is_internal=False):
    """Add a comment. Only IT staff can write internal notes; you can only comment on tickets you can see.

    A public comment is emailed to the other side once it has been saved. Internal notes never are.
    A public comment from IT is IT's first response to the ticket (an internal note isn't, and neither
    is an IT person commenting on a ticket they logged themselves).
    """
    if not Ticket.objects.visible_to(author).filter(pk=ticket.pk).exists():
        raise PermissionDenied
    if is_internal and not author.is_it_staff:
        raise PermissionDenied
    body = (body or "").strip()
    if not body:
        raise WorkflowError("Write a comment first.")
    ticket = _lock(ticket)
    _require_not_closed(ticket)
    comment = TicketComment.objects.create(ticket=ticket, author=author, body=body, is_internal=is_internal)
    if author.is_it_staff and not is_internal and author.pk != ticket.requester_id:
        ticket.record_first_response()
    notify_comment(comment)
    return comment
