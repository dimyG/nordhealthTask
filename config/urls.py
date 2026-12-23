"""Root URL routing for the idempotent bulk import service."""

from django.urls import include, path

urlpatterns = [
    path(
        "api/",
        include("imports.urls"),
    ),
]
