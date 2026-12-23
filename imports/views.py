"""DRF (Django REST Framework) ViewSet for clinic management and bulk imports."""

from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from imports.models import Clinic
from imports.serializers import (
    BatchResultSerializer,
    BulkImportRequestSerializer,
    ClinicSerializer,
)
from imports.services import import_clients, import_patients


class ClinicViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    """API ViewSet (class handling related HTTP endpoints) for clinics and bulk imports.

    :return: None.
    :raises None: Standard DRF ViewSet definition.
    """

    queryset = Clinic.objects.order_by("id")
    serializer_class = ClinicSerializer

    def _handle_bulk_import(
        self,
        request,
        import_fn,
    ):
        """Resolve clinic, validate envelope, run the bulk import service, and return HTTP 200.

        :param request: DRF Request object carrying the JSON batch envelope.
        :param import_fn: Service callable accepting (clinic, raw_records) and returning BatchResult.
        :return: DRF Response (HTTP 200) containing BatchResult summary and per-record results.
        :raises Http404: If the clinic ID does not exist (handled by DRF).
        :raises ValidationError: If the request envelope is malformed (handled by DRF as HTTP 400).
        """
        # Resolve clinic via DRF's get_object so nonexistent clinics return standard 404.
        clinic = self.get_object()

        # Validate top-level JSON envelope via DRF so malformed payloads return standard 400.
        request_serializer = BulkImportRequestSerializer(data=request.data)
        request_serializer.is_valid(raise_exception=True)

        # Run per-record import logic and serialize the structured BatchResult response.
        batch_result = import_fn(
            clinic,
            request_serializer.validated_data["records"],
        )
        response_serializer = BatchResultSerializer(batch_result)
        return Response(
            response_serializer.data,
            status.HTTP_200_OK,
        )

    @action(
        detail=True,
        methods=["post"],
        url_path="clients/bulk",
    )
    def bulk_clients(
        self,
        request,
        pk=None,
    ):
        """Idempotently bulk-import client (pet owner) records for the requested clinic.

        :param request: DRF Request object carrying the JSON batch envelope.
        :param pk: Clinic primary key extracted from the URL path.
        :return: DRF Response (HTTP 200) containing BatchResult summary and per-record results.
        :raises Http404: If the clinic ID does not exist.
        :raises ValidationError: If the request envelope is malformed.
        """
        return self._handle_bulk_import(
            request,
            import_clients,
        )

    @action(
        detail=True,
        methods=["post"],
        url_path="patients/bulk",
    )
    def bulk_patients(
        self,
        request,
        pk=None,
    ):
        """Idempotently bulk-import patient (animal) records for the requested clinic.

        :param request: DRF Request object carrying the JSON batch envelope.
        :param pk: Clinic primary key extracted from the URL path.
        :return: DRF Response (HTTP 200) containing BatchResult summary and per-record results.
        :raises Http404: If the clinic ID does not exist.
        :raises ValidationError: If the request envelope is malformed.
        """
        return self._handle_bulk_import(
            request,
            import_patients,
        )
