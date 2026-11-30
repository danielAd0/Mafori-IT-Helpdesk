from django import forms
from django.contrib.auth import get_user_model

from .models import Category, Location, Ticket


def it_staff_users():
    """Active agents and admins: the only people a ticket can be assigned to."""
    User = get_user_model()
    return User.objects.filter(is_active=True, role__in=[User.Role.AGENT, User.Role.ADMIN]).order_by("email")


class TicketForm(forms.ModelForm):
    """What an employee fills in. Requester and status are set by the view, never by the form."""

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
