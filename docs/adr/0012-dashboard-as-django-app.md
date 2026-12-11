# The dashboard is a Django app with its own database

The dashboard was one standard-library script that kept only the latest collection in `data.json` and rendered HTML from f-strings. It becomes a Django project under `dashboard/` (a `uv` project on bosgame), whose collection writes to Django models in SQLite and whose pages are templates with htmx. That keeps history for charts and makes the UI maintainable. It is a deliberate exception: the other host tools stay standard-library scripts, and `factory-report` reads the dashboard's data instead of `data.json`.
