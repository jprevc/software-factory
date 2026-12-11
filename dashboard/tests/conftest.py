import os

import pytest

# Tests run on in-memory SQLite and never touch ~/.local/state.
os.environ.setdefault("FACTORY_DASHBOARD_DB", ":memory:")


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    # The manifest storage needs collectstatic; tests render {% static %} without it.
    settings.STORAGES = {**settings.STORAGES, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}
