from django.urls import path

from . import views

app_name = "tickets"


urlpatterns = [
    path("", views.my_tickets, name="my_tickets"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("new/", views.ticket_create, name="ticket_create"),
    path("queue/", views.queue, name="queue"),
    path("<int:pk>/", views.ticket_detail, name="ticket_detail"),
    path("<int:pk>/assign/", views.ticket_assign, name="ticket_assign"),
    path("<int:pk>/take/", views.ticket_take, name="ticket_take"),
    path("<int:pk>/status/", views.ticket_status, name="ticket_status"),
    path("<int:pk>/priority/", views.ticket_priority, name="ticket_priority"),
    path("<int:pk>/category/", views.ticket_category, name="ticket_category"),
    path("<int:pk>/comment/", views.ticket_comment, name="ticket_comment"),
    path("<int:pk>/reopen/", views.ticket_reopen, name="ticket_reopen"),
    path("attachments/<int:pk>/", views.attachment_download, name="attachment_download"),
]
