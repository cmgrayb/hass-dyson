"""Tests for the climate platform."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant

from custom_components.hass_dyson.climate import DysonClimateEntity, async_setup_entry


@pytest.fixture
def mock_coordinator():
    """Create a mock coordinator."""
    coordinator = MagicMock()
    coordinator.hass.config.units.temperature_unit = UnitOfTemperature.CELSIUS
    coordinator.serial_number = "TEST-SERIAL-123"
    coordinator.device_name = "Test Device"
    coordinator.device = MagicMock()
    coordinator.device.get_state_value = MagicMock(return_value="OFF")
    coordinator.device.set_target_temperature = AsyncMock()
    coordinator.device_capabilities = ["Heating"]
    coordinator.data = {"product-state": {}, "environmental-data": {}}
    coordinator.async_send_command = AsyncMock()
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


@pytest.fixture
def mock_hass():
    """Create a mock HomeAssistant instance."""
    hass = MagicMock(spec=HomeAssistant)
    with patch("custom_components.hass_dyson.climate.async_watch_temperature_unit"):
        yield hass


@pytest.fixture
def mock_config_entry():
    """Create a mock config entry."""
    config_entry = MagicMock(spec=ConfigEntry)
    config_entry.entry_id = "test_entry_id"
    return config_entry


class TestClimatePlatformSetup:
    """Test climate platform setup."""

    @pytest.mark.asyncio
    async def test_async_setup_entry_with_heating_capability(
        self, mock_hass, mock_config_entry, mock_coordinator
    ):
        """Test platform setup when device has heating capability."""
        # Arrange
        async_add_entities = MagicMock()
        mock_coordinator.device_capabilities = ["Heating"]

        mock_hass.data = {"hass_dyson": {mock_config_entry.entry_id: mock_coordinator}}

        # Act
        await async_setup_entry(mock_hass, mock_config_entry, async_add_entities)

        # Assert
        async_add_entities.assert_called_once()
        call_args = async_add_entities.call_args[0][0]
        assert len(call_args) == 1
        assert isinstance(call_args[0], DysonClimateEntity)

    @pytest.mark.asyncio
    async def test_async_setup_entry_with_humidifier_capability(
        self, mock_hass, mock_config_entry, mock_coordinator
    ):
        """Test platform setup when device has humidifier capability."""
        # Arrange
        async_add_entities = MagicMock()
        mock_coordinator.device_capabilities = ["Humidifier"]

        mock_hass.data = {"hass_dyson": {mock_config_entry.entry_id: mock_coordinator}}

        # Act
        await async_setup_entry(mock_hass, mock_config_entry, async_add_entities)

        # Assert
        async_add_entities.assert_called_once()
        call_args = async_add_entities.call_args[0][0]
        assert len(call_args) == 1
        assert isinstance(call_args[0], DysonClimateEntity)

    @pytest.mark.asyncio
    async def test_async_setup_entry_with_both_heating_and_humidifier(
        self, mock_hass, mock_config_entry, mock_coordinator
    ):
        """Test platform setup when device has both heating and humidifier capabilities."""
        # Arrange
        async_add_entities = MagicMock()
        mock_coordinator.device_capabilities = ["Heating", "Humidifier"]

        mock_hass.data = {"hass_dyson": {mock_config_entry.entry_id: mock_coordinator}}

        # Act
        await async_setup_entry(mock_hass, mock_config_entry, async_add_entities)

        # Assert
        async_add_entities.assert_called_once()
        call_args = async_add_entities.call_args[0][0]
        assert len(call_args) == 1
        assert isinstance(call_args[0], DysonClimateEntity)

    @pytest.mark.asyncio
    async def test_async_setup_entry_without_heating_or_humidifier_capability(
        self, mock_hass, mock_config_entry, mock_coordinator
    ):
        """Test platform setup when device lacks both heating and humidifier capabilities."""
        # Arrange
        async_add_entities = MagicMock()
        mock_coordinator.device_capabilities = [
            "Fan"
        ]  # No heating or humidifier capability

        mock_hass.data = {"hass_dyson": {mock_config_entry.entry_id: mock_coordinator}}

        # Act
        await async_setup_entry(mock_hass, mock_config_entry, async_add_entities)

        # Assert
        async_add_entities.assert_called_once()
        call_args = async_add_entities.call_args[0][0]
        assert len(call_args) == 0  # No entities added


class TestDysonClimateEntity:
    """Test DysonClimateEntity class."""

    def test_init_sets_attributes_correctly_heating_only(self, mock_coordinator):
        """Test that __init__ sets all attributes correctly for heating-only device."""
        # Act
        entity = DysonClimateEntity(mock_coordinator)

        # Assert
        assert entity.coordinator == mock_coordinator
        assert entity._attr_unique_id == "TEST-SERIAL-123_climate"
        assert entity._attr_name is None  # Uses device name from device_info
        assert entity._attr_icon == "mdi:thermostat"

        # Climate features (heating only)
        expected_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        assert entity._attr_supported_features == expected_features

        # Temperature settings
        assert entity._attr_native_temperature_unit == UnitOfTemperature.CELSIUS
        assert entity._attr_min_temp == 1
        assert entity._attr_max_temp == 37
        assert entity._attr_target_temperature_step == 1

        # HVAC modes (heating device)
        expected_hvac_modes = [
            HVACMode.OFF,
            HVACMode.FAN_ONLY,
            HVACMode.HEAT,
        ]
        assert entity._attr_hvac_modes == expected_hvac_modes

    def test_init_sets_attributes_correctly_humidifier_only(self, mock_coordinator):
        """Test that __init__ sets all attributes correctly for humidifier-only device."""
        # Arrange
        mock_coordinator.device_capabilities = ["Humidifier"]

        # Act
        entity = DysonClimateEntity(mock_coordinator)

        # Assert
        assert entity.coordinator == mock_coordinator
        assert entity._attr_unique_id == "TEST-SERIAL-123_climate"

        # Climate features (humidifier only)
        expected_features = (
            ClimateEntityFeature.TARGET_HUMIDITY
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        assert entity._attr_supported_features == expected_features

        # Humidity settings
        assert entity._attr_min_humidity == 30
        assert entity._attr_max_humidity == 50
        assert entity._attr_target_humidity_step == 1

        # HVAC modes (humidifier device)
        expected_hvac_modes = [HVACMode.OFF, HVACMode.FAN_ONLY]
        assert entity._attr_hvac_modes == expected_hvac_modes

    def test_init_sets_attributes_correctly_both_capabilities(self, mock_coordinator):
        """Test that __init__ sets all attributes correctly for device with both heating and humidifier."""
        # Arrange
        mock_coordinator.device_capabilities = ["Heating", "Humidifier"]

        # Act
        entity = DysonClimateEntity(mock_coordinator)

        # Assert
        # Climate features (both capabilities)
        expected_features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.TARGET_HUMIDITY
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        assert entity._attr_supported_features == expected_features

        # HVAC modes (both capabilities)
        expected_hvac_modes = [HVACMode.OFF, HVACMode.FAN_ONLY, HVACMode.HEAT]
        assert entity._attr_hvac_modes == expected_hvac_modes

    def test_handle_coordinator_update_with_device(self, mock_coordinator):
        """Test coordinator update handling when device is available."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)

        # Set environmental data for current temperature
        mock_coordinator.data = {
            "product-state": {},
            "environmental-data": {"tact": "2730"},  # 0°C in 0.1K (273.0K)
        }

        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "hmax": "2930",  # 20°C in 0.1K (293.0K)
                "fpwr": "ON",
                "hmod": "HEAT",
                "fnst": "FAN",
                "auto": "OFF",
                "fnsp": "0005",
            }.get(key, default)
        )

        # Act
        with patch.object(entity, "async_write_ha_state"):
            entity._handle_coordinator_update()

        # Assert
        assert entity._attr_native_current_temperature is not None
        assert entity._attr_native_target_temperature is not None
        assert (
            abs(entity._attr_native_current_temperature - 0.0) < 0.2
        )  # Allow for floating point precision
        assert abs(entity._attr_native_target_temperature - 19.85) < 0.2

    def test_handle_coordinator_update_with_humidifier_data(self, mock_coordinator):
        """Test coordinator update handling for humidifier device."""
        # Arrange
        mock_coordinator.device_capabilities = ["Humidifier"]
        mock_coordinator.data["environmental-data"] = {"hact": "0045"}
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "humt": "0040",  # 40% target humidity
                "fpwr": "ON",
                "hume": "HUMD",
                "haut": "OFF",
            }.get(key, default)
        )

        # Act
        with patch.object(entity, "async_write_ha_state"):
            entity._handle_coordinator_update()

        # Assert
        assert entity._attr_current_humidity == 45
        assert entity._attr_target_humidity == 40

    def test_current_humidity_comes_from_environmental_data(self, mock_coordinator):
        """The device reports the humidity as hact, not in the product state."""
        mock_coordinator.device_capabilities = ["Humidifier"]
        mock_coordinator.data = {
            "product-state": {"hume": "HUMD", "haut": "OFF", "humt": "0050"},
            "environmental-data": {"hact": "0055"},
        }
        mock_coordinator.device.get_state_value.side_effect = (
            lambda data, key, default: str(data.get(key, default))
        )
        entity = DysonClimateEntity(mock_coordinator)

        with patch.object(entity, "async_write_ha_state"):
            entity._handle_coordinator_update()

        assert entity._attr_current_humidity == 55
        assert entity.extra_state_attributes["current_humidity_raw"] == "0055"

    def test_target_humidity_follows_rect_in_auto_mode(self, mock_coordinator):
        """In auto mode the climate entity shows rect, like the humidifier (#553)."""
        mock_coordinator.device_capabilities = ["Humidifier"]
        state = {
            "humt": "0050",
            "rect": "0035",
            "hume": "HUMD",
            "haut": "ON",
        }
        mock_coordinator.data = {"product-state": state, "environmental-data": {}}
        mock_coordinator.device.get_state_value.side_effect = (
            lambda data, key, default: str(data.get(key, default))
        )
        entity = DysonClimateEntity(mock_coordinator)

        with patch.object(entity, "async_write_ha_state"):
            entity._handle_coordinator_update()
        assert entity._attr_target_humidity == 35

        state["haut"] = "OFF"
        with patch.object(entity, "async_write_ha_state"):
            entity._handle_coordinator_update()
        assert entity._attr_target_humidity == 50

    def test_update_humidity_with_invalid_data(self, mock_coordinator):
        """Test humidity update with invalid sensor data."""
        # Arrange
        mock_coordinator.device_capabilities = ["Humidifier"]
        mock_coordinator.data["environmental-data"] = {"hact": "OFF"}
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "humt": "invalid",  # Invalid target humidity
            }.get(key, default)
        )

        # Act
        with patch.object(entity, "async_write_ha_state"):
            entity._handle_coordinator_update()

        # Assert
        assert entity._attr_current_humidity is None
        assert entity._attr_target_humidity == 40  # Default fallback

    def test_hvac_mode_humidifier_enabled(self, mock_coordinator):
        """Test HVAC mode detection when humidifier is enabled."""
        # Arrange
        mock_coordinator.device_capabilities = ["Humidifier"]
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "fpwr": "ON",
                "hume": "HUMD",
                "haut": "OFF",
            }.get(key, default)
        )

        # Act
        entity._update_hvac_mode({"product-state": {}})

        # Assert
        assert entity._attr_hvac_mode == HVACMode.FAN_ONLY

    def test_hvac_mode_humidifier_auto(self, mock_coordinator):
        """Test HVAC mode detection when humidifier auto is enabled."""
        # Arrange
        mock_coordinator.device_capabilities = ["Humidifier"]
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "fpwr": "ON",
                "hume": "OFF",
                "haut": "ON",
            }.get(key, default)
        )

        # Act
        entity._update_hvac_mode({"product-state": {}})

        # Assert
        assert entity._attr_hvac_mode == HVACMode.FAN_ONLY

    def test_handle_coordinator_update_no_device(self, mock_coordinator):
        """Test coordinator update handling when device is not available."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device = None

        # Act
        entity._handle_coordinator_update()

        # Assert - should not crash and should not update attributes
        # No assertions needed as we're testing it doesn't crash

    def test_update_temperatures_valid_values(self, mock_coordinator):
        """Test temperature update with valid device values."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        device_data = {"product-state": {}}

        # Set environmental data for current temperature (like temperature sensor)
        mock_coordinator.data = {
            "product-state": {},
            "environmental-data": {"tact": "2980"},  # 25°C in 0.1K (298.0K)
        }

        # Set target temperature from product state
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "hmax": "3000",  # 300.0K, snapped to the 1 degree step -> 27°C
            }.get(key, default)
        )

        # Act
        entity._update_temperatures(device_data)

        # Assert
        assert entity._attr_native_current_temperature is not None
        assert entity._attr_native_target_temperature is not None
        # 298.0K = 24.85°C, rounded to 1 decimal = 24.9°C
        assert entity._attr_native_current_temperature == 24.9
        assert entity._attr_native_target_temperature == 27.0

    def test_update_temperatures_invalid_values(self, mock_coordinator):
        """Test temperature update with invalid device values."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        device_data = {"product-state": {}}

        # Set invalid environmental data for current temperature
        mock_coordinator.data = {
            "product-state": {},
            "environmental-data": {"tact": "invalid"},
        }

        # Set invalid target temperature from product state
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "hmax": "also_invalid",
            }.get(key, default)
        )

        # Act
        entity._update_temperatures(device_data)

        # Assert
        assert entity._attr_native_current_temperature is None
        assert entity._attr_native_target_temperature == 20  # Default value

    def test_update_hvac_mode_off(self, mock_coordinator):
        """Test HVAC mode update when device is off."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        device_data = {"product-state": {}}
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "fpwr": "OFF",
                "hmod": "OFF",
            }.get(key, default)
        )
        # Mock the fan_power property to return False for OFF state
        mock_coordinator.device.fan_power = False

        # Act
        entity._update_hvac_mode(device_data)

        # Assert
        assert entity._attr_hvac_mode == HVACMode.OFF

    def test_update_hvac_mode_heat(self, mock_coordinator):
        """Test HVAC mode update when heating is on."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        device_data = {"product-state": {}}
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "fpwr": "ON",
                "hmod": "HEAT",
            }.get(key, default)
        )

        # Act
        entity._update_hvac_mode(device_data)

        # Assert
        assert entity._attr_hvac_mode == HVACMode.HEAT

    def test_update_hvac_mode_cool(self, mock_coordinator):
        """Test HVAC mode update when cooling is on."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        device_data = {"product-state": {}}
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "fpwr": "ON",
                "hmod": "OFF",
            }.get(key, default)
        )

        # Act
        entity._update_hvac_mode(device_data)

        # Assert
        assert entity._attr_hvac_mode == HVACMode.FAN_ONLY

    def test_update_hvac_action_heating(self, mock_coordinator):
        """Test HVAC action update when device is actively heating."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity._attr_hvac_mode = HVACMode.HEAT  # Set heating mode
        device_data = {"product-state": {}}
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "hsta": "HEAT",
                "fpwr": "ON",
            }.get(key, default)
        )

        # Act
        entity._update_hvac_action(device_data)

        # Assert
        from homeassistant.components.climate.const import HVACAction

        assert entity._attr_hvac_action == HVACAction.HEATING

    def test_update_hvac_action_idle(self, mock_coordinator):
        """Test HVAC action update when device is idle (heating mode on but not heating)."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity._attr_hvac_mode = HVACMode.HEAT  # Set heating mode
        device_data = {"product-state": {}}
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "hsta": "OFF",
                "fpwr": "ON",
            }.get(key, default)
        )

        # Act
        entity._update_hvac_action(device_data)

        # Assert
        from homeassistant.components.climate.const import HVACAction

        assert entity._attr_hvac_action == HVACAction.IDLE

    def test_update_hvac_action_fan_only(self, mock_coordinator):
        """Test HVAC action update when device is in fan-only mode."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity._attr_hvac_mode = HVACMode.FAN_ONLY  # Set fan-only mode
        device_data = {"product-state": {}}
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "hsta": "OFF",
                "fpwr": "ON",
            }.get(key, default)
        )

        # Act
        entity._update_hvac_action(device_data)

        # Assert
        from homeassistant.components.climate.const import HVACAction

        assert entity._attr_hvac_action == HVACAction.FAN

    def test_update_hvac_action_off(self, mock_coordinator):
        """Test HVAC action update when HVAC mode is off."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity._attr_hvac_mode = HVACMode.OFF  # Set mode to off
        device_data = {"product-state": {}}
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "hsta": "OFF",
                "fpwr": "OFF",
            }.get(key, default)
        )

        # Act
        entity._update_hvac_action(device_data)

        # Assert
        from homeassistant.components.climate.const import HVACAction

        assert entity._attr_hvac_action == HVACAction.OFF

    @pytest.mark.asyncio
    async def test_async_set_hvac_mode_off(self, mock_coordinator):
        """Test setting HVAC mode to OFF."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity.hass = MagicMock()  # Mock hass for async_write_ha_state
        entity.async_write_ha_state = MagicMock()
        mock_coordinator.device.set_fan_power = AsyncMock()
        mock_coordinator.device.set_heating_mode = AsyncMock()

        # Act
        await entity.async_set_hvac_mode(HVACMode.OFF)

        # Assert - Should turn off fan and heating since device has Heating capability
        mock_coordinator.device.set_fan_power.assert_called_once_with(False)
        mock_coordinator.device.set_heating_mode.assert_called_once_with("OFF")

    @pytest.mark.asyncio
    async def test_async_set_hvac_mode_heat(self, mock_coordinator):
        """Test setting HVAC mode to HEAT."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity.hass = MagicMock()  # Mock hass for async_write_ha_state
        entity.async_write_ha_state = MagicMock()
        mock_coordinator.device.set_fan_power = AsyncMock()
        mock_coordinator.device.set_heating_mode = AsyncMock()

        # Act
        await entity.async_set_hvac_mode(HVACMode.HEAT)

        # Assert
        mock_coordinator.device.set_fan_power.assert_called_once_with(True)
        mock_coordinator.device.set_heating_mode.assert_called_once_with("HEAT")

    @pytest.mark.asyncio
    async def test_async_set_hvac_mode_fan_only(self, mock_coordinator):
        """Test setting HVAC mode to FAN_ONLY."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity.hass = MagicMock()  # Mock hass for async_write_ha_state
        entity.async_write_ha_state = MagicMock()
        mock_coordinator.device.set_fan_power = AsyncMock()
        mock_coordinator.device.set_heating_mode = AsyncMock()

        # Act
        await entity.async_set_hvac_mode(HVACMode.FAN_ONLY)

        # Assert
        mock_coordinator.device.set_fan_power.assert_called_once_with(True)
        mock_coordinator.device.set_heating_mode.assert_called_once_with("OFF")

    @pytest.mark.asyncio
    async def test_async_set_hvac_mode_unsupported(self, mock_coordinator):
        """Test setting unsupported HVAC mode logs warning and doesn't call device."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device.send_command = AsyncMock()

        # Act
        await entity.async_set_hvac_mode(HVACMode.AUTO)

        # Assert
        mock_coordinator.device.send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_set_hvac_mode_off_with_humidifier(self, mock_coordinator):
        """Test setting HVAC mode to OFF with humidifier capabilities."""
        # Arrange
        mock_coordinator.device_capabilities = ["Heating", "Humidifier"]
        entity = DysonClimateEntity(mock_coordinator)
        entity.hass = MagicMock()
        entity.async_write_ha_state = MagicMock()
        mock_coordinator.device.set_fan_power = AsyncMock()
        mock_coordinator.device.set_heating_mode = AsyncMock()
        mock_coordinator.device.set_humidifier_mode = AsyncMock()

        # Act
        await entity.async_set_hvac_mode(HVACMode.OFF)

        # Assert
        mock_coordinator.device.set_fan_power.assert_called_once_with(False)
        mock_coordinator.device.set_heating_mode.assert_called_once_with("OFF")
        mock_coordinator.device.set_humidifier_mode.assert_called_once_with(False)

    @pytest.mark.asyncio
    async def test_async_set_humidity(self, mock_coordinator):
        """Test setting target humidity."""
        # Arrange
        mock_coordinator.device_capabilities = ["Humidifier"]
        entity = DysonClimateEntity(mock_coordinator)
        entity.hass = MagicMock()
        entity.async_write_ha_state = MagicMock()
        mock_coordinator.device.set_target_humidity = AsyncMock()

        # Act
        await entity.async_set_humidity(45)

        # Assert
        mock_coordinator.device.set_target_humidity.assert_called_once_with(45)

    @pytest.mark.asyncio
    async def test_async_set_humidity_without_capability(self, mock_coordinator):
        """Test setting humidity without humidifier capability."""
        # Arrange
        mock_coordinator.device_capabilities = ["Heating"]  # No humidifier
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device.send_command = AsyncMock()

        # Act
        await entity.async_set_humidity(45)

        # Assert
        mock_coordinator.device.send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_set_hvac_mode_no_device(self, mock_coordinator):
        """Test setting HVAC mode when device is not available."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device = None

        # Act
        await entity.async_set_hvac_mode(HVACMode.HEAT)

        # Assert
        mock_coordinator.async_send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_set_temperature_valid(self, mock_coordinator):
        """Test setting target temperature with valid value."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        # Mock hass for async_write_ha_state
        entity.hass = MagicMock()
        entity.async_write_ha_state = MagicMock()

        # Act
        await entity.async_set_temperature(**{ATTR_TEMPERATURE: 22.5})

        # Assert
        # Should call the device's set_target_temperature method with temperature in Celsius
        mock_coordinator.device.set_target_temperature.assert_called_once_with(
            22.5, UnitOfTemperature.CELSIUS
        )
        # Should update local state immediately
        assert entity._attr_native_target_temperature == 22.5
        entity.async_write_ha_state.assert_called()

    @pytest.mark.asyncio
    async def test_async_set_temperature_no_temperature(self, mock_coordinator):
        """Test setting target temperature without temperature parameter."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)

        # Act
        await entity.async_set_temperature()

        # Assert
        mock_coordinator.async_send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_set_temperature_no_device(self, mock_coordinator):
        """Test setting target temperature when device is not available."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device = None

        # Act
        await entity.async_set_temperature(**{ATTR_TEMPERATURE: 20.0})

        # Assert
        mock_coordinator.async_send_command.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_turn_on(self, mock_coordinator):
        """Test turning the climate entity on."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity.hass = MagicMock()  # Mock hass for async_write_ha_state
        entity.async_write_ha_state = MagicMock()
        mock_coordinator.device.set_fan_power = AsyncMock()
        mock_coordinator.device.set_heating_mode = AsyncMock()

        # Act
        await entity.async_turn_on()

        # Assert
        mock_coordinator.device.set_fan_power.assert_called_once_with(True)
        mock_coordinator.device.set_heating_mode.assert_called_once_with("HEAT")

    @pytest.mark.asyncio
    async def test_async_turn_off(self, mock_coordinator):
        """Test turning the climate entity off."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity.hass = MagicMock()  # Mock hass for async_write_ha_state
        entity.async_write_ha_state = MagicMock()
        mock_coordinator.device.set_fan_power = AsyncMock()
        mock_coordinator.device.set_heating_mode = AsyncMock()

        # Act
        await entity.async_turn_off()

        # Assert - Should turn off fan and heating since device has Heating capability
        mock_coordinator.device.set_fan_power.assert_called_once_with(False)
        mock_coordinator.device.set_heating_mode.assert_called_once_with("OFF")

    def test_extra_state_attributes_with_device(self, mock_coordinator):
        """Test extra state attributes when device is available."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        entity._attr_native_target_temperature = 21.5
        entity._attr_hvac_mode = HVACMode.HEAT

        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "fpwr": "ON",
                "hmod": "HEAT",
                "hsta": "OFF",
            }.get(key, default)
        )

        # Act
        attributes = entity.extra_state_attributes

        # Assert
        assert attributes is not None
        assert attributes["target_temperature"] == 21.5
        assert attributes["hvac_mode"] == HVACMode.HEAT
        assert attributes["fan_power"] == "ON"
        assert attributes["heating_mode"] == "HEAT"
        assert attributes["heating_status"] == "OFF"
        # 21.5°C = 294.65K = 2946.5 -> 2946 (int conversion)
        assert attributes["target_temperature_kelvin"] == "2946"

    def test_extra_state_attributes_no_device(self, mock_coordinator):
        """Test extra state attributes when device is not available."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.device = None

        # Act
        attributes = entity.extra_state_attributes

        # Assert
        assert attributes is None


