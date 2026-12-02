"""Root URLs. Jack adds the app's pages here as each miletone lands."""

from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

admin.site.site_header = "Mafori IT Helpdesk admin"
admin.site.site_title = "Mafori IT Helpdesk"
admin.site.index_title = "Manage users, departments and categories"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("tickets/", include("tickets.urls")),
    # The home page is the dashboard. "/" is kept (and named "home") so old links and
    # bookmarks still work; Sifiso can delete the home_url fallbacks and home.html.
    path("", RedirectView.as_view(pattern_name="tickets:dashboard", permanent=False), name="home"),
]
