"""Test cases for HCHO sensor handling of 'NONE' values - Bug fix for issue reported with model 438E."""

from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.hass_dyson.const import DOMAIN
from custom_components.hass_dyson.sensor import (
    DysonFormaldehydeSensor,
    async_setup_entry,
)


class TestHCHONoneValueHandling:
    """Test HCHO sensor handling of 'NONE' values from device data."""

    def test_formaldehyde_sensor_none_value_processing(self, mock_coordinator):
        """Test formaldehyde sensor correctly handles 'NONE' values without errors.

        This test addresses bug report where device sends 'hcho': 'NONE' and 'hchr': 'NONE',
        causing ValueError when sensor tries to convert 'NONE' to int, resulting in warnings
        and 'Unknown' state in UI.
        """
        # Arrange
        sensor = DysonFormaldehydeSensor(mock_coordinator)
        mock_coordinator.data = {
            "environmental-data": {
                "hcho": "NONE",  # Device reports HCHO sensor unavailable
                "hchr": "NONE",  # Device reports HCHR sensor unavailable
            }
        }

        # Act
        with patch.object(sensor, "async_write_ha_state"):
            sensor._handle_coordinator_update()

        # Assert
        # Sensor should gracefully handle 'NONE' and set value to None (unavailable)
        # instead of attempting int conversion and showing 'Unknown'
        assert sensor._attr_native_value is None

    def test_formaldehyde_sensor_mixed_none_and_valid_value(self, mock_coordinator):
        """Test formaldehyde sensor uses valid value when one is 'NONE' and other is valid."""
        # Arrange
        sensor = DysonFormaldehydeSensor(mock_coordinator)
        mock_coordinator.data = {
            "environmental-data": {
                "hcho": "NONE",  # Legacy sensor unavailable
                "hchr": "0005",  # Revised sensor has valid value
            }
        }

        # Act
        with patch.object(sensor, "async_write_ha_state"):
            sensor._handle_coordinator_update()

        # Assert
        # Should use the valid hchr value: 5 raw -> 0.005 mg/m³
        assert sensor._attr_native_value == 0.005

    def test_formaldehyde_sensor_both_none_fallback_order(self, mock_coordinator):
        """Test formaldehyde sensor respects hchr > hcho fallback order with 'NONE' values."""
        # Arrange
        sensor = DysonFormaldehydeSensor(mock_coordinator)
        mock_coordinator.data = {
            "environmental-data": {
                "hcho": "0003",  # Legacy sensor has value
                "hchr": "NONE",  # Revised sensor unavailable
            }
        }

        # Act
        with patch.object(sensor, "async_write_ha_state"):
            sensor._handle_coordinator_update()

        # Assert
        # Should fall back to hcho value: 3 raw -> 0.003 mg/m³
        assert sensor._attr_native_value == 0.003

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("hcho_data", "expected"),
        [
            ({"hcho": "NONE", "hchr": "NONE"}, False),
            ({"hcho": "NONE"}, False),
            ({"hchr": "NONE"}, False),
            ({}, False),
            ({"hcho": None, "hchr": ""}, False),
            ({"hcho": "NONE", "hchr": "0005"}, True),
            ({"hcho": "0003", "hchr": "NONE"}, True),
            ({"hcho": "0003", "hchr": "0005"}, True),
            ({"hcho": "OFF", "hchr": "NONE"}, True),
            ({"hcho": "NONE", "hchr": "INIT"}, True),
            ({"hchr": "0"}, True),
        ],
    )
    async def test_sensor_creation_uses_reported_hcho_values(self, hcho_data, expected):
        """Create the sensor only when at least one HCHO field is not NONE."""
        hass = MagicMock(spec=HomeAssistant)
        config_entry = MagicMock()
        config_entry.entry_id = "test_entry"
        coordinator = MagicMock()
        coordinator.device_capabilities = ["ExtendedAQ"]
        coordinator.device_category = ["ec"]
        coordinator.serial_number = "TEST-001"
        coordinator.config_entry.data = {}
        coordinator.data = {
            "environmental-data": {"pm25": "0004", "pm10": "0002", **hcho_data}
        }
        hass.data = {DOMAIN: {config_entry.entry_id: coordinator}}
        add_entities = MagicMock()

        assert await async_setup_entry(hass, config_entry, add_entities) is True
        add_entities.assert_called_once()
        entities = add_entities.call_args.args[0]
        assert any(type(entity).__name__ == "DysonPM25Sensor" for entity in entities)
        assert (
            any(isinstance(entity, DysonFormaldehydeSensor) for entity in entities)
            is expected
        )
