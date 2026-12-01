"""Ticket pages.

Employee side (Milestone 4): my tickets, log a ticket, ticket detail.
IT side (Milestone 5): the IT queue, and the buttons on the ticket page.

Every ticket and comment lookup goes through Dan's visible_to() helpers, so a
person can never reach someone else's data by changing the URL. Every change to
a ticket goes through tickets/services.py, which enforces who may do what.
"""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .emailing import notify_new_ticket
from .forms import AssignForm, CategoryForm, CommentForm, PriorityForm, StatusForm, TicketForm, it_staff_users
from .models import Category, Ticket, TicketComment
from .permissions import it_staff_required
from .services import (
    WorkflowError,
    add_comment,
    assign_ticket,
    change_category,
    change_priority,
    change_status,
    next_statuses,
    reopen_ticket,
)


def my_tickets(request):
    """The tickets this person logged, newest first."""
    tickets = Ticket.objects.visible_to(request.user).filter(requester=request.user).with_people()
    return render(request, "tickets/my_tickets.html", {"tickets": tickets})


@require_http_methods(["GET", "POST"])
def ticket_create(request):
    if request.method == "POST":
        form = TicketForm(request.POST)
        if form.is_valid():
            ticket = form.save(commit=False)
            ticket.requester = request.user  # never taken from the form
            ticket.save()
            notify_new_ticket(ticket)  # emails IT staff; a failure here never stops the ticket being logged
            messages.success(request, f"Ticket {ticket.reference} logged.")
            return redirect("tickets:ticket_detail", pk=ticket.pk)
    else:
        form = TicketForm()
    return render(request, "tickets/ticket_form.html", {"form": form})


def ticket_detail(request, pk):
    """One ticket with its comments and history.

    Someone else's ticket gives the same 404 as a ticket that doesn't exist.
    """
    ticket = get_object_or_404(Ticket.objects.visible_to(request.user).with_people(), pk=pk)
    comments = TicketComment.objects.visible_to(request.user).filter(ticket=ticket).select_related("author")
    history = ticket.history.select_related("changed_by")
    context = {
        "ticket": ticket,
        "comments": comments,
        "history": history,
        "can_comment": ticket.status != Ticket.Status.CLOSED,
        "can_reopen": ticket.requester_id == request.user.pk and ticket.status == Ticket.Status.RESOLVED,
    }
    if request.user.is_it_staff and ticket.status != Ticket.Status.CLOSED:
        context["agents"] = it_staff_users()
        context["next_statuses"] = next_statuses(ticket)
        context["priority_choices"] = Ticket.Priority.choices
        context["categories"] = Category.objects.filter(is_active=True)
    return render(request, "tickets/ticket_detail.html", context)


@it_staff_required
@require_GET
def queue(request):
    """The IT queue: active tickets, most urgent first, with simple filters. IT staff only.

    Filters come from the address (?status=OPEN&priority=HIGH&show=mine&q=printer). Anything that
    isn't a real value is ignored, so a tampered address can't break the page.
    """
    status = request.GET.get("status", "")
    priority = request.GET.get("priority", "")
    show = request.GET.get("show", "")
    query = request.GET.get("q", "").strip()[:100]
    if status not in Ticket.Status.values:
        status = ""
    if priority not in Ticket.Priority.values:
        priority = ""
    if show not in ("mine", "unassigned"):
        show = ""

    visible = Ticket.objects.visible_to(request.user)
    tickets = (
        visible.queue(
            status=status,
            priority=priority,
            agent=request.user if show == "mine" else None,
            unassigned_only=show == "unassigned",
        )
        .search(query)
        .with_people()
    )

    counts = visible.status_counts()
    status_tabs = [{"value": value, "label": label, "count": counts[value]} for value, label in Ticket.Status.choices]
    # Summary cards: still-to-do work (not resolved or closed), whatever filters are applied.
    to_do = visible.exclude(status__in=[Ticket.Status.RESOLVED, Ticket.Status.CLOSED])
    summary = {
        "active": to_do.count(),
        "unassigned": to_do.filter(assigned_to__isnull=True).count(),
        "mine": to_do.filter(assigned_to=request.user).count(),
        "urgent": to_do.filter(priority__in=[Ticket.Priority.HIGH, Ticket.Priority.CRITICAL]).count(),
    }
    context = {
        "summary": summary,
        "tickets": tickets,
        "status_tabs": status_tabs,
        "status": status,
        "priority": priority,
        "show": show,
        "query": query,
        "priority_choices": Ticket.Priority.choices,
    }
    return render(request, "tickets/queue.html", context)


# ---------------------------------------------------------------------------
# The buttons on the ticket page. Each one only accepts POST, finds the ticket
# through visible_to(), then hands the change to tickets/services.py, which
# decides who may do it (PermissionDenied gives a 403) and whether the workflow
# allows it (WorkflowError becomes a message on the page).
# ---------------------------------------------------------------------------


def _get_ticket(request, pk):
    """A ticket this person may see; anything else is the same 404 as a missing ticket."""
    return get_object_or_404(Ticket.objects.visible_to(request.user), pk=pk)


def _back_to(ticket):
    return redirect("tickets:ticket_detail", pk=ticket.pk)


def _run(request, ticket, action, *args, done):
    try:
        action(ticket, request.user, *args)
    except WorkflowError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, done)
    return _back_to(ticket)


@it_staff_required
@require_POST
def ticket_assign(request, pk):
    ticket = _get_ticket(request, pk)
    form = AssignForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose an agent to assign the ticket to.")
        return _back_to(ticket)
    agent = form.cleaned_data["agent"]
    return _run(request, ticket, assign_ticket, agent, done=f"Assigned to {agent.get_full_name() or agent.email}.")


@it_staff_required
@require_POST
def ticket_status(request, pk):
    ticket = _get_ticket(request, pk)
    form = StatusForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a status.")
        return _back_to(ticket)
    new_status = form.cleaned_data["status"]
    note = form.cleaned_data["resolution_note"]
    done = f"Status changed to {Ticket.Status(new_status).label.lower()}."
    return _run(request, ticket, change_status, new_status, note, done=done)


@it_staff_required
@require_POST
def ticket_priority(request, pk):
    ticket = _get_ticket(request, pk)
    form = PriorityForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a priority.")
        return _back_to(ticket)
    priority = form.cleaned_data["priority"]
    done = f"Priority changed to {Ticket.Priority(priority).label.lower()}."
    return _run(request, ticket, change_priority, priority, done=done)


@it_staff_required
@require_POST
def ticket_category(request, pk):
    ticket = _get_ticket(request, pk)
    form = CategoryForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a category.")
        return _back_to(ticket)
    category = form.cleaned_data["category"]
    return _run(request, ticket, change_category, category, done=f"Category changed to {category.name}.")


@require_POST
def ticket_comment(request, pk):
    """Anyone who can see the ticket can comment; only IT staff can mark a note internal."""
    ticket = _get_ticket(request, pk)
    form = CommentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Write a comment first.")
        return _back_to(ticket)
    data = form.cleaned_data
    done = "Internal note added." if data["is_internal"] else "Comment added."
    return _run(request, ticket, add_comment, data["body"], data["is_internal"], done=done)


@require_POST
def ticket_reopen(request, pk):
    """Only the person who logged the ticket can reopen it (services.py checks)."""
    ticket = _get_ticket(request, pk)
    return _run(request, ticket, reopen_ticket, done="Ticket reopened.")
