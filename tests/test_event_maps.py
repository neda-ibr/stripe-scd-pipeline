import re
from pathlib import Path

from stripe_scd.extract import EVENT_TYPES

MACRO = Path(__file__).parents[1] / "dbt" / "macros" / "stripe_event_maps.sql"


def test_macro_allow_list_matches_extractor():
    text = MACRO.read_text()
    block = text.split("macro stripe_event_types", 1)[1].split("endmacro", 1)[0]
    types = re.findall(r"^\s*'([a-z_.]+)':\s*\['(\w+)',\s*(\d)\]", block, re.MULTILINE)
    assert sorted(t for t, _, _ in types) == sorted(EVENT_TYPES)
    assert len(types) == len(set(types)) == 19
