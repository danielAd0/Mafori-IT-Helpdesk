"""Ticket pages.

Employee side (Milestone 4): my tickets, log a ticket, ticket detail.
IT side (Milestone 5): the IT queue, and the buttons on the ticket page.
Dashboard (Milestone 6): the home page, different for employees and IT staff.
Attachments: files are uploaded with a ticket or a comment, and downloaded through
attachment_download, which only sends a file to someone who may see it.

Every ticket and comment lookup goes through Dan's visible_to() helpers, so a
person can never reach someone else's data by changing the URL. Every change to
a ticket goes through tickets/services.py, which enforces who may do what.
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .emailing import notify_new_ticket
from .forms import AssignForm, CategoryForm, CommentForm, PriorityForm, StatusForm, TicketForm, it_staff_users
from .models import Category, Ticket, TicketAttachment, TicketComment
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
    take_ticket,
)

DASHBOARD_MY_TICKETS = 10
DASHBOARD_UNASSIGNED_TICKETS = 5
DASHBOARD_RECENT_TICKETS = 5


@require_GET
def dashboard(request):
    """The home page, different for IT staff and employees.

    IT staff get counts and two short lists, with the names Sifiso's _dashboard_agent.html expects
    (counts cover work still to do: not resolved or closed). Employees get my_counts and
    recent_tickets, about their own tickets only (visible_to already limits them to those).
    """
    Status, Priority = Ticket.Status, Ticket.Priority
    visible = Ticket.objects.visible_to(request.user)
    finished = [Status.RESOLVED, Status.CLOSED]

    if request.user.is_it_staff:
        to_do = visible.exclude(status__in=finished)
        mine = to_do.filter(assigned_to=request.user)
        midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)

        context = {
            "unassigned_count": to_do.filter(assigned_to__isnull=True).count(),
            "my_open_count": mine.count(),
            "my_assigned_count": mine.filter(status=Status.ASSIGNED).count(),
            "my_in_progress_count": mine.filter(status=Status.IN_PROGRESS).count(),
            "urgent_count": to_do.filter(priority__in=[Priority.HIGH, Priority.CRITICAL]).count(),
            "resolved_today_count": visible.filter(resolved_at__gte=midnight).count(),
            "my_tickets": list(
                visible.queue(agent=request.user).exclude(status__in=finished).with_people()[:DASHBOARD_MY_TICKETS]
            ),
            "unassigned_tickets": list(
                visible.queue(unassigned_only=True)
                .exclude(status__in=finished)
                .with_people()[:DASHBOARD_UNASSIGNED_TICKETS]
            ),
        }
    else:
        context = {
            "my_counts": {
                "open": visible.exclude(status__in=finished).count(),
                "waiting": visible.filter(status=Status.OPEN).count(),
                "resolved": visible.filter(status=Status.RESOLVED).count(),
                "total": visible.count(),
            },
            "recent_tickets": list(visible.with_people().order_by("-updated_at", "-id")[:DASHBOARD_RECENT_TICKETS]),
        }
    return render(request, "tickets/dashboard.html", context)


def my_tickets(request):
    """The tickets this person logged, newest first."""
    tickets = Ticket.objects.visible_to(request.user).filter(requester=request.user).with_people()
    return render(request, "tickets/my_tickets.html", {"tickets": tickets})


def _files_text(count):
    return "1 file" if count == 1 else f"{count} files"


def _save_attachments(request, ticket, files, comment=None):
    """Save uploaded files on the ticket (or on a comment). Returns how many were saved.

    The form has already checked each file, so a refusal here is rare (for example the ticket
    reached its limit of files); it becomes an error message and the other files still go through.
    """
    saved = 0
    for uploaded in files:
        try:
            TicketAttachment.create_from_upload(uploaded, ticket, request.user, comment=comment)
        except ValidationError as error:
            messages.error(request, f"{uploaded.name}: {error.messages[0]}")
        else:
            saved += 1
    return saved


@require_http_methods(["GET", "POST"])
def ticket_create(request):
    if request.method == "POST":
        form = TicketForm(request.POST, request.FILES)
        if form.is_valid():
            ticket = form.save(commit=False)
            ticket.requester = request.user  # never taken from the form
            ticket.save()
            saved = _save_attachments(request, ticket, form.cleaned_data["attachments"])
            notify_new_ticket(ticket)  # emails IT staff; a failure here never stops the ticket being logged
            done = f"Ticket {ticket.reference} logged."
            if saved:
                done += f" {_files_text(saved)} attached."
            messages.success(request, done)
            return redirect("tickets:ticket_detail", pk=ticket.pk)
    else:
        form = TicketForm()
    return render(request, "tickets/ticket_form.html", {"form": form})


def ticket_detail(request, pk):
    """One ticket with its comments, files and history.

    Someone else's ticket gives the same 404 as a ticket that doesn't exist.
    """
    ticket = get_object_or_404(Ticket.objects.visible_to(request.user).with_people(), pk=pk)
    comments = TicketComment.objects.visible_to(request.user).filter(ticket=ticket).select_related("author")
    attachments = (
        TicketAttachment.objects.visible_to(request.user).filter(ticket=ticket).select_related("uploaded_by", "comment")
    )
    history = ticket.history.select_related("changed_by")
    context = {
        "ticket": ticket,
        "comments": comments,
        "attachments": attachments,
        "attachment_accept": ",".join(TicketAttachment.ALLOWED),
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


@require_GET
def attachment_download(request, pk):
    """Send an attachment, but only to someone who may see it.

    There is no public address for uploaded files: everything goes through here. A file the person
    can't see (someone else's ticket, or a file on an internal note) gives the same 404 as a file
    that doesn't exist. It is always sent as a download, never opened in the browser.
    """
    attachment = get_object_or_404(TicketAttachment.objects.visible_to(request.user), pk=pk)
    try:
        handle = attachment.file.open("rb")
    except FileNotFoundError:
        raise Http404("That file is no longer available.") from None
    return FileResponse(
        handle,
        as_attachment=True,
        filename=attachment.original_name,
        content_type="application/octet-stream",
    )


def _other_agents(viewer):
    """The other active IT people (agents and admins) the queue can be narrowed to, ordered by name."""
    people = [person for person in it_staff_users() if person.is_active and person.pk != viewer.pk]
    people.sort(key=lambda person: (person.get_full_name() or person.email).lower())
    return people


@it_staff_required
@require_GET
def queue(request):
    """The IT queue: active tickets, most urgent first, with simple filters. IT staff only.

    Filters come from the address (?status=OPEN&priority=HIGH&show=mine&q=printer&overdue=1).
    "show" is "mine", "unassigned", "agent-<pk>" (one other IT person's tickets) or empty for everyone's.
    Anything that isn't a real value is ignored, so a tampered address can't break the page.
    With overdue=1 only tickets past their due time that IT still has to act on are shown, oldest due first.
    """
    status = request.GET.get("status", "")
    priority = request.GET.get("priority", "")
    show = request.GET.get("show", "")
    query = request.GET.get("q", "").strip()[:100]
    overdue = request.GET.get("overdue") == "1"
    if status not in Ticket.Status.values:
        status = ""
    if priority not in Ticket.Priority.values:
        priority = ""

    other_agents = _other_agents(request.user)
    agent = None
    if show == "mine":
        agent = request.user
    elif show.startswith("agent-"):
        # Only an agent the menu offers counts; any other number or text is ignored.
        agent = next((person for person in other_agents if f"agent-{person.pk}" == show), None)
        if agent is None:
            show = ""
    elif show != "unassigned":
        show = ""

    visible = Ticket.objects.visible_to(request.user)
    tickets = (
        visible.queue(
            status=status,
            priority=priority,
            agent=agent,
            unassigned_only=show == "unassigned",
        )
        .search(query)
        .with_people()
    )
    if overdue:
        tickets = tickets.overdue()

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
        "overdue": overdue,
        "overdue_count": visible.overdue().count(),
        "priority_choices": Ticket.Priority.choices,
        "agent_options": [
            {"value": f"agent-{person.pk}", "label": person.get_full_name() or person.email} for person in other_agents
        ],
    }
    return render(request, "tickets/queue.html", context)


# ---------------------------------------------------------------------------
# The buttons on the ticket page and the dashboard. Each one only accepts POST,
# finds the ticket through visible_to(), then hands the change to
# tickets/services.py, which decides who may do it (PermissionDenied gives a
# 403) and whether the workflow allows it (WorkflowError becomes a message on
# the page). A hidden "next" field sends the person back to the page they
# pressed the button on, but only if it is a page on this site.
# ---------------------------------------------------------------------------


def _get_ticket(request, pk):
    """A ticket this person may see; anything else is the same 404 as a missing ticket."""
    return get_object_or_404(Ticket.objects.visible_to(request.user), pk=pk)


def _back_to(request, ticket):
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(target)
    return redirect("tickets:ticket_detail", pk=ticket.pk)


def _run(request, ticket, action, *args, done):
    try:
        action(ticket, request.user, *args)
    except WorkflowError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, done)
    return _back_to(request, ticket)


@it_staff_required
@require_POST
def ticket_assign(request, pk):
    ticket = _get_ticket(request, pk)
    form = AssignForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose an agent to assign the ticket to.")
        return _back_to(request, ticket)
    agent = form.cleaned_data["agent"]
    return _run(request, ticket, assign_ticket, agent, done=f"Assigned to {agent.get_full_name() or agent.email}.")


@it_staff_required
@require_POST
def ticket_take(request, pk):
    """The "Take it" button: an IT person takes a ticket nobody has yet."""
    ticket = _get_ticket(request, pk)
    return _run(request, ticket, take_ticket, done="You've taken this ticket.")


@it_staff_required
@require_POST
def ticket_status(request, pk):
    ticket = _get_ticket(request, pk)
    form = StatusForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose a status.")
        return _back_to(request, ticket)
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
        return _back_to(request, ticket)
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
        return _back_to(request, ticket)
    category = form.cleaned_data["category"]
    return _run(request, ticket, change_category, category, done=f"Category changed to {category.name}.")


@require_POST
def ticket_comment(request, pk):
    """Anyone who can see the ticket can comment; only IT staff can mark a note internal.

    Files chosen with the comment are saved on it. They are checked together with the comment, so a
    refused file means no comment is added at all.
    """
    ticket = _get_ticket(request, pk)
    form = CommentForm(request.POST, request.FILES)
    if not form.is_valid():
        if "body" in form.errors:
            messages.error(request, "Write a comment first.")
        else:
            messages.error(request, form.errors["attachments"][0])
        return _back_to(request, ticket)
    data = form.cleaned_data
    try:
        comment = add_comment(ticket, request.user, data["body"], data["is_internal"])
    except WorkflowError as error:
        messages.error(request, str(error))
        return _back_to(request, ticket)
    saved = _save_attachments(request, ticket, data["attachments"], comment)
    done = "Internal note added." if data["is_internal"] else "Comment added."
    if saved:
        done += f" {_files_text(saved)} attached."
    messages.success(request, done)
    return _back_to(request, ticket)


@require_POST
def ticket_reopen(request, pk):
    """Only the person who logged the ticket can reopen it (services.py checks)."""
    ticket = _get_ticket(request, pk)
    return _run(request, ticket, reopen_ticket, done="Ticket reopened.")
