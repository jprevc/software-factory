#!/usr/bin/env python3
"""Django's command-line entry point for the factory dashboard."""

import os
import sys


def main() -> None:
    """Runs Django's command line."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "factory_dashboard.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
