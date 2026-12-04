"""
Query helpers (owner: Dan).

Every "who can see what" rule lives here, in one place. Views must get their
tickets and comments through these helpers, never with a plain
Ticket.objects.all() or a raw query, so a page can't leak someone else's data.

Examples:
    Ticket.objects.visible_to(request.user)
    Ticket.objects.queue(status="OPEN", priority="HIGH")
    TicketComment.objects.visible_to(request.user).filter(ticket=ticket)
"""

import re
from datetime import timedelta

from django.db import models
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.utils import timezone


class TicketQuerySet(models.QuerySet):
    def with_people(self):
        """Fetch category, requester and agent in the same query (avoids one query per row)."""
        return self.select_related("category", "requester", "assigned_to")

    def visible_to(self, user):
        """Tickets this user may see: agents and admins see all, employees only their own."""
        if user is None or not user.is_authenticated or not user.is_active:
            return self.none()
        if user.is_it_staff:
            return self.all()
        return self.filter(requester=user)

    def not_closed(self):
        return self.exclude(status=self.model.Status.CLOSED)

    def queue(self, status=None, priority=None, agent=None, unassigned_only=False):
        """
        The IT queue. Every filter is optional.
          status          one status; leave out to see everything except CLOSED
          priority        one priority
          agent           a User; tickets assigned to them
          unassigned_only only tickets nobody has picked up
        Sorted most urgent first (CRITICAL to LOW), then oldest first.
        Values that aren't real statuses or priorities are ignored, so a
        tampered filter in the URL can't break the page.
        """
        Status, Priority = self.model.Status, self.model.Priority
        qs = self
        if status in Status.values:
            qs = qs.filter(status=status)
        else:
            qs = qs.not_closed()
        if priority in Priority.values:
            qs = qs.filter(priority=priority)
        if unassigned_only:
            qs = qs.filter(assigned_to__isnull=True)
        elif agent is not None:
            qs = qs.filter(assigned_to=agent)
        rank = Case(
            When(priority=Priority.CRITICAL, then=Value(0)),
            When(priority=Priority.HIGH, then=Value(1)),
            When(priority=Priority.MEDIUM, then=Value(2)),
            default=Value(3),
            output_field=IntegerField(),
        )
        return qs.annotate(priority_rank=rank).order_by("priority_rank", "created_at", "id")

    def search(self, text):
        """
        Free-text search for the IT queue. Matches the ticket reference (MAF-000042,
        000042 or 42), subject, category, or the requester's name or email.
        Blank text returns everything.
        """
        text = (text or "").strip()
        if not text:
            return self
        match = Q(subject__icontains=text) | Q(category__name__icontains=text)
        match |= Q(requester__first_name__icontains=text) | Q(requester__last_name__icontains=text)
        match |= Q(requester__email__icontains=text)
        number = re.fullmatch(r"(?:MAF-?)?0*(\d{1,9})", text, flags=re.IGNORECASE)
        if number:
            match |= Q(pk=int(number.group(1)))
        return self.filter(match)

    # Statuses where the ball is in IT's court. ON_HOLD (waiting on the user or a part) doesn't count.
    WAITING_ON_IT = ("OPEN", "ASSIGNED", "IN_PROGRESS")

    def overdue(self, now=None):
        """Tickets past their due time that IT still has to act on. Oldest due first."""
        now = now or timezone.now()
        return self.filter(status__in=self.WAITING_ON_IT, due_at__lt=now).order_by("due_at")

    def due_soon(self, hours=2, now=None):
        """Not overdue yet, but due within the next `hours`. Soonest first."""
        now = now or timezone.now()
        return self.filter(
            status__in=self.WAITING_ON_IT, due_at__gte=now, due_at__lt=now + timedelta(hours=hours)
        ).order_by("due_at")

    def stale_resolved(self, days, now=None):
        """Resolved tickets nobody reopened within `days` days: ready to close automatically."""
        now = now or timezone.now()
        return self.filter(status="RESOLVED", resolved_at__lt=now - timedelta(days=days))

    def status_counts(self):
        """Every status with its count, zeros included, in workflow order: {"OPEN": 3, ...}."""
        found = dict(self.order_by().values_list("status").annotate(n=Count("id")))
        return {status: found.get(status, 0) for status in self.model.Status.values}

    def active_count_per_agent(self):
        """{agent_id: number of tickets they still have to finish} (not RESOLVED or CLOSED)."""
        Status = self.model.Status
        rows = (
            self.filter(assigned_to__isnull=False)
            .exclude(status__in=[Status.RESOLVED, Status.CLOSED])
            .order_by()
            .values_list("assigned_to")
            .annotate(n=Count("id"))
        )
        return dict(rows)


class TicketCommentQuerySet(models.QuerySet):
    def visible_to(self, user):
        """Comments this user may see: employees never see internal IT notes, or other people's tickets."""
        if user is None or not user.is_authenticated or not user.is_active:
            return self.none()
        if user.is_it_staff:
            return self.all()
        return self.filter(is_internal=False, ticket__requester=user)


