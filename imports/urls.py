"""URL routes for the imports API registered through DRF's DefaultRouter."""

from rest_framework.routers import DefaultRouter

from imports.views import ClinicViewSet

# Disable trailing slashes so endpoints match /api/clinics and .../bulk directly.
router = DefaultRouter(trailing_slash=False)
router.register(
    "clinics",
    ClinicViewSet,
    "clinic",
)

urlpatterns = router.urls
