import re

import yaml

from conftest import FEATURE_ROOT
from household.sops import load_sops

TEMPLATE = FEATURE_ROOT / "template"
SOPS = TEMPLATE / "SOPs"


def test_every_template_sop_has_domain_and_for_everyone():
    sops = load_sops(TEMPLATE)
    assert sops
    for sop in sops:
        assert sop.domain != "Other", sop.name
        assert "## For everyone" in sop.body, sop.name


def test_sop_template_lists_sections_in_order():
    text = (SOPS / "_sop-template.md").read_text(encoding="utf-8")
    assert re.findall(r"^## (.+)$", text, re.M) == [
        "For everyone", "Purpose", "Trigger", "Steps", "Files touched", "Command",
    ]
    front = yaml.safe_load(text.split("---")[1])
    assert {"title", "domain", "updated"} <= set(front)


def test_updating_sops_exists_and_says_the_rules():
    sop = next(s for s in load_sops(TEMPLATE) if s.name == "updating-sops.md")
    assert sop.domain == "sops"
    text = (SOPS / "updating-sops.md").read_text(encoding="utf-8")
    for phrase in ("Moot", "status: retired", "Never rename", "SOPs/<name>.md"):
        assert phrase in text


def test_existing_sop_text_not_reworded():
    text = (SOPS / "house-finances.md").read_text(encoding="utf-8")
    assert "1. Once, at the start: record the opening balance with `open`." in text
    assert "7. Adding a member or a category: edit `household.yaml` AND add the matching" in text
    assert "Events and the calendar are covered in `SOPs/calendar.md`." in (text)


def test_sop_reader_unit_has_no_force_and_placeholders():
    unit = (FEATURE_ROOT / "systemd" / "household-sop-reader.service").read_text(encoding="utf-8")
    assert "<lmf>" in unit and "<vault>" in unit
    assert "serve --vault <vault>" in unit
    assert "--force" not in unit.replace("Never add --force", "")
    assert "Restart=on-failure" in unit
