"""DRF (Django REST Framework) ViewSet for clinic management and bulk imports."""

from rest_framework import mixins, viewsets

from imports.models import Clinic
from imports.serializers import ClinicSerializer


class ClinicViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    """API ViewSet (class handling related HTTP endpoints) for listing and creating clinics.

    :return: None.
    :raises None: Standard DRF ViewSet definition.
    """

    queryset = Clinic.objects.order_by("id")
    serializer_class = ClinicSerializer
