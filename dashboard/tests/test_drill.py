"""The drill command: PASS on a paused database, FAIL on one the restore left running."""
import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core import scheduler
from core.models import Task


@pytest.mark.django_db
def test_a_paused_copy_starts_nothing_and_resumes() -> None:
    scheduler.pause(reason="restored")
    out = StringIO()
    call_command("drill", stdout=out)
    assert all(json.loads(out.getvalue()).values())
    assert not scheduler.is_paused()
    assert Task.objects.get().status == Task.Status.QUEUED


@pytest.mark.django_db
def test_a_copy_left_running_fails() -> None:
    scheduler.resume()
    with pytest.raises(CommandError, match="restored paused"):
        call_command("drill", stdout=StringIO())
