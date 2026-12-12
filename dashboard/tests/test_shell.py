import re
from pathlib import Path

import pytest
from django.template import Context, Template
from django.test import Client

from core.templatetags.shell import KIND_LABELS

pytestmark = pytest.mark.django_db
HOST = "bosgame:8600"
TOKENS = Path(__file__).resolve().parent.parent / "core" / "static" / "core" / "tokens.css"


@pytest.mark.parametrize("path", ["/", "/activity", "/metrics", "/report"])
def test_each_tab_renders_in_the_shell(path: str) -> None:
    response = Client().get(path, HTTP_HOST=HOST)
    body = response.content.decode()
    assert response.status_code == 200
    for tab in ("Now", "Activity", "Metrics", "Report"):
        assert f"{tab}" in body
    assert 'aria-current="page"' in body
    empty = {"/activity": "No Work item has an Event", "/": None, "/metrics": None, "/report": None}.get(path, "Nothing to show yet")
    if empty:
        assert empty in body
    else:
        assert "Nothing to show yet" not in body


def test_title_carries_the_waiting_count() -> None:
    body = Client().get("/", HTTP_HOST=HOST).content.decode()
    assert re.search(r"<title>[^<]*\(0\)[^<]*</title>", body)
    other = Client().get("/metrics", HTTP_HOST=HOST).content.decode()
    assert re.search(r"<title>[^<]*\(0\)[^<]*</title>", other)


@pytest.mark.parametrize("kind", sorted(KIND_LABELS))
def test_badge_renders_icon_and_word(kind: str) -> None:
    html = Template(f"{{% load shell %}}{{% kind_badge '{kind}' %}}").render(Context())
    assert "<svg" in html and "<path" in html or "<circle" in html or "<rect" in html
    assert f"</svg>{KIND_LABELS[kind]}</span>" in html
    assert f"kind-{kind}" in html


def test_polling_attribute_has_the_visibility_guard() -> None:
    html = Template("{% load shell %}<div {% poll '/x' 30 %}></div>").render(Context())
    assert 'hx-trigger="every 30s [document.visibilityState === &#x27;visible&#x27;]"' in html


def _contrast(a: str, b: str) -> float:
    def lum(h: str) -> float:
        rgb = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _themes() -> dict[str, dict[str, str]]:
    css = TOKENS.read_text()
    dark = css.split(":root{", 1)[1].split("}", 1)[0]
    light = css.split("prefers-color-scheme:light", 1)[1]
    return {name: dict(re.findall(r"--(kind-[a-z]+-(?:bg|fg)):(#[0-9a-f]{6})", block)) for name, block in
            (("dark", dark), ("light", dark + light))}


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("kind", sorted(KIND_LABELS))
def test_badge_text_passes_contrast_on_its_fill(theme: str, kind: str) -> None:
    colours = _themes()[theme]
    assert _contrast(colours[f"kind-{kind}-bg"], colours[f"kind-{kind}-fg"]) >= 4.5