class TestClimateIntegration:
    """Test climate entity integration."""

    def test_climate_inherits_from_correct_base_classes(self, mock_coordinator):
        """Test that climate entity inherits from correct base classes."""
        # Arrange & Act
        entity = DysonClimateEntity(mock_coordinator)

        # Assert
        from homeassistant.components.climate import ClimateEntity

        from custom_components.hass_dyson.entity import DysonEntity

        assert isinstance(entity, DysonEntity)
        assert isinstance(entity, ClimateEntity)

    def test_coordinator_type_annotation(self, mock_coordinator):
        """Test that coordinator type annotation is correct."""
        # Arrange & Act
        entity = DysonClimateEntity(mock_coordinator)

        # Assert
        assert hasattr(entity, "coordinator")
        # We can't directly check type annotation, but we can verify the attribute exists

    @pytest.mark.asyncio
    async def test_climate_error_handling(self, mock_coordinator):
        """Test climate entity error handling during command execution."""
        # Arrange
        entity = DysonClimateEntity(mock_coordinator)
        mock_coordinator.async_send_command.side_effect = Exception("Test error")
        mock_coordinator.device.set_target_temperature.side_effect = Exception(
            "Temperature test error"
        )

        # Act & Assert - should not raise exception
        mock_coordinator.device.send_command = AsyncMock(
            side_effect=Exception("Command test error")
        )

        await entity.async_set_temperature(**{ATTR_TEMPERATURE: 20.0})
        mock_coordinator.device.set_target_temperature.assert_called_once_with(
            20.0, UnitOfTemperature.CELSIUS
        )

    def test_climate_current_temperature_from_environmental_data(
        self, mock_coordinator
    ):
        """Test that climate entity uses environmental data for current temperature.

        This test verifies the fix for GitHub issue #247 where the climate entity
        should display the current temperature on the thermostat card by reading
        from environmental-data (tact) instead of product-state (tmp).

        Applies to all heating-capable devices (HP models: Pure Hot+Cool series).
        """
        # Arrange - simulate HP device with heating capability
        mock_coordinator.device_capabilities = ["Heating"]
        entity = DysonClimateEntity(mock_coordinator)

        # Set up environmental data with current temperature (like temperature sensor)
        mock_coordinator.data = {
            "product-state": {},
            "environmental-data": {
                "tact": "2950"  # 22.0°C in Kelvin * 10 (295.0K - 273.15 = 21.85°C)
            },
        }

        # Set up product state with target temperature
        mock_coordinator.device.get_state_value.side_effect = (
            lambda state, key, default: {
                "hmax": "3000",  # 300.0K, snapped to the 1 degree step -> 27°C
                "fpwr": "ON",
                "hmod": "HEAT",
            }.get(key, default)
        )

        device_data = {"product-state": {}}

        # Act
        entity._update_temperatures(device_data)

        # Assert - current temperature should be set from environmental data
        assert entity._attr_native_current_temperature is not None
        assert entity._attr_native_current_temperature == 21.9  # Rounded to 1 decimal
        assert entity._attr_native_target_temperature is not None
        assert entity._attr_native_target_temperature == 27.0

        # Verify that the temperature is suitable for display on thermostat card
        assert isinstance(entity._attr_native_current_temperature, float)
        assert entity.native_temperature_unit == UnitOfTemperature.CELSIUS


