"""DRF (Django REST Framework) serializers for clinic and bulk import endpoints."""

from rest_framework import serializers

from imports.models import Clinic


class ClinicSerializer(serializers.ModelSerializer):
    """Serializer (JSON-to-model validator and formatter) for Clinic objects.

    :return: None.
    :raises None: Standard DRF ModelSerializer class.
    """

    class Meta:
        """Metadata linking ClinicSerializer to the Clinic model and its fields.

        :return: None.
        :raises None: Metadata container only.
        """

        model = Clinic
        fields = (
            "id",
            "name",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "created_at",
            "updated_at",
        )
