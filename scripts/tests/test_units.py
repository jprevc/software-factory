"""A host script that reads a FACTORY_* setting runs from a unit that loads host.env, as the dashboard it talks to does."""
import re
import unittest
from pathlib import Path


class UnitsLoadHostEnv(unittest.TestCase):
    def test_factory_report_unit_loads_host_env(self) -> None:
        # factory-report sends FACTORY_CANONICAL_HOST as its Host; without host.env it asks the dashboard
        # by the default name, is redirected to the configured one, and loops (incident 31).
        self.assertIn("FACTORY_CANONICAL_HOST", Path("host/factory-report").read_text())
        unit = Path("host/systemd/factory-report.service").read_text()
        self.assertRegex(unit, re.compile(r"^EnvironmentFile=-%h/\.config/factory-relay/host\.env$", re.M))


if __name__ == "__main__":
    unittest.main()
