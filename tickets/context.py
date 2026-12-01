"""
Numbers every page needs (owner: Jack)

it_queue_badge() gives the sidebar the count for the "new tickets" badge on the IT queue link.
Only IT staff get it; everyone else gets nothing, so employees can never learn how busy the queue is.
"""

from .models import Ticket


def it_queue_badge(request):
    """unassigned_count: tickets nobody has picked up yet (the same number as the queue's "Unassigned" card)."""
    user = getattr(request, "user", None)
    # pk is None for a user that isn't saved, which only happens in template tests that render without a database
    if user is None or user.pk is None or not user.is_authenticated or not user.is_active or not user.is_it_staff:
        return {}
    unassigned = (
        Ticket.objects.visible_to(user)
        .filter(assigned_to__isnull=True)
        .exclude(status__in=[Ticket.Status.RESOLVED, Ticket.Status.CLOSED])
    )
    return {"unassigned_count": unassigned.count()}
