"""Application configuration and SQLite connection initialization."""

from django.apps import AppConfig
from django.db.backends.signals import connection_created


def configure_sqlite_connection(
    sender,
    connection,
    **kwargs,
):
    """Apply durability and concurrency pragmas (SQLite configuration commands) on each connection.

    :param sender: The database backend class sending the signal.
    :param connection: The newly opened Django database connection wrapper.
    :param kwargs: Additional signal keyword arguments from Django.
    :return: None.
    :raises DatabaseError: If executing any SQLite PRAGMA fails.
    """
    # Skip pragma setup when running on a non-SQLite database engine.
    if connection.vendor != "sqlite":
        return

    # Configure WAL (Write-Ahead Logging) for concurrent reads, busy timeout, and foreign keys.
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA busy_timeout=20000;")
        cursor.execute("PRAGMA foreign_keys=ON;")


class ImportsConfig(AppConfig):
    """Django AppConfig (application metadata class) for the imports app.

    :return: None.
    :raises None: Standard Django configuration class.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "imports"

    def ready(self):
        """Register the SQLite PRAGMA hook when Django initializes the application.

        :return: None.
        :raises None: Connecting a signal handler does not raise.
        """
        # Use dispatch_uid to avoid attaching duplicate handlers on Django reloads.
        connection_created.connect(
            configure_sqlite_connection,
            dispatch_uid="imports_configure_sqlite_connection",
        )