class TicketAttachmentQuerySet(models.QuerySet):
    def visible_to(self, user):
        """
        Files this user may open (owner: Dan). IT staff: all. Employees: files on their own
        tickets, except files on internal notes. Use this in the download view, always.
        """
        if user is None or not user.is_authenticated or not user.is_active:
            return self.none()
        if user.is_it_staff:
            return self
        return self.filter(ticket__requester=user).filter(Q(comment__isnull=True) | Q(comment__is_internal=False))


class EmailNotificationQuerySet(models.QuerySet):
    """
    The email outbox (owner: Dan). Jack's code queues emails with the two queue_*
    helpers and sends whatever to_send() returns; nothing here talks to an email service.

    Examples:
        EmailNotification.objects.queue_new_ticket(ticket)
        EmailNotification.objects.queue_assigned(ticket, agent=new_agent, by=request.user)
        for note in EmailNotification.objects.to_send(): ...
    """

    def to_send(self, max_attempts=5):
        """Emails still to go: new ones, plus failed ones that haven't hit the retry limit. Oldest first."""
        status = self.model.Status
        return (
            self.filter(
                models.Q(status=status.PENDING) | models.Q(status=status.FAILED, attempts__lt=max_attempts),
            )
            .select_related("ticket", "recipient", "comment", "comment__author")
            .order_by("created_at", "id")
        )

    def queue_new_ticket(self, ticket):
        """
        One email per IT person who wants new-ticket emails, except whoever logged it.
        Safe to call twice for the same ticket: nobody gets a second copy.
        """
        from accounts.models import User

        recipients = User.objects.new_ticket_recipients().exclude(pk=ticket.requester_id)
        notes = [
            self.model(
                kind=self.model.Kind.NEW_TICKET,
                ticket=ticket,
                recipient=person,
                to_email=person.email,
                subject=f"New ticket {ticket.reference}: {ticket.subject}"[:200],
            )
            for person in recipients
        ]
        return self.bulk_create(notes, ignore_conflicts=True)

    def queue_assigned(self, ticket, agent, by=None):
        """One email to the agent a ticket was just assigned to, unless they assigned it themselves."""
        if agent is None or not agent.wants_assigned_email() or (by is not None and by.pk == agent.pk):
            return None
        return self.create(
            kind=self.model.Kind.ASSIGNED,
            ticket=ticket,
            recipient=agent,
            to_email=agent.email,
            subject=f"Assigned to you: {ticket.reference} {ticket.subject}"[:200],
        )

    def queue_resolved(self, ticket, by=None):
        """One email to whoever logged the ticket, unless they resolved it themselves or opted out."""
        requester = ticket.requester
        if not requester.wants_own_ticket_emails() or (by is not None and by.pk == requester.pk):
            return None
        return self.create(
            kind=self.model.Kind.RESOLVED,
            ticket=ticket,
            recipient=requester,
            to_email=requester.email,
            subject=f"Resolved: {ticket.reference} {ticket.subject}"[:200],
        )

    def queue_comment(self, comment):
        """
        Email the other side about a new public comment:
            - the person who logged the ticket, if someone else wrote it
            - the assigned agent, if someone else wrote it
        Internal notes never send anything, and nobody is emailed about their own comment.
        Returns the list of rows queued (may be empty).
        """
        if comment.is_internal:
            return []
        ticket = comment.ticket
        recipients = []
        requester = ticket.requester
        if requester.pk != comment.author_id and requester.wants_own_ticket_emails():
            recipients.append(requester)
        agent = ticket.assigned_to
        if (
            agent is not None
            and agent.pk != comment.author_id
            and agent.pk != requester.pk
            and agent.wants_assigned_email()
        ):
            recipients.append(agent)
        return self.bulk_create(
            [
                self.model(
                    kind=self.model.Kind.COMMENT,
                    ticket=ticket,
                    comment=comment,
                    recipient=person,
                    to_email=person.email,
                    subject=f"New reply on {ticket.reference}: {ticket.subject}"[:200],
                )
                for person in recipients
            ]
        )

    def queue_taken(self, ticket, agent, by=None):
        """
        "<agent> is on it" emails, sent when a ticket is assigned (or an agent takes it):
        - the person who logged it, if they want own-ticket emails and aren't the agent
        - every other active IT person with "new tickets" emails on, except the agent
            (they get the "assigned to you" email instead) and whoever did the assigning
        Returns the list of rows queued (may be empty). One email per person.
        """
        from accounts.models import User

        if agent is None:
            return []
        recipients = []
        requester = ticket.requester
        if requester.pk != agent.pk and requester.wants_own_ticket_emails():
            recipients.append(requester)
        left_out = {agent.pk, requester.pk}
        if by is not None:
            left_out.add(by.pk)
        recipients.extend(User.objects.new_ticket_recipients().exclude(pk__in=left_out))
        name = agent.get_full_name() or agent.email
        return self.bulk_create(
            [
                self.model(
                    kind=self.model.Kind.TAKEN,
                    ticket=ticket,
                    recipient=person,
                    to_email=person.email,
                    subject=f"{name} is handling {ticket.reference}: {ticket.subject}"[:200],
                )
                for person in recipients
            ]
        )
