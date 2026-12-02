"""Every state key of the enum sensors and word options of the selects is translated."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.hass_dyson.sensor import (
    AQI_CATEGORY_STATES,
    CONNECTION_STATUS_STATES,
)

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components/hass_dyson/translations"
)

EXPECTED_STATES = {
    ("sensor", "aqi_category"): set(AQI_CATEGORY_STATES.values()),
    ("sensor", "connection_status"): set(CONNECTION_STATUS_STATES.values()),
    ("select", "oscillation_mode"): {"breeze", "custom"},
    ("select", "tilt_oscillation_mode"): {"breeze"},
    ("select", "oscillation"): {"off"},
}


@pytest.mark.parametrize("lang", ["en", "de", "fr"])
def test_state_keys_are_translated(lang: str) -> None:
    """Each state key has a non-empty name in every translation file."""
    entity = json.loads((TRANSLATIONS / f"{lang}.json").read_text(encoding="utf-8"))[
        "entity"
    ]
    for (platform, key), states in EXPECTED_STATES.items():
        translated = entity[platform][key]["state"]
        assert set(translated) == states, (lang, platform, key)
        assert all(translated.values()), (lang, platform, key)
