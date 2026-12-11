import os

# Tests run on in-memory SQLite and never touch ~/.local/state.
os.environ.setdefault("FACTORY_DASHBOARD_DB", ":memory:")
