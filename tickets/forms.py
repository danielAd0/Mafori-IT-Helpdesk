from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from .models import Category, Location, Ticket, TicketAttachment


def it_staff_users():
    """Active agents and admins: the only people a ticket can be assigned to."""
    User = get_user_model()
    return User.objects.filter(is_active=True, role__in=[User.Role.AGENT, User.Role.ADMIN]).order_by("email")


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """A file box that takes several files; cleaned_data is a list (empty when nothing was chosen)."""

    widget = MultipleFileInput

    def clean(self, data, initial=None):
        single_file_clean = super().clean
        if isinstance(data, (list, tuple)):
            files = [single_file_clean(item, initial) for item in data]
        else:
            files = [single_file_clean(data, initial)]
        return [file for file in files if file]


def attachments_field():
    """The "attachments" box, the same on the ticket form and the comment form."""
    kinds = ", ".join(sorted(extension.lstrip(".") for extension in TicketAttachment.ALLOWED))
    megabytes = TicketAttachment.MAX_SIZE // (1024 * 1024)
    return MultipleFileField(
        required=False,
        label="Attachments",
        help_text=f"Up to {TicketAttachment.MAX_PER_TICKET} files, {megabytes} MB each. Allowed: {kinds}.",
        widget=MultipleFileInput(attrs={"accept": ",".join(TicketAttachment.ALLOWED)}),
    )


def check_attachments(files):
    """Raise ValidationError, naming the file, if any upload isn't allowed. Returns the files."""
    if len(files) > TicketAttachment.MAX_PER_TICKET:
        raise ValidationError(f"A ticket can have up to {TicketAttachment.MAX_PER_TICKET} files.")
    for uploaded in files:
        try:
            TicketAttachment.check_upload(uploaded)
        except ValidationError as error:
            raise ValidationError(f"{uploaded.name}: {error.messages[0]}") from error
    return files


class TicketForm(forms.ModelForm):
    """What an employee fills in. Requester and status are set by the view, never by the form."""

    attachments = attachments_field()

    class Meta:
        model = Ticket
        fields = ["subject", "category", "priority", "description", "asset_tag", "location"]
        widgets = {"description": forms.Textarea(attrs={"rows": 6})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Retired categories and locations can't be chosen for new tickets
        self.fields["category"].queryset = Category.objects.filter(is_active=True)
        self.fields["category"].empty_label = "Choose a category"
        self.fields["location"].queryset = Location.objects.filter(is_active=True)
        self.fields["location"].empty_label = "Choose a location"

    def clean_attachments(self):
        return check_attachments(self.cleaned_data["attachments"])


class AssignForm(forms.Form):
    agent = forms.ModelChoiceField(queryset=get_user_model().objects.none())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["agent"].queryset = it_staff_users()


class StatusForm(forms.Form):
    status = forms.ChoiceField(choices=Ticket.Status.choices)
    resolution_note = forms.CharField(required=False, max_length=5000)


class PriorityForm(forms.Form):
    priority = forms.ChoiceField(choices=Ticket.Priority.choices)


class CategoryForm(forms.Form):
    category = forms.ModelChoiceField(queryset=Category.objects.none())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(is_active=True)


class CommentForm(forms.Form):
    body = forms.CharField(max_length=5000)
    is_internal = forms.BooleanField(required=False)
    attachments = attachments_field()

    def clean_attachments(self):
        return check_attachments(self.cleaned_data["attachments"])
