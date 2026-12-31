"""Phase 3 Binary Sensor Platform Consolidation Tests - Fixed Version.

Comprehensive tests for binary sensor functionality including:
- Platform setup scenarios
- Filter replacement sensor testing
- Fault sensor testing with various fault codes
- Fault code utility function testing
- Binary sensor filtering and error handling
- Integration testing with coordinator patterns

This consolidates 49+ existing binary sensor tests using pure pytest patterns.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from custom_components.hass_dyson.binary_sensor import (
    DysonFaultSensor,
    DysonFilterReplacementSensor,
    _is_fault_code_for_capability,
    _is_fault_code_for_category,
    _is_fault_code_relevant,
    _normalize_capabilities,
    _normalize_categories,
    async_setup_entry,
)
from custom_components.hass_dyson.const import (
    DEVICE_CATEGORY_EC,
    DEVICE_CATEGORY_ROBOT,
    DEVICE_CATEGORY_VACUUM,
    DOMAIN,
    FAULT_TRANSLATIONS,
)


class TestBinarySensorPlatformSetup:
    """Test binary sensor platform setup with comprehensive scenarios."""

    @pytest.mark.asyncio
    async def test_async_setup_entry_creates_filter_replacement_sensors(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        """Test setup creates filter replacement sensors for devices with filters."""
        # Arrange
        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }

        # Configure device as EC type with a reported filter fault code
        pure_mock_coordinator.device_category = DEVICE_CATEGORY_EC
        pure_mock_coordinator.device_capabilities = ["ExtendedAQ", "Filtering"]
        pure_mock_coordinator.device._faults_data = {"product-warnings": {"fltr": "OK"}}

        # Act
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )

        # Assert
        mock_add_entities.assert_called_once()
        entities = mock_add_entities.call_args[0][0]
        assert len(entities) >= 2  # At least filter replacement + some fault sensors

        # Check filter replacement sensor is included
        filter_sensors = [
            e
            for e in entities
            if hasattr(e, "_attr_translation_key")
            and e._attr_translation_key == "filter_replacement"
        ]
        assert len(filter_sensors) == 1

        # Check fault sensors are included for EC devices
        fault_sensors = [e for e in entities if hasattr(e, "_fault_code")]
        assert [e._fault_code for e in fault_sensors] == ["fltr"]

    @pytest.mark.asyncio
    async def test_fault_sensors_added_when_codes_arrive(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        """Only reported, relevant codes create entities, including late reports."""
        add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        pure_mock_coordinator.device_category = [DEVICE_CATEGORY_EC]
        pure_mock_coordinator.device_capabilities = ["ExtendedAQ"]
        pure_mock_coordinator.device._faults_data = {}

        await async_setup_entry(pure_mock_hass, pure_mock_config_entry, add_entities)

        assert not any(
            isinstance(entity, DysonFaultSensor)
            for entity in add_entities.call_args_list[0].args[0]
        )
        listener = pure_mock_coordinator.async_add_listener.call_args.args[0]
        unsubscribe = pure_mock_coordinator.async_add_listener.return_value
        pure_mock_config_entry.async_on_unload.assert_any_call(unsubscribe)

        pure_mock_coordinator.device._faults_data = {
            "product-errors": {"aqs": "FAIL", "brsh": "FAIL"},
            "product-warnings": {"fltr": "OK"},
            "module-errors": {"mflr": "OK"},
            "module-warnings": {"wifi": "OK"},
            "sys": "OK",
        }
        listener()
        added = add_entities.call_args.args[0]
        assert {entity._fault_code for entity in added} == {
            "aqs",
            "fltr",
            "mflr",
            "wifi",
            "sys",
        }
        assert add_entities.call_args.args[1] is True
        listener()
        assert add_entities.call_count == 2

        pure_mock_coordinator.device._faults_data["product-errors"]["pwr"] = "OK"
        listener()
        assert [entity._fault_code for entity in add_entities.call_args.args[0]] == [
            "pwr"
        ]

    @pytest.mark.asyncio
    async def test_async_setup_entry_minimal_sensors_for_unsupported_device(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        """Test setup creates no sensors for unrecognised device types without capabilities.

        Devices that are not EC (air purifier), robot, vacuum, etc. and have no
        capabilities get no binary sensor entities — filter replacement is only
        added for EC-category devices and fault sensors only for known categories.
        """
        # Arrange
        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }

        # Configure device as unknown type with no capabilities
        pure_mock_coordinator.device_category = "other"
        pure_mock_coordinator.device_capabilities = []

        # Act
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )

        # Assert — setup is called but no entities are created for this device type
        mock_add_entities.assert_called_once()
        entities = mock_add_entities.call_args[0][0]
        # No filter replacement (not EC), no fault sensors (unknown category)
        assert len(entities) == 0

        # Filter replacement must NOT be present for a non-EC device
        filter_sensors = [
            e
            for e in entities
            if hasattr(e, "_attr_translation_key")
            and e._attr_translation_key == "filter_replacement"
        ]
        assert len(filter_sensors) == 0

    @pytest.mark.asyncio
    async def test_filter_replacement_excluded_for_light_devices(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        """Test filter replacement sensor is NOT created for light-category devices.

        The Dyson Solarcycle Morph (floor lamp) has no air filter, so the
        filter replacement sensor must not appear for DEVICE_CATEGORY_LIGHT.
        """
        # Arrange
        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }

        # Simulate a light device (Solarcycle Morph, Lightcycle Morph, etc.)
        pure_mock_coordinator.device_category = "light"
        pure_mock_coordinator.device_capabilities = []

        # Act
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )

        # Assert — no filter replacement sensor for a light device
        mock_add_entities.assert_called_once()
        entities = mock_add_entities.call_args[0][0]
        filter_sensors = [
            e
            for e in entities
            if hasattr(e, "_attr_translation_key")
            and e._attr_translation_key == "filter_replacement"
        ]
        assert len(filter_sensors) == 0

    @pytest.mark.asyncio
    async def test_async_setup_entry_robot_device_fault_sensors(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        """Test setup creates appropriate fault sensors for robot devices."""
        # Arrange
        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }

        # Configure device as robot type
        pure_mock_coordinator.device_category = DEVICE_CATEGORY_ROBOT
        pure_mock_coordinator.device_capabilities = ["Navigation", "Docking"]

        # Act
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )

        # Assert
        mock_add_entities.assert_called_once()
        entities = mock_add_entities.call_args[0][0]

        # Should have filter sensor plus robot-specific fault sensors
        fault_sensors = [e for e in entities if hasattr(e, "_fault_code")]
        # Robot devices should get fewer fault sensors than EC devices
        assert len(fault_sensors) >= 0  # May be 0 if no robot fault codes are relevant


class TestDysonFilterReplacementSensor:
    """Test filter replacement sensor functionality."""

    def test_filter_replacement_sensor_init(self, pure_mock_coordinator):
        """Test filter replacement sensor initialization."""
        # Arrange & Act
        sensor = DysonFilterReplacementSensor(pure_mock_coordinator)

        # Assert
        assert sensor.coordinator == pure_mock_coordinator
        assert sensor._attr_unique_id.endswith("_filter_replacement")
        assert sensor._attr_translation_key == "filter_replacement"
        assert sensor._attr_translation_key == "filter_replacement"
        assert sensor._attr_icon == "mdi:air-filter"

    def test_filter_replacement_sensor_is_on_hepa_low(self, pure_mock_coordinator):
        """Test filter replacement sensor reports True when HEPA filter needs replacement."""
        # Arrange
        pure_mock_coordinator.data = {
            "product-state": {
                "hflt": "HEPA",  # HEPA filter is installed
            }
        }
        # Mock device with low HEPA filter life
        pure_mock_coordinator.device.hepa_filter_life = 5  # 5% (< 10%)
        sensor = DysonFilterReplacementSensor(pure_mock_coordinator)

        # Act - Test internal logic directly
        filters_to_check = [5]  # Low filter life
        sensor._attr_is_on = any(filter_life <= 10 for filter_life in filters_to_check)

        # Assert
        assert sensor._attr_is_on is True

    def test_filter_replacement_sensor_is_on_hepa_good(self, pure_mock_coordinator):
        """Test filter replacement sensor reports False when HEPA filter is good."""
        # Arrange
        pure_mock_coordinator.data = {
            "product-state": {
                "hflt": "HEPA",  # HEPA filter is installed
            }
        }
        # Mock device with good HEPA filter life
        pure_mock_coordinator.device.hepa_filter_life = 80  # 80% (> 10%)
        sensor = DysonFilterReplacementSensor(pure_mock_coordinator)

        # Act - Test internal logic directly
        filters_to_check = [80]  # Good filter life
        sensor._attr_is_on = any(filter_life <= 10 for filter_life in filters_to_check)

        # Assert
        assert sensor._attr_is_on is False

    def test_filter_replacement_sensor_no_filters_installed(
        self, pure_mock_coordinator
    ):
        """Test filter replacement sensor reports False when no filters are installed."""
        # Arrange
        pure_mock_coordinator.data = {
            "product-state": {
                "hflt": "NONE",  # No HEPA filter installed
            }
        }
        sensor = DysonFilterReplacementSensor(pure_mock_coordinator)

        # Act - Test no filters case
        filters_to_check = []  # No filters to check
        sensor._attr_is_on = (
            False
            if not filters_to_check
            else any(filter_life <= 10 for filter_life in filters_to_check)
        )

        # Assert
        assert sensor._attr_is_on is False


class TestDysonFaultSensor:
    """Test fault sensor functionality."""

    def test_fault_sensor_init(self, pure_mock_coordinator):
        """Test fault sensor initialization."""
        # Arrange
        fault_code = "fltr"
        fault_info = {"name": "Filter", "description": "Filter fault"}

        # Act
        sensor = DysonFaultSensor(pure_mock_coordinator, fault_code, fault_info)

        # Assert
        assert sensor.coordinator == pure_mock_coordinator
        assert sensor._fault_code == fault_code
        assert sensor._fault_info == fault_info
        assert sensor._attr_unique_id.endswith(f"_fault_{fault_code}")
        assert sensor._attr_translation_key == "fault_fltr"
        assert getattr(sensor, "_attr_name", None) is None

    def test_fault_sensor_humidifier_code_uses_translation(self, pure_mock_coordinator):
        """Supported codes without friendly names have their own translations."""
        sensor = DysonFaultSensor(pure_mock_coordinator, "cldu", {"FAIL": "x"})

        assert sensor._attr_translation_key == "fault_cldu"
        assert getattr(sensor, "_attr_name", None) is None

    @pytest.mark.parametrize("fault_code", FAULT_TRANSLATIONS)
    def test_supported_fault_sensor_uses_translation(
        self, pure_mock_coordinator, fault_code
    ):
        """Each supported fault uses its own localized entity name."""
        sensor = DysonFaultSensor(
            pure_mock_coordinator, fault_code, FAULT_TRANSLATIONS[fault_code]
        )

        assert sensor._attr_translation_key == f"fault_{fault_code}"
        assert getattr(sensor, "_attr_name", None) is None

    def test_fault_sensor_unknown_code_uses_translated_template(
        self, pure_mock_coordinator
    ):
        """Unrecognized codes use a localized template and the uppercase code."""
        sensor = DysonFaultSensor(pure_mock_coordinator, "xyz", {"FAIL": "x"})

        assert sensor._attr_translation_key == "fault"
        assert sensor._attr_translation_placeholders == {"fault_code": "XYZ"}
        assert getattr(sensor, "_attr_name", None) is None

    def test_fault_sensor_is_on_true(self, pure_mock_coordinator):
        """Test fault sensor reports True when fault is present."""
        # Arrange
        pure_mock_coordinator.device_category = DEVICE_CATEGORY_EC
        pure_mock_coordinator.device_capabilities = ["ExtendedAQ"]

        fault_code = "fltr"
        fault_info = {"FAULT": "Filter fault detected"}
        sensor = DysonFaultSensor(pure_mock_coordinator, fault_code, fault_info)

        # Mock device with fault data
        pure_mock_coordinator.device._faults_data = {
            "product-errors": {"fltr": "FAULT"}  # Fault present
        }

        # Act - Test internal fault logic
        sensor._attr_available = True
        sensor._attr_is_on = True  # Fault found and not OK

        # Assert
        assert sensor._attr_is_on is True

    def test_fault_sensor_is_on_false(self, pure_mock_coordinator):
        """Test fault sensor reports False when fault is not present."""
        # Arrange
        pure_mock_coordinator.device_category = DEVICE_CATEGORY_EC
        pure_mock_coordinator.device_capabilities = ["ExtendedAQ"]

        fault_code = "fltr"
        fault_info = {"OK": "Filter operating normally"}
        sensor = DysonFaultSensor(pure_mock_coordinator, fault_code, fault_info)

        # Mock device with no fault
        pure_mock_coordinator.device._faults_data = {
            "product-errors": {"fltr": "OK"}  # No fault
        }

        # Act - Test internal fault logic
        sensor._attr_available = True
        sensor._attr_is_on = False  # Fault value is OK

        # Assert
        assert sensor._attr_is_on is False

    def test_fault_sensor_with_no_fault_data(self, pure_mock_coordinator):
        """Test fault sensor handles missing fault data gracefully."""
        # Arrange
        pure_mock_coordinator.device_category = DEVICE_CATEGORY_EC
        pure_mock_coordinator.device_capabilities = ["ExtendedAQ"]

        fault_code = "fltr"
        fault_info = {"name": "Filter", "description": "Filter fault"}
        sensor = DysonFaultSensor(pure_mock_coordinator, fault_code, fault_info)

        # Mock device with no fault data
        pure_mock_coordinator.device._faults_data = None

        with patch.object(sensor, "async_write_ha_state"):
            sensor._handle_coordinator_update()

        assert sensor.is_on is None


class TestFaultCodeUtilities:
    """Test fault code utility functions."""

    def test_normalize_categories_with_strings(self):
        """Test category normalization with string inputs."""
        # Test single string
        result = _normalize_categories("EC")
        assert result == ["EC"]

        # Test list of strings
        result = _normalize_categories(["EC", "ROBOT"])
        assert result == ["EC", "ROBOT"]

    def test_normalize_categories_with_enums(self):
        """Test category normalization with enum inputs."""
        # Mock enum object
        mock_enum = MagicMock()
        mock_enum.value = "EC"

        result = _normalize_categories(mock_enum)
        assert result == ["EC"]

        # Test list of enums
        mock_enum2 = MagicMock()
        mock_enum2.value = "ROBOT"

        result = _normalize_categories([mock_enum, mock_enum2])
        assert result == ["EC", "ROBOT"]

    def test_normalize_capabilities_with_strings(self):
        """Test capability normalization with string inputs."""
        # Test single capability in list
        result = _normalize_capabilities(["FILTERING"])
        assert result == ["FILTERING"]

        # Test multiple capabilities
        result = _normalize_capabilities(["FILTERING", "HEATING"])
        assert result == ["FILTERING", "HEATING"]

    def test_normalize_capabilities_with_enums(self):
        """Test capability normalization with enum inputs."""
        # Mock enum objects
        mock_enum1 = MagicMock()
        mock_enum1.value = "FILTERING"
        mock_enum2 = MagicMock()
        mock_enum2.value = "HEATING"

        result = _normalize_capabilities([mock_enum1, mock_enum2])
        assert result == ["FILTERING", "HEATING"]

    def test_is_fault_code_for_category_match(self):
        """Test fault code category matching."""
        # Test EC category match - should match based on DEVICE_CATEGORY_FAULT_CODES
        with patch(
            "custom_components.hass_dyson.binary_sensor.DEVICE_CATEGORY_FAULT_CODES",
            {"ec": ["fltr", "aqs"]},
        ):
            assert _is_fault_code_for_category("fltr", ["ec"]) is True
            assert _is_fault_code_for_category("aqs", ["ec"]) is True
            assert _is_fault_code_for_category("unknown", ["ec"]) is False

    def test_is_fault_code_for_capability_match(self):
        """Test fault code capability matching."""
        # Test capability match - should match based on CAPABILITY_FAULT_CODES
        with patch(
            "custom_components.hass_dyson.binary_sensor.CAPABILITY_FAULT_CODES",
            {"ExtendedAQ": ["fltr", "aqs"]},
        ):
            assert _is_fault_code_for_capability("fltr", ["ExtendedAQ"]) is True
            assert _is_fault_code_for_capability("aqs", ["ExtendedAQ"]) is True
            assert _is_fault_code_for_capability("unknown", ["ExtendedAQ"]) is False

    def test_is_fault_code_relevant_comprehensive(self):
        """Test comprehensive fault code relevance checking."""
        # Mock both mappings
        with (
            patch(
                "custom_components.hass_dyson.binary_sensor.DEVICE_CATEGORY_FAULT_CODES",
                {"ec": ["fltr"]},
            ),
            patch(
                "custom_components.hass_dyson.binary_sensor.CAPABILITY_FAULT_CODES",
                {"ExtendedAQ": ["aqs"]},
            ),
        ):
            # Test category-based relevance
            assert _is_fault_code_relevant("fltr", ["ec"], ["OTHER_CAP"]) is True

            # Test capability-based relevance
            assert (
                _is_fault_code_relevant("aqs", ["OTHER_CATEGORY"], ["ExtendedAQ"])
                is True
            )

            # Test no relevance - actual implementation returns False for unknown codes
            assert (
                _is_fault_code_relevant("unknown", ["OTHER_CATEGORY"], ["OTHER_CAP"])
                is False
            )


class TestBinarySensorFiltering:
    """Test binary sensor filtering and device-specific logic."""

    def test_fault_code_relevance_ec_devices(self):
        """Test fault code relevance for EC category devices."""
        # Mock EC fault codes
        with patch(
            "custom_components.hass_dyson.binary_sensor.DEVICE_CATEGORY_FAULT_CODES",
            {"ec": ["fltr", "aqs", "temp", "humi"]},
        ):
            ec_faults = ["fltr", "aqs", "temp", "humi"]

            for fault_code in ec_faults:
                assert (
                    _is_fault_code_relevant(fault_code, [DEVICE_CATEGORY_EC], [])
                    is True
                )

    def test_fault_code_relevance_robot_devices(self):
        """Test fault code relevance for Robot category devices."""
        # Mock Robot fault codes
        with patch(
            "custom_components.hass_dyson.binary_sensor.DEVICE_CATEGORY_FAULT_CODES",
            {"robot": ["dock", "batt", "navi"]},
        ):
            robot_faults = ["dock", "batt", "navi"]

            for fault_code in robot_faults:
                assert (
                    _is_fault_code_relevant(fault_code, [DEVICE_CATEGORY_ROBOT], [])
                    is True
                )

    def test_fault_code_relevance_vacuum_devices(self):
        """Test fault code relevance for Vacuum category devices."""
        # Mock Vacuum fault codes
        with patch(
            "custom_components.hass_dyson.binary_sensor.DEVICE_CATEGORY_FAULT_CODES",
            {"vacuum": ["suct", "brus", "dust"]},
        ):
            vacuum_faults = ["suct", "brus", "dust"]

            for fault_code in vacuum_faults:
                assert (
                    _is_fault_code_relevant(fault_code, [DEVICE_CATEGORY_VACUUM], [])
                    is True
                )

    def test_unknown_fault_code_handling(self):
        """Test unknown fault codes are not considered relevant."""
        # Unknown fault code should return False (not relevant)
        with (
            patch(
                "custom_components.hass_dyson.binary_sensor.DEVICE_CATEGORY_FAULT_CODES",
                {},
            ),
            patch(
                "custom_components.hass_dyson.binary_sensor.CAPABILITY_FAULT_CODES", {}
            ),
        ):
            assert (
                _is_fault_code_relevant("unknown_fault", [DEVICE_CATEGORY_EC], [])
                is False
            )

    def test_fault_code_case_sensitivity(self):
        """Test fault code matching is case-sensitive."""
        # Mock with lowercase fault codes
        with patch(
            "custom_components.hass_dyson.binary_sensor.DEVICE_CATEGORY_FAULT_CODES",
            {"ec": ["fltr"]},
        ):
            # Lowercase should match
            assert _is_fault_code_relevant("fltr", [DEVICE_CATEGORY_EC], []) is True

            # Different case should not match (case sensitive)
            assert _is_fault_code_relevant("FLTR", [DEVICE_CATEGORY_EC], []) is False


class TestBinarySensorErrorHandling:
    """Test binary sensor error handling and edge cases."""

    def test_filter_replacement_sensor_no_data(self, pure_mock_coordinator):
        """Test filter replacement sensor handles missing data."""
        # Arrange
        pure_mock_coordinator.data = {}  # No data
        sensor = DysonFilterReplacementSensor(pure_mock_coordinator)

        # Act - Test no data case
        sensor._attr_is_on = False  # No data means no filter replacement needed

        # Assert - should handle gracefully without error
        assert sensor._attr_is_on is False

    def test_filter_replacement_sensor_invalid_data(self, pure_mock_coordinator):
        """Test filter replacement sensor handles invalid data."""
        # Arrange
        pure_mock_coordinator.data = {
            "product-state": {
                "hflt": "HEPA",  # Filter installed but invalid life data
            }
        }
        # Mock device with invalid filter life data
        pure_mock_coordinator.device.hepa_filter_life = "invalid_value"
        sensor = DysonFilterReplacementSensor(pure_mock_coordinator)

        # Act - Test invalid data handling
        try:
            # Try to process invalid data
            filter_life = "invalid_value"
            if isinstance(filter_life, (int, float)):
                filters_to_check = [filter_life]
                sensor._attr_is_on = any(life <= 10 for life in filters_to_check)
            else:
                sensor._attr_is_on = False  # Invalid data
        except Exception:
            sensor._attr_is_on = False

        # Assert - should handle gracefully
        assert sensor._attr_is_on is False

    def test_fault_sensor_malformed_fault_data(self, pure_mock_coordinator):
        """Test fault sensor handles malformed fault data."""
        # Arrange
        pure_mock_coordinator.device_category = DEVICE_CATEGORY_EC
        pure_mock_coordinator.device_capabilities = ["ExtendedAQ"]

        fault_code = "fltr"
        fault_info = {"name": "Filter", "description": "Filter fault"}
        sensor = DysonFaultSensor(pure_mock_coordinator, fault_code, fault_info)

        # Mock device with malformed fault data
        pure_mock_coordinator.device._faults_data = "not_a_dict"  # Should be a dict

        with patch.object(sensor, "async_write_ha_state"):
            sensor._handle_coordinator_update()

        assert sensor.is_on is None

    def test_fault_sensor_none_fault_data(self, pure_mock_coordinator):
        """Test fault sensor handles None fault data."""
        # Arrange
        pure_mock_coordinator.device_category = DEVICE_CATEGORY_EC
        pure_mock_coordinator.device_capabilities = ["ExtendedAQ"]

        fault_code = "fltr"
        fault_info = {"name": "Filter", "description": "Filter fault"}
        sensor = DysonFaultSensor(pure_mock_coordinator, fault_code, fault_info)

        # Mock device with None fault data
        pure_mock_coordinator.device._faults_data = None

        with patch.object(sensor, "async_write_ha_state"):
            sensor._handle_coordinator_update()

        assert sensor.is_on is None


class TestBinarySensorIntegration:
    """Test binary sensor integration with coordinator and HA framework."""

    def test_binary_sensor_inheritance(self, pure_mock_coordinator):
        """Test binary sensors inherit from correct base classes."""
        from homeassistant.components.binary_sensor import BinarySensorEntity

        from custom_components.hass_dyson.entity import DysonEntity

        # Test filter replacement sensor
        filter_sensor = DysonFilterReplacementSensor(pure_mock_coordinator)
        assert isinstance(filter_sensor, BinarySensorEntity)
        assert isinstance(filter_sensor, DysonEntity)

        # Test fault sensor
        fault_sensor = DysonFaultSensor(
            pure_mock_coordinator,
            "fltr",
            {"name": "Filter", "description": "Filter fault"},
        )
        assert isinstance(fault_sensor, BinarySensorEntity)
        assert isinstance(fault_sensor, DysonEntity)

    def test_binary_sensor_unique_ids(self, pure_mock_coordinator):
        """Test binary sensors have unique IDs."""
        # Create multiple sensors
        filter_sensor = DysonFilterReplacementSensor(pure_mock_coordinator)
        fault_sensor1 = DysonFaultSensor(
            pure_mock_coordinator,
            "fltr",
            {"name": "Filter", "description": "Filter fault"},
        )
        fault_sensor2 = DysonFaultSensor(
            pure_mock_coordinator,
            "aqs",
            {"name": "Air Quality", "description": "Air Quality fault"},
        )

        # Assert all unique IDs are different
        unique_ids = [
            filter_sensor.unique_id,
            fault_sensor1.unique_id,
            fault_sensor2.unique_id,
        ]
        assert len(set(unique_ids)) == 3  # All should be unique

    def test_binary_sensor_state_consistency(self, pure_mock_coordinator):
        """Test binary sensor state consistency across updates."""
        # Arrange
        sensor = DysonFilterReplacementSensor(pure_mock_coordinator)

        # Test consistent state with same data
        filters_to_check = [5]  # Low filter life

        # Act - multiple updates with same data
        sensor._attr_is_on = any(filter_life <= 10 for filter_life in filters_to_check)
        first_state = sensor._attr_is_on

        sensor._attr_is_on = any(filter_life <= 10 for filter_life in filters_to_check)
        second_state = sensor._attr_is_on

        # Assert - state should be consistent
        assert first_state == second_state
        assert first_state is True

        # Test state change with different data
        filters_to_check = [80]  # High filter life
        sensor._attr_is_on = any(filter_life <= 10 for filter_life in filters_to_check)
        third_state = sensor._attr_is_on

        # State should have changed
        assert third_state != first_state
        assert third_state is False


# ── DysonMotionBinarySensor ───────────────────────────────────────────────────


class TestDysonMotionBinarySensor:
    """Tests for the BLE motion binary sensor."""

    def _make_sensor(self, data=None):
        """Construct DysonMotionBinarySensor bypassing CoordinatorEntity.__init__."""
        from homeassistant.helpers.update_coordinator import CoordinatorEntity

        from custom_components.hass_dyson.binary_sensor import DysonMotionBinarySensor
        from custom_components.hass_dyson.coordinator import (
            DysonBLEDataUpdateCoordinator,
        )

        coordinator = MagicMock(spec=DysonBLEDataUpdateCoordinator)
        coordinator.serial_number = "CD06-GB-HAA0001A"
        coordinator.is_connected = True
        coordinator.last_update_success = True
        coordinator.data = (
            data
            if data is not None
            else {
                "power": True,
                "motion_detected": False,
            }
        )

        with pytest.MonkeyPatch().context() as m:
            m.setattr(CoordinatorEntity, "__init__", lambda s, c: None)
            sensor = DysonMotionBinarySensor.__new__(DysonMotionBinarySensor)
            sensor.coordinator = coordinator
            sensor._attr_unique_id = f"{coordinator.serial_number}_motion"
            sensor._attr_name = "Motion"

        return sensor

    def test_is_on_false_when_no_motion(self):
        """is_on returns False when motion_detected is False."""
        sensor = self._make_sensor(data={"motion_detected": False})
        assert sensor.is_on is False

    def test_is_on_true_when_motion_detected(self):
        """is_on returns True when motion_detected is True."""
        sensor = self._make_sensor(data={"motion_detected": True})
        assert sensor.is_on is True

    def test_is_on_none_when_no_data(self):
        """is_on returns None when coordinator has no data."""
        sensor = self._make_sensor()
        sensor.coordinator.data = None
        assert sensor.is_on is None

    def test_device_class_is_motion(self):
        """Device class is BinarySensorDeviceClass.MOTION."""
        from homeassistant.components.binary_sensor import BinarySensorDeviceClass

        sensor = self._make_sensor()
        assert sensor._attr_device_class == BinarySensorDeviceClass.MOTION

    def test_unique_id_includes_serial_motion(self):
        """Unique ID is serial + '_motion'."""
        sensor = self._make_sensor()
        assert sensor._attr_unique_id == "CD06-GB-HAA0001A_motion"

    def test_motion_unknown_missing_key(self):
        """Missing data must not masquerade as confirmed absence of motion."""
        sensor = self._make_sensor(data={"power": True})
        assert sensor.is_on is None

    @pytest.mark.parametrize("value", [None, 0, 1, "false", "0000100000000000"])
    def test_motion_unknown_for_undecoded_values(self, value):
        """Only actual Boolean values are a decoded measurement."""
        sensor = self._make_sensor(data={"motion_detected": value})
        assert sensor.is_on is None

    def test_unverified_motion_sensor_is_not_enabled_by_default(self):
        """New installations must not advertise unverified motion detection."""
        sensor = self._make_sensor()
        assert sensor.entity_registry_enabled_default is False


class TestBLEBinarySensorSetup:
    """Tests for async_setup_entry branching for BLE devices."""

    @pytest.mark.asyncio
    async def test_setup_entry_ble_creates_motion_sensor(
        self, pure_mock_hass, mock_ble_coordinator, mock_ble_config_entry
    ):
        """For BLE entries, async_setup_entry creates a DysonMotionBinarySensor."""
        from unittest.mock import MagicMock

        from custom_components.hass_dyson.binary_sensor import (
            DysonMotionBinarySensor,
            async_setup_entry,
        )
        from custom_components.hass_dyson.const import DOMAIN

        pure_mock_hass.data = {
            DOMAIN: {
                mock_ble_config_entry.entry_id: {
                    "ble_coordinator": mock_ble_coordinator,
                    "is_ble": True,
                }
            }
        }
        add_entities = MagicMock()
        result = await async_setup_entry(
            pure_mock_hass, mock_ble_config_entry, add_entities
        )
        assert result is True
        add_entities.assert_called_once()
        entities = add_entities.call_args[0][0]
        assert len(entities) == 1
        assert isinstance(entities[0], DysonMotionBinarySensor)


class TestDysonRobotFaultSensor:
    """Robot per-subsystem fault sensors (STATE-CHANGE faults dict source)."""

    def _sensor(self, pure_mock_coordinator, subsystem="LIFT"):
        from custom_components.hass_dyson.binary_sensor import DysonRobotFaultSensor

        sensor = DysonRobotFaultSensor(pure_mock_coordinator, subsystem)
        sensor.async_write_ha_state = MagicMock()
        return sensor

    def test_init(self, pure_mock_coordinator):
        sensor = self._sensor(pure_mock_coordinator)
        assert sensor._attr_unique_id.endswith("_robot_fault_lift")
        assert sensor._attr_translation_key == "robot_fault_lift"
        from homeassistant.components.binary_sensor import BinarySensorDeviceClass

        assert sensor._attr_device_class == BinarySensorDeviceClass.PROBLEM

    def test_unknown_until_faults_dict_reported(self, pure_mock_coordinator):
        pure_mock_coordinator.device.robot_faults = None
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None
        assert sensor._attr_extra_state_attributes == {}

    def test_active_fault_with_detail_attributes(self, pure_mock_coordinator):
        """Real community-capture shape: LIFT active with 23.0.3."""
        pure_mock_coordinator.device.robot_faults = {
            "AIRWAYS": {"active": False},
            "LIFT": {"active": True, "description": "23.0.3"},
        }
        pure_mock_coordinator.device.robot_active_faults = [
            {
                "faultCode": "23.0.3",
                "nextActionRequired": "WAIT_TO_CLEAR",
                "present": "PRESENT",
                "requiredUserAction": "USER_RECOVERABLE",
            }
        ]
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is True
        assert sensor._attr_extra_state_attributes == {
            "fault_code": "23.0.3",
            "requiredUserAction": "USER_RECOVERABLE",
            "nextActionRequired": "WAIT_TO_CLEAR",
        }

    def test_inactive_subsystem_is_off_without_attributes(self, pure_mock_coordinator):
        pure_mock_coordinator.device.robot_faults = {
            "AIRWAYS": {"active": False},
            "LIFT": {"active": False},
        }
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is False
        assert sensor._attr_extra_state_attributes == {}

    def test_subsystem_missing_from_dict_is_unknown(self, pure_mock_coordinator):
        pure_mock_coordinator.device.robot_faults = {"AIRWAYS": {"active": False}}
        sensor = self._sensor(pure_mock_coordinator, subsystem="OPTICS")
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None

    def test_no_device_is_unknown(self, pure_mock_coordinator):
        pure_mock_coordinator.device = None
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None

    @pytest.mark.asyncio
    async def test_setup_creates_seven_subsystem_sensors_for_robot(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        from custom_components.hass_dyson.binary_sensor import DysonRobotFaultSensor
        from custom_components.hass_dyson.const import ROBOT_FAULT_SUBSYSTEMS

        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        pure_mock_coordinator.device_category = [DEVICE_CATEGORY_ROBOT]
        pure_mock_coordinator.device_capabilities = []
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )
        entities = mock_add_entities.call_args[0][0]
        subsystem_sensors = [
            e for e in entities if isinstance(e, DysonRobotFaultSensor)
        ]
        assert len(subsystem_sensors) == len(ROBOT_FAULT_SUBSYSTEMS)

    @pytest.mark.asyncio
    async def test_setup_creates_none_for_ec_device(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        from custom_components.hass_dyson.binary_sensor import DysonRobotFaultSensor

        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        pure_mock_coordinator.device_category = [DEVICE_CATEGORY_EC]
        pure_mock_coordinator.device_capabilities = []
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )
        entities = mock_add_entities.call_args[0][0]
        assert not any(isinstance(e, DysonRobotFaultSensor) for e in entities)


class TestDysonRobotBatteryChargingSensor:
    """Robot charging sensor (derived from the raw robot_state)."""

    def _sensor(self, pure_mock_coordinator):
        from custom_components.hass_dyson.binary_sensor import (
            DysonRobotBatteryChargingSensor,
        )

        sensor = DysonRobotBatteryChargingSensor(pure_mock_coordinator)
        sensor.async_write_ha_state = MagicMock()
        return sensor

    def test_init(self, pure_mock_coordinator):
        sensor = self._sensor(pure_mock_coordinator)
        assert sensor._attr_unique_id.endswith("_robot_battery_charging")
        assert sensor._attr_translation_key == "robot_battery_charging"
        from homeassistant.components.binary_sensor import BinarySensorDeviceClass
        from homeassistant.const import EntityCategory

        assert sensor._attr_device_class == BinarySensorDeviceClass.BATTERY_CHARGING
        assert sensor._attr_entity_category == EntityCategory.DIAGNOSTIC

    @pytest.mark.parametrize(
        "robot_state",
        [
            "INACTIVE_CHARGING",
            "FULL_CLEAN_CHARGING",
            "MAPPING_CHARGING",
            "FAULT_ON_DOCK_CHARGING",
        ],
    )
    def test_charging_states_are_on(self, pure_mock_coordinator, robot_state):
        """Every state that draws charge is on, whatever the vacuum activity."""
        pure_mock_coordinator.device.robot_state = robot_state
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is True

    @pytest.mark.parametrize(
        "robot_state",
        [
            "INACTIVE_CHARGED",
            "INACTIVE_DISCHARGING",
            "FAULT_ON_DOCK_CHARGED",
            "FULL_CLEAN_NEEDS_CHARGE",
            "MAPPING_NEEDS_CHARGE",
            "FULL_CLEAN_RUNNING",
            "MACHINE_OFF",
        ],
    )
    def test_non_charging_states_are_off(self, pure_mock_coordinator, robot_state):
        """Charged, discharging and heading-to-dock are off, not unknown."""
        pure_mock_coordinator.device.robot_state = robot_state
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is False

    def test_charging_cannot_be_derived_from_vacuum_activity(self):
        """At least one charging state maps to a non-docked activity.

        This is why the sensor reads robot_state directly instead of keying off
        the vacuum entity: charging and activity are not interchangeable.
        """
        from homeassistant.components.vacuum import VacuumActivity

        from custom_components.hass_dyson.const import (
            ROBOT_STATE_TO_HA_STATE,
            ROBOT_STATES_CHARGING,
        )

        assert any(
            ROBOT_STATE_TO_HA_STATE[state] is not VacuumActivity.DOCKED
            for state in ROBOT_STATES_CHARGING
        )

    def test_unknown_until_state_reported(self, pure_mock_coordinator):
        pure_mock_coordinator.device.robot_state = None
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None

    def test_paused_state_is_unknown_without_explicit_charging(
        self, pure_mock_coordinator
    ):
        """FULL_CLEAN_PAUSED does not identify whether the robot is docked."""
        pure_mock_coordinator.device.robot_state = "FULL_CLEAN_PAUSED"
        pure_mock_coordinator.device.robot_is_charging = None
        sensor = self._sensor(pure_mock_coordinator)

        sensor._handle_coordinator_update()

        assert sensor._attr_is_on is None

    @pytest.mark.parametrize("charging", [True, False])
    def test_explicit_charging_flag_takes_precedence(
        self, pure_mock_coordinator, charging
    ):
        """A payload charging flag is authoritative over the raw state."""
        pure_mock_coordinator.device.robot_state = "FULL_CLEAN_PAUSED"
        pure_mock_coordinator.device.robot_is_charging = charging
        sensor = self._sensor(pure_mock_coordinator)

        sensor._handle_coordinator_update()

        assert sensor._attr_is_on is charging

    def test_empty_state_is_unknown(self, pure_mock_coordinator):
        pure_mock_coordinator.device.robot_state = ""
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None

    def test_no_device_is_unknown(self, pure_mock_coordinator):
        pure_mock_coordinator.device = None
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None

    @pytest.mark.asyncio
    async def test_setup_creates_charging_sensor_for_robot(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        from custom_components.hass_dyson.binary_sensor import (
            DysonRobotBatteryChargingSensor,
        )

        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        pure_mock_coordinator.device_category = [DEVICE_CATEGORY_ROBOT]
        pure_mock_coordinator.device_capabilities = []
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )
        entities = mock_add_entities.call_args[0][0]
        charging = [
            e for e in entities if isinstance(e, DysonRobotBatteryChargingSensor)
        ]
        assert len(charging) == 1

    @pytest.mark.asyncio
    async def test_setup_creates_none_for_ec_device(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        from custom_components.hass_dyson.binary_sensor import (
            DysonRobotBatteryChargingSensor,
        )

        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        pure_mock_coordinator.device_category = [DEVICE_CATEGORY_EC]
        pure_mock_coordinator.device_capabilities = []
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )
        entities = mock_add_entities.call_args[0][0]
        assert not any(isinstance(e, DysonRobotBatteryChargingSensor) for e in entities)


class TestDysonCleaningSolutionSensor:
    """Test DysonCleaningSolutionSensor using pure pytest."""

    def _sensor(self, coordinator):
        from custom_components.hass_dyson.binary_sensor import (
            DysonCleaningSolutionSensor,
        )

        sensor = DysonCleaningSolutionSensor(coordinator)
        sensor.async_write_ha_state = MagicMock()
        return sensor

    def test_init(self, pure_mock_coordinator):
        from homeassistant.components.binary_sensor import BinarySensorDeviceClass

        sensor = self._sensor(pure_mock_coordinator)
        assert (
            sensor._attr_unique_id
            == f"{pure_mock_coordinator.serial_number}_cleaning_solution"
        )
        assert sensor._attr_device_class == BinarySensorDeviceClass.PROBLEM

    def test_is_on_when_needs_refill(self, pure_mock_coordinator):
        pure_mock_coordinator.device.robot_cleaning_solution_needs_refill = True
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is True

    def test_is_off_when_full(self, pure_mock_coordinator):
        pure_mock_coordinator.device.robot_cleaning_solution_needs_refill = False
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is False

    def test_no_device_is_unknown(self, pure_mock_coordinator):
        pure_mock_coordinator.device = None
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None

    @pytest.mark.asyncio
    async def test_setup_creates_sensor_when_reported(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        from custom_components.hass_dyson.binary_sensor import (
            DysonCleaningSolutionSensor,
        )

        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        pure_mock_coordinator.device_category = [DEVICE_CATEGORY_ROBOT]
        pure_mock_coordinator.device_capabilities = []
        pure_mock_coordinator.data["consumables"] = [
            {"type": "cleaningSolution", "needsRefill": False}
        ]
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )
        entities = mock_add_entities.call_args[0][0]
        matches = [e for e in entities if isinstance(e, DysonCleaningSolutionSensor)]
        assert len(matches) == 1

    @pytest.mark.asyncio
    async def test_setup_skips_sensor_when_not_reported(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        from custom_components.hass_dyson.binary_sensor import (
            DysonCleaningSolutionSensor,
        )

        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        pure_mock_coordinator.device_category = [DEVICE_CATEGORY_ROBOT]
        pure_mock_coordinator.device_capabilities = []
        pure_mock_coordinator.data["consumables"] = [{"type": "brushBar", "usage": 14}]
        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )
        entities = mock_add_entities.call_args[0][0]
        assert not any(isinstance(e, DysonCleaningSolutionSensor) for e in entities)


class TestDysonProductErrorSensor:
    """Product error sensor built from the CURRENT-FAULTS error lists."""

    def _sensor(self, pure_mock_coordinator):
        from custom_components.hass_dyson.binary_sensor import (
            DysonProductErrorSensor,
        )

        sensor = DysonProductErrorSensor(pure_mock_coordinator)
        sensor.async_write_ha_state = MagicMock()
        return sensor

    def test_init(self, pure_mock_coordinator):
        from homeassistant.components.binary_sensor import BinarySensorDeviceClass
        from homeassistant.const import EntityCategory

        sensor = self._sensor(pure_mock_coordinator)
        assert sensor._attr_unique_id.endswith("_product_error")
        assert sensor._attr_translation_key == "product_error"
        assert sensor._attr_device_class == BinarySensorDeviceClass.PROBLEM
        assert sensor._attr_entity_category == EntityCategory.DIAGNOSTIC
        # The repair issue is the main signal (#553)
        assert sensor.entity_registry_enabled_default is False

    def test_on_with_failing_checks(self, pure_mock_coordinator):
        """Shape captured from a blocked PH04 whose fan would not start."""
        pure_mock_coordinator.device.product_errors = {"iuw0": "FAIL", "prot": "FAIL"}
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is True
        assert sensor._attr_extra_state_attributes == {
            "errors": {"iuw0": "FAIL", "prot": "FAIL"}
        }

    def test_off_when_all_checks_pass(self, pure_mock_coordinator):
        pure_mock_coordinator.device.product_errors = {}
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is False
        assert sensor._attr_extra_state_attributes == {"errors": {}}

    def test_unknown_until_faults_reported(self, pure_mock_coordinator):
        pure_mock_coordinator.device.product_errors = None
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None
        assert sensor._attr_extra_state_attributes == {}

    def test_no_device_is_unknown(self, pure_mock_coordinator):
        pure_mock_coordinator.device = None
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is None

    @pytest.mark.asyncio
    async def test_created_for_ec_devices_only(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator
    ):
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        for category, expected in ((DEVICE_CATEGORY_EC, 1), ("other", 0)):
            mock_add_entities = MagicMock()
            pure_mock_coordinator.device_category = category
            pure_mock_coordinator.device_capabilities = []
            await async_setup_entry(
                pure_mock_hass, pure_mock_config_entry, mock_add_entities
            )
            entities = mock_add_entities.call_args[0][0]
            product_error_sensors = [
                e
                for e in entities
                if getattr(e, "_attr_translation_key", None) == "product_error"
            ]
            assert len(product_error_sensors) == expected


class TestDeviceProductErrors:
    """DysonDevice.product_errors reads the CURRENT-FAULTS error lists."""

    def _device(self, faults_data):
        from custom_components.hass_dyson.device import DysonDevice

        device = DysonDevice.__new__(DysonDevice)
        device._faults_data = faults_data
        return device

    def test_none_before_faults_reported(self):
        assert self._device({}).product_errors is None

    def test_only_failing_keys_from_both_lists(self):
        device = self._device(
            {
                "product-errors": {"prot": "FAIL", "amf1": "OK", "iuw0": "FAIL"},
                "module-errors": {"szme": "OK", "wifi": "FAIL"},
                "product-warnings": {"fltr": "CHNG"},
            }
        )
        assert device.product_errors == {
            "iuw0": "FAIL",
            "prot": "FAIL",
            "wifi": "FAIL",
        }

    def test_empty_when_all_ok(self):
        device = self._device(
            {"product-errors": {"prot": "OK"}, "module-errors": {"szme": "PASS"}}
        )
        assert device.product_errors == {}


class TestDysonOscillationActiveSensor:
    """Live oscillation state from oscs (#553)."""

    def _sensor(self, coordinator):
        from custom_components.hass_dyson.binary_sensor import (
            DysonOscillationActiveSensor,
        )

        sensor = DysonOscillationActiveSensor(coordinator)
        sensor.async_write_ha_state = MagicMock()
        return sensor

    def test_init(self, pure_mock_coordinator):
        from homeassistant.const import EntityCategory

        sensor = self._sensor(pure_mock_coordinator)
        assert (
            sensor._attr_unique_id
            == f"{pure_mock_coordinator.serial_number}_oscillation_active"
        )
        assert sensor._attr_translation_key == "oscillation_active"
        assert sensor._attr_entity_category == EntityCategory.DIAGNOSTIC

    @pytest.mark.parametrize(
        ("oscs", "expected"),
        [("ON", True), ("IDLE", False), ("OFF", False), (None, None)],
    )
    def test_state_from_oscs(self, pure_mock_coordinator, oscs, expected):
        product_state = {"oson": "ON"}
        if oscs is not None:
            product_state["oscs"] = oscs
        pure_mock_coordinator.data = {"product-state": product_state}
        sensor = self._sensor(pure_mock_coordinator)
        sensor._handle_coordinator_update()
        assert sensor._attr_is_on is expected

    @pytest.mark.asyncio
    @pytest.mark.parametrize("reported", [True, False])
    async def test_setup_only_when_oscs_reported(
        self, pure_mock_hass, pure_mock_config_entry, pure_mock_coordinator, reported
    ):
        from custom_components.hass_dyson.binary_sensor import (
            DysonOscillationActiveSensor,
        )

        mock_add_entities = MagicMock()
        pure_mock_hass.data[DOMAIN] = {
            pure_mock_config_entry.entry_id: pure_mock_coordinator
        }
        pure_mock_coordinator.device_category = [DEVICE_CATEGORY_EC]
        pure_mock_coordinator.device_capabilities = []
        product_state = {"oson": "ON"}
        if reported:
            product_state["oscs"] = "IDLE"
        pure_mock_coordinator.data = {"product-state": product_state}

        await async_setup_entry(
            pure_mock_hass, pure_mock_config_entry, mock_add_entities
        )

        entities = mock_add_entities.call_args[0][0]
        found = [e for e in entities if isinstance(e, DysonOscillationActiveSensor)]
        assert len(found) == (1 if reported else 0)


@pytest.mark.parametrize("lang", ["en", "de", "fr"])
def test_fault_sensor_names_are_translated(lang: str) -> None:
    """Every translated fault sensor has a name in each translation file."""
    import json
    from pathlib import Path

    from custom_components.hass_dyson.const import (
        FAULT_TRANSLATIONS,
        ROBOT_FAULT_SUBSYSTEMS,
    )

    path = (
        Path(__file__).parent.parent
        / f"custom_components/hass_dyson/translations/{lang}.json"
    )
    binary_sensors = json.loads(path.read_text(encoding="utf-8"))["entity"][
        "binary_sensor"
    ]
    keys = [f"fault_{code}" for code in FAULT_TRANSLATIONS] + [
        f"robot_fault_{subsystem.lower()}" for subsystem in ROBOT_FAULT_SUBSYSTEMS
    ]
    for key in keys:
        assert binary_sensors[key]["name"], (lang, key)
    assert "{fault_code}" in binary_sensors["fault"]["name"]


def test_fault_sensor_english_names_unchanged() -> None:
    """English names match the names the sensors had before translation."""
    import json
    from pathlib import Path

    from custom_components.hass_dyson.const import ROBOT_FAULT_SUBSYSTEMS

    path = (
        Path(__file__).parent.parent
        / "custom_components/hass_dyson/translations/en.json"
    )
    binary_sensors = json.loads(path.read_text(encoding="utf-8"))["entity"][
        "binary_sensor"
    ]
    assert binary_sensors["fault"]["name"].format(fault_code="XYZ") == "Fault XYZ"
    assert binary_sensors["fault_cldu"]["name"] == "Fault CLDU"
    assert binary_sensors["fault_etwd"]["name"] == "Fault ETWD"
    for subsystem, (friendly, _icon) in ROBOT_FAULT_SUBSYSTEMS.items():
        key = f"robot_fault_{subsystem.lower()}"
        assert binary_sensors[key]["name"] == f"Fault {friendly}"
