"""Django command-line entry point for administrative tasks."""

import os
import sys


def main():
    """Run Django administrative commands from the command line.

    :return: None.
    :raises ImportError: If Django is not installed or active in the environment.
    """
    # Point Django to our project settings module if none was set.
    os.environ.setdefault(
        "DJANGO_SETTINGS_MODULE",
        "config.settings",
    )

    # Import and run Django's command runner.
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
