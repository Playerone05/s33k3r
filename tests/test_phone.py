"""Phone-width layout: the rules that keep pages from running off the side of a small screen."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "s33k3r" / "static"
APP, APP_CSS, DESK_CSS = ((STATIC / f).read_text() for f in ("app.html", "app.css", "desk.css"))
PHONE = DESK_CSS.split("/* ---- phones ---- */")[-1]
# tables that turn into one block per row on a phone, with the column names that get no label of their own
UNLABELLED = {"sGrid": {"strategy", "state", "why"}, "dlRows": {"round", "decision", "why"},
              "scanRows": {"time", "strategy", "decision", "reason"}, "ptRows": set(), "rsRows": set(),
              "prRows": set(), "btStrats": {"strategy"}}


def columns(body_id: str) -> list[str]:
    head = APP[:APP.index(f'id="{body_id}"')].rsplit("<thead>", 1)[1].split("</thead>")[0]
    return [h.lower() for h in re.findall(r"<th(?:\s[^>]*)?>([^<]*)</th>", head)]


def test_phone_labels_match_the_table_headings():
    rules = re.findall(r'([^{}]+)\{content:"([^"]+)"\}', PHONE)
    for body_id, unlabelled in UNLABELLED.items():
        for n, name in enumerate(columns(body_id), 1):
            found = {text.lower() for sel, text in rules
                     if re.search(rf"#{body_id} tr > :nth-child\({n}\)(:not\(\[colspan\]\))?::before", sel)}
            assert found == (set() if name in unlabelled else {name}), (body_id, n, name, found)


def test_strategy_cards_can_shrink_to_the_screen():
    assert re.findall(r"\.sgrid\.wide\{grid-template-columns:repeat\(auto-fill,minmax\((\d+)px", APP_CSS) == ["400"]
    assert "minmax(min(440px,100%),1fr)" in APP_CSS