class TestFocusDiffuseMode:
    """Tests for focus/diffuse airflow mode on older HP02-type devices."""

    @pytest.fixture
    def mock_coordinator_focus(self, mock_coordinator):
        """Create a coordinator fixture with FocusMode capability."""
        mock_coordinator.device_capabilities = ["Heating", "FocusMode"]
        mock_coordinator.device.set_focus_mode = AsyncMock()
        return mock_coordinator

    def test_init_with_focus_mode_capability(self, mock_coordinator_focus):
        """FocusMode capability enables FAN_MODE feature and populates fan_modes."""
        from homeassistant.components.climate import FAN_DIFFUSE, FAN_FOCUS

        entity = DysonClimateEntity(mock_coordinator_focus)

        assert ClimateEntityFeature.FAN_MODE in entity._attr_supported_features
        assert entity._attr_fan_modes == [FAN_FOCUS, FAN_DIFFUSE]
        assert entity._attr_fan_mode == FAN_FOCUS  # default

    def test_init_without_focus_mode_capability(self, mock_coordinator):
        """Without FocusMode capability, FAN_MODE feature is absent."""
        mock_coordinator.device_capabilities = ["Heating"]

        entity = DysonClimateEntity(mock_coordinator)

        assert ClimateEntityFeature.FAN_MODE not in entity._attr_supported_features
        assert not hasattr(entity, "_attr_fan_modes") or entity._attr_fan_modes is None

    def test_update_fan_mode_focus(self, mock_coordinator_focus):
        """_update_fan_mode sets FAN_FOCUS when ffoc == 'ON'."""
        from homeassistant.components.climate import FAN_FOCUS

        entity = DysonClimateEntity(mock_coordinator_focus)
        mock_coordinator_focus.device.get_state_value = MagicMock(
            side_effect=lambda state, key, default: "ON" if key == "ffoc" else default
        )

        entity._update_fan_mode({"product-state": {}})

        assert entity._attr_fan_mode == FAN_FOCUS

    def test_update_fan_mode_diffuse(self, mock_coordinator_focus):
        """_update_fan_mode sets FAN_DIFFUSE when ffoc == 'OFF'."""
        from homeassistant.components.climate import FAN_DIFFUSE

        entity = DysonClimateEntity(mock_coordinator_focus)
        mock_coordinator_focus.device.get_state_value = MagicMock(
            side_effect=lambda state, key, default: "OFF" if key == "ffoc" else default
        )

        entity._update_fan_mode({"product-state": {}})

        assert entity._attr_fan_mode == FAN_DIFFUSE

    def test_update_fan_mode_skipped_without_capability(self, mock_coordinator):
        """_update_fan_mode is a no-op when FocusMode capability is absent."""
        mock_coordinator.device_capabilities = ["Heating"]
        entity = DysonClimateEntity(mock_coordinator)
        entity._attr_fan_mode = None  # ensure it stays None

        entity._update_fan_mode({"product-state": {}})

        assert entity._attr_fan_mode is None

    def test_update_fan_mode_skipped_without_device(self, mock_coordinator_focus):
        """_update_fan_mode is a no-op when device is None."""
        from homeassistant.components.climate import FAN_FOCUS

        entity = DysonClimateEntity(mock_coordinator_focus)
        mock_coordinator_focus.device = None

        # Should not raise and should leave fan_mode unchanged
        entity._update_fan_mode({"product-state": {}})

        assert entity._attr_fan_mode == FAN_FOCUS  # default set in __init__

    @pytest.mark.asyncio
    async def test_async_set_fan_mode_focus(self, mock_coordinator_focus):
        """async_set_fan_mode(FAN_FOCUS) calls set_focus_mode(True)."""
        from homeassistant.components.climate import FAN_FOCUS

        entity = DysonClimateEntity(mock_coordinator_focus)
        entity.async_write_ha_state = MagicMock()

        await entity.async_set_fan_mode(FAN_FOCUS)

        mock_coordinator_focus.device.set_focus_mode.assert_called_once_with(True)
        assert entity._attr_fan_mode == FAN_FOCUS
        entity.async_write_ha_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_set_fan_mode_diffuse(self, mock_coordinator_focus):
        """async_set_fan_mode(FAN_DIFFUSE) calls set_focus_mode(False)."""
        from homeassistant.components.climate import FAN_DIFFUSE

        entity = DysonClimateEntity(mock_coordinator_focus)
        entity.async_write_ha_state = MagicMock()

        await entity.async_set_fan_mode(FAN_DIFFUSE)

        mock_coordinator_focus.device.set_focus_mode.assert_called_once_with(False)
        assert entity._attr_fan_mode == FAN_DIFFUSE
        entity.async_write_ha_state.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_set_fan_mode_without_capability(self, mock_coordinator):
        """async_set_fan_mode is a no-op when FocusMode capability is absent."""
        from homeassistant.components.climate import FAN_FOCUS

        mock_coordinator.device_capabilities = ["Heating"]
        mock_coordinator.device.set_focus_mode = AsyncMock()
        entity = DysonClimateEntity(mock_coordinator)

        await entity.async_set_fan_mode(FAN_FOCUS)

        mock_coordinator.device.set_focus_mode.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_set_fan_mode_no_device(self, mock_coordinator_focus):
        """async_set_fan_mode is a no-op when device is None."""
        from homeassistant.components.climate import FAN_FOCUS

        entity = DysonClimateEntity(mock_coordinator_focus)
        mock_coordinator_focus.device = None

        await entity.async_set_fan_mode(FAN_FOCUS)
        # No exception and set_focus_mode not called (device is None)

    @pytest.mark.asyncio
    async def test_async_set_fan_mode_connection_error(self, mock_coordinator_focus):
        """async_set_fan_mode logs error and does not raise on ConnectionError."""
        from homeassistant.components.climate import FAN_FOCUS

        mock_coordinator_focus.device.set_focus_mode = AsyncMock(
            side_effect=ConnectionError("MQTT disconnected")
        )
        entity = DysonClimateEntity(mock_coordinator_focus)
        entity.async_write_ha_state = MagicMock()

        # Should not raise
        await entity.async_set_fan_mode(FAN_FOCUS)

        entity.async_write_ha_state.assert_not_called()

    def test_handle_coordinator_update_updates_fan_mode(self, mock_coordinator_focus):
        """_handle_coordinator_update also refreshes the fan mode from device state."""
        from homeassistant.components.climate import FAN_DIFFUSE

        entity = DysonClimateEntity(mock_coordinator_focus)
        mock_coordinator_focus.data = {
            "product-state": {"ffoc": "OFF"},
            "environmental-data": {},
        }
        mock_coordinator_focus.device.get_state_value = MagicMock(
            side_effect=lambda state, key, default: state.get(key, default)
        )
        mock_coordinator_focus.device.fan_power = True

        with patch.object(entity, "async_write_ha_state"):
            entity._handle_coordinator_update()

        assert entity._attr_fan_mode == FAN_DIFFUSE


class TestNativeTemperatureCompatibility:
    """The climate entity serves both temperature APIs (#550)."""

    def test_old_names_return_the_native_values(self, mock_coordinator):
        """Home Assistant before 2026.11 reads the old names."""
        entity = DysonClimateEntity(mock_coordinator)
        entity._attr_native_current_temperature = 21.4
        entity._attr_native_target_temperature = 22.0

        assert entity.temperature_unit == UnitOfTemperature.CELSIUS
        assert entity.native_temperature_unit == UnitOfTemperature.CELSIUS
        assert entity.current_temperature == 21.4
        assert entity.native_current_temperature == 21.4
        assert entity.target_temperature == entity.native_target_temperature == 22.0

    def test_temperatures_are_none_before_the_first_update(self, mock_coordinator):
        """The old names must not raise before the first device update."""
        entity = DysonClimateEntity(mock_coordinator)

        assert entity.current_temperature is None
        assert entity.target_temperature is None

    def test_no_deprecation_warning(self, caplog):
        """A class providing both names is not reported by Home Assistant 2026.11."""
        with caplog.at_level(logging.WARNING):

            class _Subclass(DysonClimateEntity):
                pass

        assert "deprecated" not in caplog.text
