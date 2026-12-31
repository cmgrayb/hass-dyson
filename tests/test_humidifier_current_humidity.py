"""Tests for humidifier_current_humidity in device_utils."""

import pytest

from custom_components.hass_dyson.device_utils import humidifier_current_humidity


@pytest.mark.parametrize(
    ("environmental_data", "expected"),
    [
        ({"hact": "0055"}, 55),
        ({"hact": "0100"}, 100),
        ({"hact": "0000"}, None),
        ({"hact": "0101"}, None),
        ({"hact": "OFF"}, None),
        ({"hact": "INIT"}, None),
        ({"hact": None}, None),
        ({}, None),
    ],
)
def test_humidifier_current_humidity(environmental_data, expected):
    """The reading is hact; anything that is not a percentage gives None."""
    assert humidifier_current_humidity(environmental_data) == expected
