"""URL patterns for organization-level External Integrations."""

from __future__ import annotations

from django.urls import path

from . import views

app_name = "credentials"

urlpatterns = [
    path("", views.integrations_list, name="integrations_list"),
    path("<str:provider>/save/", views.integration_save, name="integration_save"),
    path("<str:provider>/remove/", views.integration_remove, name="integration_remove"),
    path("<str:provider>/test/", views.integration_test, name="integration_test"),
]
