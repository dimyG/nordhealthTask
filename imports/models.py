"""Database models and unique constraints for clinics, clients, and patients."""

from django.db import models


class TimestampedModel(models.Model):
    """Abstract base model (shared template table not created in the DB) adding audit timestamps.

    :return: None.
    :raises None: Standard Django abstract model definition.
    """

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Django model metadata marking this class as abstract (no standalone DB table).

        :return: None.
        :raises None: Metadata container only.
        """

        abstract = True


class Clinic(TimestampedModel):
    """Veterinary clinic whose legacy data is being migrated into Provet.

    :return: None.
    :raises None: Standard Django model definition.
    """

    name = models.CharField(max_length=255)

    def __str__(self):
        """Return a readable clinic label for debugging and admin views.

        :return: The clinic name string.
        :raises None: Attribute access on saved or unsaved instances.
        """
        return self.name


class Client(TimestampedModel):
    """Pet owner imported from a clinic's legacy system.

    :return: None.
    :raises None: Standard Django model definition.
    """

    clinic = models.ForeignKey(
        Clinic,
        models.PROTECT,
        related_name="clients",
    )
    source_id = models.CharField(max_length=255)
    first_name = models.CharField(max_length=255)
    last_name = models.CharField(max_length=255)
    email = models.EmailField(
        max_length=254,
        null=True,
        blank=True,
    )
    source_updated_at = models.DateTimeField()

    class Meta:
        """Database constraints ensuring each clinic never stores duplicate client source IDs.

        :return: None.
        :raises None: Metadata container only.
        """

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "clinic",
                    "source_id",
                ],
                name="uniq_client_clinic_source_id",
            ),
        ]

    def __str__(self):
        """Return a readable client label showing clinic and legacy source ID.

        :return: Formatted string containing clinic ID and source_id.
        :raises None: Attribute access only.
        """
        return f"{self.clinic_id}:{self.source_id}"


class Patient(TimestampedModel):
    """Animal patient imported from a clinic's legacy system and linked to an owner.

    :return: None.
    :raises None: Standard Django model definition.
    """

    # Store clinic directly so the DB can enforce UNIQUE(clinic_id, source_id) without a JOIN.
    clinic = models.ForeignKey(
        Clinic,
        models.PROTECT,
        related_name="patients",
    )
    owner = models.ForeignKey(
        Client,
        models.PROTECT,
        related_name="patients",
    )
    source_id = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    species = models.CharField(max_length=100)
    date_of_birth = models.DateField(
        null=True,
        blank=True,
    )
    source_updated_at = models.DateTimeField()

    class Meta:
        """Database constraints ensuring each clinic never stores duplicate patient source IDs.

        :return: None.
        :raises None: Metadata container only.
        """

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "clinic",
                    "source_id",
                ],
                name="uniq_patient_clinic_source_id",
            ),
        ]

    def __str__(self):
        """Return a readable patient label showing clinic and legacy source ID.

        :return: Formatted string containing clinic ID and source_id.
        :raises None: Attribute access only.
        """
        return f"{self.clinic_id}:{self.source_id}"
