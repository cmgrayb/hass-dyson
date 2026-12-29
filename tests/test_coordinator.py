"""Test coordinator device communication logic."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.hass_dyson.const import (
    CONF_COUNTRY,
    CONF_CREDENTIAL,
    CONF_CULTURE,
    CONF_DEVICE_NAME,
    CONF_DISCOVERY_METHOD,
    CONF_SERIAL_NUMBER,
    DISCOVERY_CLOUD,
    DISCOVERY_MANUAL,
    DISCOVERY_STICKER,
)
from custom_components.hass_dyson.coordinator import DysonDataUpdateCoordinator


@pytest.fixture
def mock_hass():
    """Mock Home Assistant."""
    hass = MagicMock()
    hass.async_add_executor_job = AsyncMock()
    hass.bus.async_fire = MagicMock()
    return hass


@pytest.fixture
def mock_config_entry_cloud():
    """Mock config entry for cloud discovery."""
    config_entry = MagicMock()
    config_entry.data = {
        CONF_DISCOVERY_METHOD: DISCOVERY_CLOUD,
        CONF_SERIAL_NUMBER: "TEST123456",
        "email": "test@example.com",
        "password": "testpassword",
    }
    return config_entry


@pytest.fixture
def mock_config_entry_sticker():
    """Mock config entry for sticker discovery."""
    config_entry = MagicMock()
    config_entry.data = {
        CONF_DISCOVERY_METHOD: DISCOVERY_STICKER,
        CONF_SERIAL_NUMBER: "TEST123456",
        CONF_CREDENTIAL: "devicepassword",
        "hostname": "192.168.1.100",
        "capabilities": ["environmental_data", "oscillation"],
        "device_category": "fan",
    }
    return config_entry


class TestDysonDataUpdateCoordinatorLogic:
    """Test the coordinator logic without HA base class."""

    @pytest.mark.asyncio
    @patch("libdyson_rest.DysonClient")
    @patch("custom_components.hass_dyson.device.DysonDevice")
    @patch("custom_components.hass_dyson.coordinator.DysonDevice")
    async def test_cloud_device_setup_logic(
        self, mock_device_class, mock_mqtt_class, mock_cloud_class, mock_hass
    ):
        """Test cloud device setup logic directly."""
        # Mock cloud client
        mock_cloud_client = MagicMock()
        mock_cloud_class.return_value = mock_cloud_client

        # Mock device info from cloud
        mock_device_info = MagicMock()
        mock_device_info.serial = "TEST123456"
        mock_device_info.product_type = "358"  # Fan model
        mock_cloud_client.get_devices.return_value = [mock_device_info]

        # Mock MQTT client
        mock_mqtt_client = MagicMock()
        mock_mqtt_class.return_value = mock_mqtt_client

        # Mock device wrapper
        mock_device = MagicMock()
        mock_device_class.return_value = mock_device

        # Create minimal coordinator for testing
        # Create with mocked base class
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            coordinator.hass = mock_hass
            coordinator.device = None
            coordinator._device_capabilities = []

        # Execute async_add_executor_job calls immediately
        def mock_executor_job(func, *args):
            return func(*args) if args else func()

        mock_hass.async_add_executor_job.side_effect = mock_executor_job

        # Test cloud login
        mock_cloud_client.login("test@example.com", "testpassword")
        devices = mock_cloud_client.get_devices()

        # Verify cloud client login was called
        mock_cloud_client.login.assert_called_once_with(
            "test@example.com", "testpassword"
        )

        # Verify device list was retrieved
        mock_cloud_client.get_devices.assert_called_once()

        # Verify we got our expected device
        assert len(devices) == 1
        assert devices[0].serial == "TEST123456"
        assert devices[0].product_type == "358"

    def test_device_category_mapping(self):
        """Test that device category comes from API response."""
        # Test that the coordinator uses API-provided category instead of static mapping
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_device_info = type(
                "MockDeviceInfo", (), {"category": "ec", "serial_number": "TEST123"}
            )()

            # Test that coordinator uses API category directly
            coordinator._device_category = [
                getattr(mock_device_info, "category", "unknown")
            ]
            assert coordinator._device_category == ["ec"]

            # Test unknown category fallback
            mock_device_info_unknown = type(
                "MockDeviceInfo", (), {"serial_number": "TEST456"}
            )()
            coordinator._device_category = [
                getattr(mock_device_info_unknown, "category", "unknown")
            ]
            assert coordinator._device_category == ["unknown"]

    def test_capability_extraction(self):
        """Test capability extraction from API response."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_device_info = type(
                "MockDeviceInfo",
                (),
                {
                    "capabilities": [
                        "EnvironmentalData",
                        "AdvancedOscillation",
                        "CustomCapability",
                    ]
                },
            )()

            capabilities = coordinator._extract_capabilities(mock_device_info)

            # Should contain the API-provided capabilities
            assert "EnvironmentalData" in capabilities
            assert "AdvancedOscillation" in capabilities
            assert "CustomCapability" in capabilities
            assert len(capabilities) == 3

            # Test device without capabilities attribute
            mock_device_no_caps = MagicMock()
            mock_device_no_caps.product_type = "360"
            del mock_device_no_caps.capabilities  # Remove capabilities attribute

            capabilities_empty = coordinator._extract_capabilities(mock_device_no_caps)
            assert capabilities_empty == []


class TestDysonDataUpdateCoordinatorInit:
    """Test coordinator initialization."""

    @patch("custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__")
    def test_init_with_config_entry(self, mock_super_init):
        """Test coordinator initialization with config entry."""
        mock_hass = MagicMock()
        mock_config_entry = MagicMock()
        mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}

        coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry)

        assert coordinator.config_entry == mock_config_entry
        assert coordinator.device is None
        assert coordinator._device_capabilities == []
        assert coordinator._device_category == []
        assert coordinator._firmware_version == "Unknown"
        mock_super_init.assert_called_once()

    def test_properties(self):
        """Test property getters."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            coordinator._device_capabilities = ["environmental_data", "oscillation"]
            coordinator._device_category = ["fan"]
            coordinator._firmware_version = "1.2.3"

            assert coordinator.device_capabilities == [
                "environmental_data",
                "oscillation",
            ]
            assert coordinator.device_category == ["fan"]
            assert coordinator.firmware_version == "1.2.3"


class TestDysonDataUpdateCoordinatorCallbacks:
    """Test coordinator callback handling."""

    def test_on_environmental_update(self):
        """Test environmental data update callback."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_hass = MagicMock()
            mock_device = MagicMock()
            mock_device._environmental_data = {"pm25": "010", "pm10": "020"}
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}

            coordinator.hass = mock_hass
            coordinator.device = mock_device
            coordinator.config_entry = mock_config_entry

            coordinator._on_environmental_update()

            mock_hass.add_job.assert_called_once()

    def test_on_message_update_state_change(self):
        """Test message update callback for STATE-CHANGE."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            with patch.object(
                coordinator, "_handle_state_change_message"
            ) as mock_handle:
                coordinator._on_message_update("test/topic", {"msg": "STATE-CHANGE"})
                mock_handle.assert_called_once()

    def test_on_message_update_non_state_change(self):
        """Test message update callback for non-STATE-CHANGE messages."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            with patch.object(
                coordinator, "_handle_state_change_message"
            ) as mock_handle:
                coordinator._on_message_update("test/topic", {"msg": "OTHER"})
                mock_handle.assert_not_called()

    def test_on_message_update_environmental_data(self):
        """Test message update callback for ENVIRONMENTAL-CURRENT-SENSOR-DATA."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            with patch.object(
                coordinator, "_handle_environmental_message"
            ) as mock_handle:
                environmental_data = {
                    "msg": "ENVIRONMENTAL-CURRENT-SENSOR-DATA",
                    "data": {"pm25": "10", "pm10": "15"},
                }
                coordinator._on_message_update("test/topic", environmental_data)
                mock_handle.assert_called_once_with(environmental_data)

    def test_handle_environmental_message(self):
        """Test handling of environmental message data."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry
            coordinator.data = {}

            # Mock hass and its loop
            mock_hass = MagicMock()
            mock_loop = MagicMock()
            mock_hass.loop = mock_loop
            coordinator.hass = mock_hass
            coordinator.async_set_updated_data = MagicMock()

            environmental_data = {
                "msg": "ENVIRONMENTAL-CURRENT-SENSOR-DATA",
                "data": {"pm25": "10", "pm10": "15", "va10": "5"},
            }

            coordinator._handle_environmental_message(environmental_data)

            # Verify environmental data was stored in coordinator
            assert "environmental-data" in coordinator.data
            assert coordinator.data["environmental-data"]["pm25"] == "10"
            assert coordinator.data["environmental-data"]["pm10"] == "15"
            assert coordinator.data["environmental-data"]["va10"] == "5"

            # Verify async_set_updated_data was called via call_soon_threadsafe
            mock_loop.call_soon_threadsafe.assert_called_once()

    def test_on_message_update_current_faults(self):
        """Test message update callback for CURRENT-FAULTS."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            with patch.object(
                coordinator, "_handle_state_change_message"
            ) as mock_handle:
                coordinator._on_message_update("test/topic", {"msg": "CURRENT-FAULTS"})
                mock_handle.assert_called_once()

    def test_handle_state_change_message_with_device(self):
        """Test STATE-CHANGE message handling with device available."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            coordinator.device = MagicMock()

            with patch.object(
                coordinator, "_schedule_coordinator_data_update"
            ) as mock_schedule:
                coordinator._handle_state_change_message()
                mock_schedule.assert_called_once()

    def test_handle_state_change_message_without_device(self):
        """Test STATE-CHANGE message handling without device."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            coordinator.device = None

            with patch.object(
                coordinator, "_schedule_listener_update"
            ) as mock_schedule:
                coordinator._handle_state_change_message()
                mock_schedule.assert_called_once()

    def test_handle_state_change_message_exception(self):
        """Test STATE-CHANGE message handling with exception."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            coordinator.device = MagicMock()

            with patch.object(
                coordinator,
                "_schedule_coordinator_data_update",
                side_effect=Exception("Test error"),
            ):
                with patch.object(
                    coordinator, "_schedule_fallback_update"
                ) as mock_fallback:
                    coordinator._handle_state_change_message()
                    mock_fallback.assert_called_once()


class TestDysonDataUpdateCoordinatorScheduling:
    """Test coordinator scheduling methods."""

    def test_schedule_coordinator_data_update(self):
        """Test scheduling coordinator data update."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_hass = MagicMock()
            coordinator.hass = mock_hass

            coordinator._schedule_coordinator_data_update()

            mock_hass.loop.call_soon_threadsafe.assert_called_once()

    def test_create_coordinator_update_task(self):
        """Test creating coordinator update task."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_hass = MagicMock()
            # async_create_task should return a Task, not a coroutine
            mock_hass.async_create_task = MagicMock(return_value=MagicMock())
            coordinator.hass = mock_hass

            coordinator._create_coordinator_update_task()

            mock_hass.async_create_task.assert_called_once()

    @pytest.mark.asyncio
    async def test_update_coordinator_data_success(self):
        """Test updating coordinator data successfully."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            coordinator.async_update_listeners = MagicMock()
            mock_device = AsyncMock()
            mock_device.get_state.return_value = {"test": "data"}
            coordinator.device = mock_device

            await coordinator._update_coordinator_data()

            assert coordinator.data == {"test": "data"}
            coordinator.async_update_listeners.assert_called_once()

    @pytest.mark.asyncio
    async def test_update_coordinator_data_failure(self):
        """Test updating coordinator data with failure."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            coordinator.async_update_listeners = MagicMock()
            mock_device = AsyncMock()
            mock_device.get_state.side_effect = Exception("Test error")
            coordinator.device = mock_device

            await coordinator._update_coordinator_data()

            # Should still call listeners even on failure
            coordinator.async_update_listeners.assert_called_once()

    def test_schedule_listener_update(self):
        """Test scheduling listener update."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_hass = MagicMock()
            coordinator.hass = mock_hass
            coordinator.async_update_listeners = MagicMock()

            coordinator._schedule_listener_update()

            mock_hass.loop.call_soon_threadsafe.assert_called_once_with(
                coordinator._notify_ha_via_loop
            )

    def test_schedule_fallback_update(self):
        """Test scheduling fallback update."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_hass = MagicMock()
            coordinator.hass = mock_hass
            coordinator.async_update_listeners = MagicMock()

            coordinator._schedule_fallback_update()

            mock_hass.loop.call_soon_threadsafe.assert_called_once_with(
                coordinator._notify_ha_via_loop
            )

    def test_schedule_fallback_update_exception(self):
        """Test scheduling fallback update with exception."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_hass = MagicMock()
            mock_hass.loop.call_soon_threadsafe.side_effect = Exception("Test error")
            coordinator.hass = mock_hass
            coordinator.async_update_listeners = MagicMock()

            # Should not raise exception
            coordinator._schedule_fallback_update()


class TestDysonDataUpdateCoordinatorProperties:
    """Test coordinator property methods."""

    def test_serial_number_from_config(self):
        """Test serial number property from config entry."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            assert coordinator.serial_number == "TEST123456"

    def test_device_name_from_config(self):
        """Test device name property from config entry."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_DEVICE_NAME: "Living Room Fan"}
            coordinator.config_entry = mock_config_entry

            assert coordinator.device_name == "Living Room Fan"

    def test_device_name_fallback_to_serial(self):
        """Test device name fallback to serial number."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            # The actual implementation returns "Dyson {serial}" when no device name is provided
            assert coordinator.device_name == "Dyson TEST123456"

    def test_get_effective_connection_type(self):
        """Test getting effective connection type."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_DISCOVERY_METHOD: DISCOVERY_CLOUD}
            coordinator.config_entry = mock_config_entry

            # The actual implementation returns a default connection type, not the discovery method
            assert (
                coordinator._get_effective_connection_type() == "local_cloud_fallback"
            )


class TestDysonDataUpdateCoordinatorSetup:
    """Test coordinator device setup methods."""

    @pytest.mark.asyncio
    async def test_async_config_entry_first_refresh_success(self):
        """Test successful first refresh."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            with patch.object(coordinator, "_async_setup_device") as mock_setup:
                with patch(
                    "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.async_config_entry_first_refresh"
                ) as mock_super:
                    await coordinator.async_config_entry_first_refresh()

                    mock_setup.assert_called_once()
                    mock_super.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_config_entry_first_refresh_failure(self):
        """Test first refresh with setup failure."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            with patch.object(
                coordinator,
                "_async_setup_device",
                side_effect=Exception("Setup failed"),
            ):
                with pytest.raises(Exception, match="Setup failed"):
                    await coordinator.async_config_entry_first_refresh()

    @pytest.mark.asyncio
    async def test_async_setup_device_cloud(self):
        """Test device setup for cloud discovery."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_DISCOVERY_METHOD: DISCOVERY_CLOUD}
            coordinator.config_entry = mock_config_entry

            with patch.object(
                coordinator, "_async_setup_cloud_device"
            ) as mock_setup_cloud:
                await coordinator._async_setup_device()
                mock_setup_cloud.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_setup_device_sticker(self):
        """Test device setup for sticker discovery (temporarily disabled)."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_DISCOVERY_METHOD: DISCOVERY_STICKER}
            coordinator.config_entry = mock_config_entry

            with pytest.raises(
                UpdateFailed, match="Sticker discovery method temporarily disabled"
            ):
                await coordinator._async_setup_device()

    @pytest.mark.asyncio
    async def test_async_setup_device_manual(self):
        """Test device setup for manual discovery."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_DISCOVERY_METHOD: DISCOVERY_MANUAL}
            coordinator.config_entry = mock_config_entry

            with patch.object(
                coordinator, "_async_setup_manual_device"
            ) as mock_setup_manual:
                await coordinator._async_setup_device()
                mock_setup_manual.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_setup_device_unknown_method(self):
        """Test device setup with unknown discovery method."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_DISCOVERY_METHOD: "unknown"}
            coordinator.config_entry = mock_config_entry

            with pytest.raises(UpdateFailed, match="Unknown discovery method: unknown"):
                await coordinator._async_setup_device()


class TestDysonDataUpdateCoordinatorCloudSetup:
    """Test coordinator cloud device setup methods."""

    @pytest.mark.asyncio
    async def test_async_setup_cloud_device_success(self):
        """Test successful cloud device setup."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry
            coordinator._device_category = ["fan"]

            mock_cloud_client = MagicMock()
            mock_device_info = MagicMock()
            mock_mqtt_creds = {"host": "test.com", "port": 8883}
            mock_cloud_creds = {"username": "test", "password": "pass"}

            with patch.object(
                coordinator,
                "_authenticate_cloud_client",
                return_value=mock_cloud_client,
            ):
                with patch.object(
                    coordinator, "_find_cloud_device", return_value=mock_device_info
                ):
                    with patch.object(coordinator, "_extract_device_info"):
                        with patch.object(
                            coordinator,
                            "_extract_mqtt_credentials",
                            return_value=mock_mqtt_creds,
                        ):
                            with patch.object(
                                coordinator,
                                "_extract_cloud_credentials",
                                return_value=mock_cloud_creds,
                            ):
                                with patch.object(coordinator, "_create_cloud_device"):
                                    await coordinator._async_setup_cloud_device()

    @pytest.mark.asyncio
    async def test_async_setup_cloud_device_failure(self):
        """Test cloud device setup with failure."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            with patch.object(
                coordinator,
                "_authenticate_cloud_client",
                side_effect=Exception("Auth failed"),
            ):
                with pytest.raises(
                    UpdateFailed, match="Cloud device setup failed: Auth failed"
                ):
                    await coordinator._async_setup_cloud_device()

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_with_token(self):
        """Test cloud client authentication with existing token."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)

            # Mock hass with async_add_executor_job
            mock_hass = AsyncMock()

            async def mock_executor_job(func):
                return func()

            mock_hass.async_add_executor_job.side_effect = mock_executor_job
            coordinator.hass = mock_hass

            mock_config_entry = MagicMock()
            mock_config_entry.data = {
                CONF_SERIAL_NUMBER: "TEST123456",
                "auth_token": "test_token",
                "email": "test@example.com",
                CONF_COUNTRY: "US",
                CONF_CULTURE: "en-US",
            }
            coordinator.config_entry = mock_config_entry

            with patch(
                "custom_components.hass_dyson.coordinator.AsyncDysonClient"
            ) as mock_client_class:
                mock_client = AsyncMock()
                mock_client_class.return_value = mock_client

                result = await coordinator._authenticate_cloud_client()

                mock_client_class.assert_called_once_with(
                    email="test@example.com",
                    auth_token="test_token",
                    country="US",
                    culture="en-US",
                )
                assert result == mock_client

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_with_token_cn_region(self):
        """Test cloud client authentication with auth token for CN region."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)

            # Mock hass with async_add_executor_job
            mock_hass = AsyncMock()

            async def mock_executor_job(func):
                return func()

            mock_hass.async_add_executor_job.side_effect = mock_executor_job
            coordinator.hass = mock_hass

            # Config entry with CN country and culture
            mock_config_entry = MagicMock()
            mock_config_entry.data = {
                CONF_SERIAL_NUMBER: "TEST123456",
                "auth_token": "test_token_cn",
                "email": "+8613800000000",
                CONF_COUNTRY: "CN",
                CONF_CULTURE: "zh-CN",
            }
            coordinator.config_entry = mock_config_entry

            with patch(
                "custom_components.hass_dyson.coordinator.AsyncDysonClient"
            ) as mock_client_class:
                mock_client = AsyncMock()
                mock_client_class.return_value = mock_client

                result = await coordinator._authenticate_cloud_client()

                # Verify CN-specific parameters are passed
                mock_client_class.assert_called_once_with(
                    email="+8613800000000",
                    auth_token="test_token_cn",
                    country="CN",
                    culture="zh-CN",
                )
                assert result == mock_client

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_with_password(self):
        """Test cloud client authentication with email/password."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)

            # Mock hass with async_add_executor_job and config attributes
            mock_hass = AsyncMock()

            async def mock_executor_job(func):
                return func()

            mock_hass.async_add_executor_job.side_effect = mock_executor_job

            # Set up config attributes for country/culture detection
            mock_config = MagicMock()
            mock_config.country = "US"
            mock_config.language = "en"
            mock_hass.config = mock_config

            coordinator.hass = mock_hass

            mock_config_entry = MagicMock()
            mock_config_entry.data = {
                CONF_SERIAL_NUMBER: "TEST123456",
                "email": "test@example.com",
                "password": "testpass",
            }
            coordinator.config_entry = mock_config_entry

            with patch(
                "custom_components.hass_dyson.coordinator.AsyncDysonClient"
            ) as mock_client_class:
                mock_client = AsyncMock()
                mock_client_class.return_value = mock_client
                mock_challenge = MagicMock()
                mock_challenge.challenge_id = 12345

                # Mock user status object
                mock_user_status = MagicMock()
                mock_user_status.account_status.value = "ACTIVE"

                # Mock the async methods that the coordinator calls
                mock_client.provision = AsyncMock()
                mock_client.get_user_status = AsyncMock(return_value=mock_user_status)
                mock_client.begin_login = AsyncMock(return_value=mock_challenge)
                mock_client.complete_login = AsyncMock()

                result = await coordinator._authenticate_cloud_client()

                # Expect the client to be created with all required parameters
                mock_client_class.assert_called_once_with(
                    email="test@example.com",
                    password="testpass",
                    country="US",
                    culture="en-US",
                )
                assert result == mock_client
                mock_client.provision.assert_called_once()
                mock_client.get_user_status.assert_called_once()
                mock_client.begin_login.assert_called_once()
                mock_client.complete_login.assert_called_once_with(
                    "12345", "", "test@example.com", "testpass"
                )

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_missing_credentials(self):
        """Test cloud client authentication with missing credentials."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry
            coordinator.hass = MagicMock()

            with pytest.raises(UpdateFailed, match="Missing cloud credentials"):
                await coordinator._authenticate_cloud_client()

    @pytest.mark.asyncio
    async def test_find_cloud_device_success(self):
        """Test finding cloud device successfully."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            mock_cloud_client = AsyncMock()
            mock_device = MagicMock()
            mock_device.serial_number = "TEST123456"
            mock_devices = [mock_device]

            mock_cloud_client.get_devices = AsyncMock(return_value=mock_devices)

            result = await coordinator._find_cloud_device(mock_cloud_client)

            assert result == mock_device
            mock_cloud_client.get_devices.assert_called_once()

    @pytest.mark.asyncio
    async def test_find_cloud_device_not_found(self):
        """Test finding cloud device when not found."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: "TEST123456"}
            coordinator.config_entry = mock_config_entry

            mock_cloud_client = AsyncMock()
            mock_other_device = MagicMock()
            mock_other_device.serial_number = "OTHER123456"
            mock_devices = [mock_other_device]

            mock_cloud_client.get_devices = AsyncMock(return_value=mock_devices)

            with pytest.raises(
                UpdateFailed, match="Device TEST123456 not found in cloud account"
            ):
                await coordinator._find_cloud_device(mock_cloud_client)


class TestDysonDataUpdateCoordinatorDeviceInfo:
    """Test coordinator device info extraction."""

    def test_extract_device_info(self):
        """Test extracting device info."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_device_info = MagicMock()

            with patch.object(coordinator, "_debug_connected_configuration"):
                with patch.object(coordinator, "_extract_device_category"):
                    with patch.object(coordinator, "_extract_device_capabilities"):
                        with patch.object(coordinator, "_extract_firmware_version"):
                            coordinator._extract_device_info(mock_device_info)

    def test_debug_connected_configuration(self):
        """Test debugging connected configuration."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_device_info = MagicMock()
            mock_connected_config = MagicMock()
            mock_device_info.connected_configuration = mock_connected_config

            with patch.object(coordinator, "_debug_mqtt_object"):
                coordinator._debug_connected_configuration(mock_device_info)

    def test_debug_connected_configuration_none(self):
        """Test debugging connected configuration when None."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_device_info = MagicMock()
            mock_device_info.connected_configuration = None

            # Should not raise exception
            coordinator._debug_connected_configuration(mock_device_info)

    def test_debug_mqtt_object(self):
        """Test debugging MQTT object."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_connected_config = MagicMock()
            mock_mqtt_obj = MagicMock()
            mock_mqtt_obj.password = "test_password"
            mock_connected_config.mqtt = mock_mqtt_obj

            # Should not raise exception
            coordinator._debug_mqtt_object(mock_connected_config)

    def test_debug_mqtt_object_none(self):
        """Test debugging MQTT object when None."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_connected_config = MagicMock()
            mock_connected_config.mqtt = None

            # Should not raise exception
            coordinator._debug_mqtt_object(mock_connected_config)


class TestHumidifierCapabilityRefinement:
    """Test humidifier capability detection in coordinator."""

    @pytest.fixture
    def mock_coordinator(self):
        """Create a mock coordinator with device."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            coordinator.hass = MagicMock()
            coordinator.config_entry = MagicMock()
            coordinator.config_entry.data = {
                CONF_DISCOVERY_METHOD: DISCOVERY_CLOUD,
                CONF_SERIAL_NUMBER: "PH01-EU-ABC1234A",
            }
            coordinator.device = MagicMock()
            coordinator.device.is_connected = True
            coordinator.device.send_command = AsyncMock()
            coordinator.device.get_state = AsyncMock()
            coordinator._device_capabilities = []
            return coordinator

    @pytest.mark.asyncio
    async def test_refine_capabilities_adds_humidifier(self, mock_coordinator):
        """Test that humidifier capability is added when 'hume' key is present."""
        # Setup device state with humidifier key
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "hume": "OFF",  # Humidifier key present
                "fpwr": "ON",
            }
        }

        # Run capability refinement
        await mock_coordinator._refine_capabilities_from_device_state()

        # Should have added Humidifier capability
        assert "Humidifier" in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_removes_humidifier(self, mock_coordinator):
        """Test that humidifier capability is removed when 'hume' key is absent."""
        # Start with Humidifier capability
        mock_coordinator._device_capabilities = ["Humidifier"]

        # Setup device state without humidifier key
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "fpwr": "ON",
                # No 'hume' key
            }
        }

        # Run capability refinement
        await mock_coordinator._refine_capabilities_from_device_state()

        # Should have removed Humidifier capability
        assert "Humidifier" not in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_heating_and_humidifier(self, mock_coordinator):
        """Test capability refinement with both heating and humidifier keys."""
        # Setup device state with both keys
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "hmod": "OFF",  # Heating key
                "hume": "HUMD",  # Humidifier key
                "fpwr": "ON",
            }
        }

        # Run capability refinement
        await mock_coordinator._refine_capabilities_from_device_state()

        # Should have both capabilities
        assert "Heating" in mock_coordinator._device_capabilities
        assert "Humidifier" in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_skips_manual_devices(self, mock_coordinator):
        """Test that manual devices skip capability refinement."""
        # Set to manual discovery
        mock_coordinator.config_entry.data = {CONF_DISCOVERY_METHOD: DISCOVERY_MANUAL}
        mock_coordinator._device_capabilities = ["Humidifier"]

        # Setup device state without humidifier key (should be ignored for manual)
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "fpwr": "ON",
                # No 'hume' key - but should be ignored for manual devices
            }
        }

        # Run capability refinement
        await mock_coordinator._refine_capabilities_from_device_state()

        # Should not have changed capabilities (manual devices trust user selection)
        assert "Humidifier" in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_handles_errors_gracefully(
        self, mock_coordinator
    ):
        """Test that capability refinement handles errors gracefully."""
        # Make get_state raise an exception
        mock_coordinator.device.get_state.side_effect = Exception("Connection error")
        mock_coordinator._device_capabilities = ["Humidifier"]

        # Run capability refinement - should not raise
        await mock_coordinator._refine_capabilities_from_device_state()

        # Should preserve existing capabilities on error
        assert "Humidifier" in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_no_device(self, mock_coordinator):
        """Test capability refinement with no device."""
        mock_coordinator.device = None

        # Run capability refinement - should not raise
        await mock_coordinator._refine_capabilities_from_device_state()

        # Should not modify capabilities list
        assert mock_coordinator._device_capabilities == []

    @pytest.mark.asyncio
    async def test_refine_capabilities_device_not_connected(self, mock_coordinator):
        """Test capability refinement when device is not connected."""
        mock_coordinator.device.is_connected = False

        # Run capability refinement - should not raise
        await mock_coordinator._refine_capabilities_from_device_state()

        # Should not call get_state when not connected
        mock_coordinator.device.get_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_refine_capabilities_adds_focus_mode_for_ec_device(
        self, mock_coordinator
    ):
        """Test that FocusMode capability is added when 'ffoc' is present on ec device."""
        mock_coordinator._device_category = ["ec"]
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "ffoc": "ON",
                "fpwr": "ON",
            }
        }

        await mock_coordinator._refine_capabilities_from_device_state()

        assert "FocusMode" in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_does_not_add_focus_mode_for_non_ec_device(
        self, mock_coordinator
    ):
        """Test that FocusMode is NOT added when 'ffoc' is present on non-ec device."""
        mock_coordinator._device_category = ["robot"]
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "ffoc": "ON",
                "fpwr": "ON",
            }
        }

        await mock_coordinator._refine_capabilities_from_device_state()

        assert "FocusMode" not in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_removes_focus_mode_when_ffoc_missing(
        self, mock_coordinator
    ):
        """Test that FocusMode capability is removed when 'ffoc' key is absent."""
        mock_coordinator._device_category = ["ec"]
        mock_coordinator._device_capabilities = ["FocusMode"]
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "fpwr": "ON",
            }
        }

        await mock_coordinator._refine_capabilities_from_device_state()

        assert "FocusMode" not in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_manual_ec_device_adds_focus_mode(
        self, mock_coordinator
    ):
        """Test that manual ec device auto-detects FocusMode while preserving user selection."""
        mock_coordinator.config_entry.data = {CONF_DISCOVERY_METHOD: DISCOVERY_MANUAL}
        mock_coordinator._device_category = ["ec"]
        mock_coordinator._device_capabilities = ["Heating", "Scheduling"]
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "ffoc": "ON",
                "fpwr": "ON",
            }
        }

        await mock_coordinator._refine_capabilities_from_device_state()

        assert "FocusMode" in mock_coordinator._device_capabilities
        assert "Heating" in mock_coordinator._device_capabilities
        assert "Scheduling" in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_refine_capabilities_manual_non_ec_device_does_not_add_focus_mode(
        self, mock_coordinator
    ):
        """Test that manual non-ec device does not get FocusMode even if ffoc present."""
        mock_coordinator.config_entry.data = {CONF_DISCOVERY_METHOD: DISCOVERY_MANUAL}
        mock_coordinator._device_category = ["robot"]
        mock_coordinator._device_capabilities = ["Scheduling"]
        mock_coordinator.device.get_state.return_value = {
            "product-state": {
                "ffoc": "ON",
                "fpwr": "ON",
            }
        }

        await mock_coordinator._refine_capabilities_from_device_state()

        assert "FocusMode" not in mock_coordinator._device_capabilities


class TestCoordinatorErrorHandling:
    """Test error handling scenarios for coordinator."""

    @pytest.mark.asyncio
    async def test_helper_function_no_hass_config(self):
        """Test helper function when hass.config is None."""
        from custom_components.hass_dyson.coordinator import (
            _get_default_country_culture_for_coordinator,
        )

        mock_hass = MagicMock()
        mock_hass.config = None

        country, culture = _get_default_country_culture_for_coordinator(mock_hass)
        assert country == "US"
        assert culture == "en-US"

    @pytest.mark.asyncio
    async def test_helper_function_missing_country(self):
        """Test helper function when country is missing."""
        from custom_components.hass_dyson.coordinator import (
            _get_default_country_culture_for_coordinator,
        )

        mock_hass = MagicMock()
        mock_hass.config = MagicMock()
        mock_hass.config.country = None
        mock_hass.config.language = "en"

        country, culture = _get_default_country_culture_for_coordinator(mock_hass)
        assert country == "US"
        assert culture == "en-US"

    @pytest.mark.asyncio
    async def test_helper_function_missing_language(self):
        """Test helper function when language is missing."""
        from custom_components.hass_dyson.coordinator import (
            _get_default_country_culture_for_coordinator,
        )

        mock_hass = MagicMock()
        mock_hass.config = MagicMock()
        mock_hass.config.country = "GB"
        mock_hass.config.language = None

        country, culture = _get_default_country_culture_for_coordinator(mock_hass)
        assert country == "GB"
        assert culture == "en-GB"

    @pytest.mark.asyncio
    async def test_helper_function_invalid_language_format(self):
        """Test helper function with existing culture format."""
        from custom_components.hass_dyson.coordinator import (
            _get_default_country_culture_for_coordinator,
        )

        mock_hass = MagicMock()
        mock_hass.config = MagicMock()
        mock_hass.config.country = "NZ"
        mock_hass.config.language = "en-NZ"

        country, culture = _get_default_country_culture_for_coordinator(mock_hass)
        assert country == "NZ"
        assert culture == "en-NZ"

    @pytest.mark.asyncio
    async def test_helper_function_attribute_error(self):
        """Test helper function with AttributeError exception."""

        mock_hass = MagicMock()
        # Remove config attribute to trigger AttributeError in getattr
        del mock_hass.config

    async def test_helper_function_type_error(self):
        """Test helper function with TypeError exception."""
        from custom_components.hass_dyson.coordinator import (
            _get_default_country_culture_for_coordinator,
        )

        # Pass invalid type instead of hass object
        country, culture = _get_default_country_culture_for_coordinator(None)
        assert country == "US"
        assert culture == "en-US"

    @pytest.mark.asyncio
    async def test_coordinator_async_setup_device_network_error(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test coordinator setup with network error."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_cloud
            coordinator._device_capabilities = []
            coordinator._device_category = []

            # The real cloud setup flow will fail with device not found
            with pytest.raises(UpdateFailed, match="Cloud device setup failed"):
                await coordinator._async_setup_device()

    @pytest.mark.asyncio
    async def test_coordinator_connection_lost_recovery(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test coordinator recovery when connection is lost."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_cloud
            coordinator.device = MagicMock()
            coordinator.device.is_connected = False
            coordinator._listeners = {}
            coordinator.async_update_listeners = MagicMock()
            coordinator.data = (
                None  # Initialize data attribute that parent class normally sets
            )
            coordinator._device_capabilities = []

            # First attempt should fail due to disconnection
            with pytest.raises(UpdateFailed, match="not connected"):
                await coordinator._async_update_data()

            # Reset device connection for second attempt
            coordinator.device.is_connected = True
            coordinator.device.get_state = AsyncMock(return_value={})
            coordinator.device.request_current_faults = AsyncMock()
            coordinator.device.get_environmental_data = MagicMock(return_value={})

            with patch.object(
                coordinator, "ensure_device_services_registered", new_callable=AsyncMock
            ):
                # Second attempt should succeed
                result = await coordinator._async_update_data()
                assert result == {}

    @pytest.mark.asyncio
    async def test_coordinator_mqtt_callback_error_handling(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test coordinator MQTT callback error handling."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_cloud
            coordinator._listeners = {}
            coordinator.async_update_listeners = MagicMock()

            # Test message callback with correct signature (topic, data)
            with patch.object(
                coordinator,
                "_schedule_coordinator_data_update",
                side_effect=Exception("Parse error"),
            ):
                # Should not raise exception, just log error
                coordinator._on_message_update("test/topic", {"invalid": "data"})

                # Verify callback handled gracefully
                assert True  # No exception raised

            # Mock schedule_coordinator_data_update to raise exception
            with patch.object(
                coordinator,
                "_schedule_coordinator_data_update",
                side_effect=Exception("Scheduler error"),
            ):
                # Should not raise exception from callback (no parameters for _on_environmental_update)
                coordinator._on_environmental_update()
                assert True  # No exception propagated

    @pytest.mark.asyncio
    async def test_coordinator_device_setup_unknown_discovery_method(self, mock_hass):
        """Test coordinator with unknown discovery method."""
        mock_config_entry = MagicMock()
        mock_config_entry.data = {
            CONF_DISCOVERY_METHOD: "unknown_method",
            CONF_SERIAL_NUMBER: "TEST123456",
        }

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry)
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry
            coordinator._device_capabilities = []
            coordinator._device_category = []

            with pytest.raises(UpdateFailed, match="Unknown discovery method"):
                await coordinator._async_setup_device()


class TestCoordinatorMQTTClientId:
    """Test that the coordinator computes and passes the stable MQTT client ID."""

    @pytest.mark.asyncio
    async def test_create_cloud_device_passes_mqtt_client_id(self):
        """_create_cloud_device passes a 23-char sha256(ha_uuid+serial) client ID."""
        import hashlib

        ha_uuid = "11111111-2222-3333-4444-555555555555"
        serial = "TEST-CLOUD-001"
        expected_id = hashlib.sha256(f"{ha_uuid}{serial}".encode()).hexdigest()[:23]

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_hass = MagicMock()
            coordinator.hass = mock_hass
            mock_config_entry = MagicMock()
            mock_config_entry.data = {CONF_SERIAL_NUMBER: serial}
            coordinator.config_entry = mock_config_entry
            coordinator._device_capabilities = []
            coordinator._device_category = ["fan"]
            coordinator._firmware_version = "Unknown"

            mock_device = MagicMock()

            with (
                patch(
                    "custom_components.hass_dyson.coordinator.ha_instance_id.async_get",
                    return_value=ha_uuid,
                ),
                patch(
                    "custom_components.hass_dyson.device.DysonDevice",
                    return_value=mock_device,
                ) as mock_device_class,
            ):
                mock_device.connect = AsyncMock(return_value=True)
                mock_device.add_environmental_callback = MagicMock()
                mock_device.add_message_callback = MagicMock()
                coordinator.device = None

                with patch.object(
                    coordinator, "_refine_capabilities_from_device_state", AsyncMock()
                ):
                    await coordinator._create_cloud_device(
                        device_info=MagicMock(),
                        mqtt_credentials={
                            "mqtt_password": "pw",
                        },
                        cloud_credentials={
                            "cloud_host": None,
                            "cloud_credentials": {},
                        },
                    )

            _, kwargs = mock_device_class.call_args
            assert kwargs.get("mqtt_client_id") == expected_id
            assert len(kwargs["mqtt_client_id"]) == 23

    @pytest.mark.asyncio
    async def test_async_setup_manual_device_passes_mqtt_client_id(self):
        """_async_setup_manual_device passes a 23-char sha256(ha_uuid+serial) client ID."""
        import hashlib

        ha_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        serial = "TEST-MANUAL-001"
        expected_id = hashlib.sha256(f"{ha_uuid}{serial}".encode()).hexdigest()[:23]

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
            mock_hass = MagicMock()
            coordinator.hass = mock_hass
            coordinator._device_capabilities = []
            coordinator._device_category = ["fan"]

            mock_config_entry = MagicMock()
            mock_config_entry.data = {
                CONF_SERIAL_NUMBER: serial,
                CONF_DISCOVERY_METHOD: DISCOVERY_MANUAL,
                CONF_CREDENTIAL: "test_cred",
                "mqtt_prefix": "475",
                "hostname": "192.168.1.50",
                "device_category": ["fan"],
                "capabilities": [],
                "device_type": "438",
            }
            coordinator.config_entry = mock_config_entry

            mock_device = MagicMock()

            with (
                patch(
                    "custom_components.hass_dyson.coordinator.ha_instance_id.async_get",
                    return_value=ha_uuid,
                ),
                patch(
                    "custom_components.hass_dyson.coordinator.DysonDevice",
                    return_value=mock_device,
                ) as mock_device_class,
            ):
                mock_device.connect = AsyncMock(return_value=True)
                mock_device.set_firmware_version = MagicMock()
                mock_device.add_environmental_callback = MagicMock()
                mock_device.add_message_callback = MagicMock()
                coordinator.device = None

                await coordinator._async_setup_manual_device()

            _, kwargs = mock_device_class.call_args
            assert kwargs.get("mqtt_client_id") == expected_id
            assert len(kwargs["mqtt_client_id"]) == 23

    def test_mqtt_client_id_unique_per_ha_instance(self):
        """Different HA instance UUIDs produce different client IDs for the same device."""
        import hashlib

        serial = "SHARED-DEVICE-001"
        ha_uuid_a = "aaaaaaaa-0000-0000-0000-000000000001"
        ha_uuid_b = "bbbbbbbb-0000-0000-0000-000000000002"

        id_a = hashlib.sha256(f"{ha_uuid_a}{serial}".encode()).hexdigest()[:23]
        id_b = hashlib.sha256(f"{ha_uuid_b}{serial}".encode()).hexdigest()[:23]

        assert id_a != id_b
        assert len(id_a) == 23
        assert len(id_b) == 23

    def test_mqtt_client_id_stable_across_restarts(self):
        """Same HA UUID + serial always produces the same client ID."""
        import hashlib

        serial = "STABLE-DEVICE-001"
        ha_uuid = "12345678-abcd-ef01-2345-6789abcdef01"
        expected = hashlib.sha256(f"{ha_uuid}{serial}".encode()).hexdigest()[:23]

        for _ in range(5):
            result = hashlib.sha256(f"{ha_uuid}{serial}".encode()).hexdigest()[:23]
            assert result == expected


class TestBleCoordinatorShutdownCleanup:
    """Cancelling our own lifecycle task must not skip teardown.

    Awaiting a task we just cancelled raises CancelledError by design.  Letting
    that propagate out of async_shutdown skipped the BLE disconnect (no push
    unsubscribe, no AppActiveStatus INACTIVE) and aborted async_unload_entry
    before it could drop the entry data.
    """

    @staticmethod
    def _coordinator(cls):
        import asyncio as _asyncio
        from unittest.mock import AsyncMock, MagicMock, patch

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            entry = MagicMock()
            entry.data = {"serial_number": "7RD-EU-TEST0000X"}
            coord = cls(MagicMock(), entry)
        coord._stop_event = _asyncio.Event()
        coord._unsub_event = MagicMock()
        coord.ble_device = MagicMock()
        coord.ble_device.disconnect = AsyncMock()
        return coord

    @pytest.mark.asyncio
    async def test_vacuum_shutdown_disconnects_after_cancelling(self):
        import asyncio as _asyncio

        from custom_components.hass_dyson.coordinator import (
            DysonBLEVacuumDataUpdateCoordinator,
        )

        coord = self._coordinator(DysonBLEVacuumDataUpdateCoordinator)

        async def _never_ends():
            await _asyncio.sleep(3600)

        coord._ble_task = _asyncio.ensure_future(_never_ends())
        await _asyncio.sleep(0)

        await coord.async_shutdown()  # must not raise CancelledError

        coord.ble_device.disconnect.assert_awaited_once()
        assert coord._unsub_event is None
        assert coord._ble_task is None

    @pytest.mark.asyncio
    async def test_light_shutdown_disconnects_after_cancelling(self):
        import asyncio as _asyncio

        from custom_components.hass_dyson.coordinator import (
            DysonBLEDataUpdateCoordinator,
        )

        coord = self._coordinator(DysonBLEDataUpdateCoordinator)

        async def _never_ends():
            await _asyncio.sleep(3600)

        coord._ble_task = _asyncio.ensure_future(_never_ends())
        await _asyncio.sleep(0)

        await coord.async_shutdown()

        coord.ble_device.disconnect.assert_awaited_once()
        assert coord._unsub_event is None

    @pytest.mark.asyncio
    async def test_shutdown_is_safe_with_no_task(self):
        from custom_components.hass_dyson.coordinator import (
            DysonBLEVacuumDataUpdateCoordinator,
        )

        coord = self._coordinator(DysonBLEVacuumDataUpdateCoordinator)
        coord._ble_task = None
        await coord.async_shutdown()
        coord.ble_device.disconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_vacuum_lifecycle_warns_once_per_outage(self, caplog, monkeypatch):
        """Repeated connect failures warn once, then debug, then info on recovery."""
        import logging
        from unittest.mock import AsyncMock, MagicMock

        from custom_components.hass_dyson import const
        from custom_components.hass_dyson.coordinator import (
            DysonBLEVacuumDataUpdateCoordinator,
        )

        monkeypatch.setattr(const, "BLE_VACUUM_RECONNECT_DELAYS", [0])
        coord = self._coordinator(DysonBLEVacuumDataUpdateCoordinator)
        coord._update_device_registry = MagicMock()
        coord.ble_device.is_connected = False
        calls = 0

        async def _connect():
            nonlocal calls
            calls += 1
            if calls <= 3:
                raise RuntimeError("proxy timeout")
            coord._stop_event.set()

        coord.ble_device.connect_and_authenticate = AsyncMock(side_effect=_connect)
        caplog.set_level(logging.DEBUG, logger="custom_components.hass_dyson")
        await coord._ble_lifecycle_task()

        errors = [r for r in caplog.records if "connection error" in r.getMessage()]
        assert [r.levelno for r in errors] == [
            logging.WARNING,
            logging.DEBUG,
            logging.DEBUG,
        ]
        assert any(
            r.levelno == logging.INFO and "reconnected" in r.getMessage()
            for r in caplog.records
        )

    @pytest.mark.asyncio
    async def test_vacuum_lifecycle_does_not_rewarn_logged_connect_error(
        self, caplog, monkeypatch
    ):
        """A _BleConnectError was already warned by the device: log it at debug."""
        import logging
        from unittest.mock import AsyncMock, MagicMock

        from custom_components.hass_dyson import const
        from custom_components.hass_dyson.ble_vacuum import _BleConnectError
        from custom_components.hass_dyson.coordinator import (
            DysonBLEVacuumDataUpdateCoordinator,
        )

        monkeypatch.setattr(const, "BLE_VACUUM_RECONNECT_DELAYS", [0])
        coord = self._coordinator(DysonBLEVacuumDataUpdateCoordinator)
        coord._update_device_registry = MagicMock()
        coord.ble_device.is_connected = False
        calls = 0

        async def _connect():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise _BleConnectError("not connectable")
            coord._stop_event.set()

        coord.ble_device.connect_and_authenticate = AsyncMock(side_effect=_connect)
        caplog.set_level(logging.DEBUG, logger="custom_components.hass_dyson")
        await coord._ble_lifecycle_task()

        errors = [r for r in caplog.records if "connection error" in r.getMessage()]
        assert [r.levelno for r in errors] == [logging.DEBUG]


class TestBleCoordinatorMacResolvedPersistence:
    """A rediscovered BLE MAC (address rotation) must be persisted to the entry.

    Otherwise every restart repeats the same failed lookup against the
    now-stale MAC captured at initial setup (see issue #453).
    """

    @staticmethod
    def _coordinator(cls):
        from unittest.mock import MagicMock, patch

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            hass = MagicMock()
            entry = MagicMock()
            entry.data = {
                "serial_number": "7RD-EU-TEST0000X",
                "ble_mac": "AA:BB:CC:DD:EE:FF",
            }
            coord = cls(hass, entry)
        coord.hass = hass
        return coord

    def test_light_coordinator_persists_new_mac(self):
        from custom_components.hass_dyson.const import CONF_BLE_MAC
        from custom_components.hass_dyson.coordinator import (
            DysonBLEDataUpdateCoordinator,
        )

        coord = self._coordinator(DysonBLEDataUpdateCoordinator)
        coord._on_ble_mac_resolved("11:22:33:44:55:66")

        coord.hass.config_entries.async_update_entry.assert_called_once()
        args, kwargs = coord.hass.config_entries.async_update_entry.call_args
        assert args[0] is coord._config_entry
        assert kwargs["data"][CONF_BLE_MAC] == "11:22:33:44:55:66"

    def test_vacuum_coordinator_persists_new_mac(self):
        from custom_components.hass_dyson.const import CONF_BLE_MAC
        from custom_components.hass_dyson.coordinator import (
            DysonBLEVacuumDataUpdateCoordinator,
        )

        coord = self._coordinator(DysonBLEVacuumDataUpdateCoordinator)
        coord._on_ble_mac_resolved("11:22:33:44:55:66")

        coord.hass.config_entries.async_update_entry.assert_called_once()
        args, kwargs = coord.hass.config_entries.async_update_entry.call_args
        assert args[0] is coord._config_entry
        assert kwargs["data"][CONF_BLE_MAC] == "11:22:33:44:55:66"


class TestBleCoordinatorCloudFirmwarePersistence:
    """Cloud firmware must survive the next BLE push.

    A BLE payload carries only BLE state, so publishing it verbatim replaced
    coordinator.data and dropped the cloud fields.  Pushes arrive every few
    seconds while the cloud is re-checked every 12 hours, so the update entity
    fell back to unknown almost immediately and stayed there for half a day.
    """

    @staticmethod
    def _coordinator():
        from unittest.mock import MagicMock, patch

        from custom_components.hass_dyson.coordinator import (
            DysonBLEVacuumDataUpdateCoordinator,
        )

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            entry = MagicMock()
            entry.data = {"serial_number": "7RD-EU-TEST0000X"}
            coord = DysonBLEVacuumDataUpdateCoordinator(MagicMock(), entry)
        coord.data = {}
        published = {}

        def _capture(new):
            published.clear()
            published.update(new)
            coord.data = dict(new)

        coord.async_set_updated_data = _capture
        return coord, published

    def test_ble_push_keeps_the_published_cloud_fields(self):
        coord, published = self._coordinator()
        coord._cloud_firmware = {
            "cloud_firmware_version": "SVC0PS.50.02.013.0002",
            "cloud_new_version_available": True,
            "cloud_pending_version": "2.14.0",
        }
        coord._publish_cloud_firmware()
        assert published["cloud_pending_version"] == "2.14.0"

        # A routine battery push: BLE state only, no cloud keys.
        coord._handle_state_update(
            {"serial_number": "7RD-EU-TEST0000X", "attributes": {"battery_level": 42}}
        )
        assert published["attributes"] == {"battery_level": 42}
        assert published["cloud_pending_version"] == "2.14.0"
        assert published["cloud_new_version_available"] is True

    def test_ble_push_without_cloud_data_is_unchanged(self):
        coord, published = self._coordinator()
        coord._cloud_firmware = {}
        coord._handle_state_update(
            {"serial_number": "7RD-EU-TEST0000X", "attributes": {"battery_level": 42}}
        )
        assert published == {"attributes": {"battery_level": 42}}


class TestBleCoordinatorCloudFirmwareExpiry:
    """A cloud answer must not outlive the account that produced it.

    The result is cached and, since it is merged into every BLE push, it would
    otherwise be republished forever — still reporting "up to date" days after
    the lookup stopped working or the account was deleted.  Withdrawing it lets
    latest_version fall back to the BLE staged build, or to unknown.
    """

    @staticmethod
    def _coordinator():
        from unittest.mock import MagicMock, patch

        from custom_components.hass_dyson.coordinator import (
            DysonBLEVacuumDataUpdateCoordinator,
        )

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            entry = MagicMock()
            entry.data = {"serial_number": "7RD-EU-TEST0000X"}
            coord = DysonBLEVacuumDataUpdateCoordinator(MagicMock(), entry)
        coord.data = {}

        def _capture(new):
            coord.data = dict(new)

        coord.async_set_updated_data = _capture
        return coord

    ANSWER = {
        "cloud_firmware_version": "SVC0PS.50.02.013.0002",
        "cloud_new_version_available": False,
        "cloud_pending_version": None,
        "cloud_auto_update_enabled": True,
    }

    @pytest.mark.asyncio
    async def test_account_removal_withdraws_the_cached_answer(self):
        from unittest.mock import MagicMock

        coord = self._coordinator()
        coord._cloud_firmware = dict(self.ANSWER)
        coord._publish_cloud_firmware()
        assert (
            coord.data["cloud_firmware_version"]
            == self.ANSWER["cloud_firmware_version"]
        )

        # The account is deleted: no candidates remain.
        coord.hass = MagicMock()
        coord._candidate_account_entries = MagicMock(return_value=[])
        await coord._async_maybe_refresh_cloud_firmware(force=True)
        coord._publish_cloud_firmware()

        assert coord._cloud_firmware == {}
        for key in self.ANSWER:
            assert key not in coord.data, f"{key} outlived its account"

    @pytest.mark.asyncio
    async def test_failed_lookup_withdraws_the_cached_answer(self):
        from unittest.mock import AsyncMock, MagicMock

        coord = self._coordinator()
        coord._cloud_firmware = dict(self.ANSWER)
        coord._publish_cloud_firmware()
        assert "cloud_firmware_version" in coord.data

        # Account still configured, but the lookup no longer answers.
        coord.hass = MagicMock()
        coord._candidate_account_entries = MagicMock(return_value=[MagicMock()])
        coord._async_fetch_cloud_firmware = AsyncMock(return_value=None)
        await coord._async_maybe_refresh_cloud_firmware(force=True)
        coord._publish_cloud_firmware()

        assert coord._cloud_firmware == {}
        assert "cloud_firmware_version" not in coord.data

    @pytest.mark.asyncio
    async def test_withdrawal_keeps_unrelated_ble_state(self):
        from unittest.mock import MagicMock

        coord = self._coordinator()
        coord.data = {"attributes": {"battery_level": 42}}
        coord._cloud_firmware = dict(self.ANSWER)
        coord._publish_cloud_firmware()

        coord.hass = MagicMock()
        coord._candidate_account_entries = MagicMock(return_value=[])
        await coord._async_maybe_refresh_cloud_firmware(force=True)
        coord._publish_cloud_firmware()

        assert coord.data == {"attributes": {"battery_level": 42}}

    def test_withdrawal_is_a_no_op_when_nothing_was_published(self):
        coord = self._coordinator()
        coord.data = {"attributes": {"battery_level": 42}}
        published = []
        coord.async_set_updated_data = lambda new: published.append(new)
        coord._cloud_firmware = {}
        coord._publish_cloud_firmware()
        assert published == []


class TestBleVacuumLowPower:
    """Exercise sleep, wake and on-demand writes without BLE hardware."""

    @staticmethod
    def coordinator():
        from unittest.mock import AsyncMock, MagicMock, patch

        from custom_components.hass_dyson.const import (
            BLE_VACUUM_ATTR_CHARGER_PRESENT,
            BLE_VACUUM_ATTR_CLEANING_SESSION_ACTIVE,
        )
        from custom_components.hass_dyson.coordinator import (
            DysonBLEVacuumDataUpdateCoordinator,
        )

        entry = MagicMock()
        entry.data = {"serial_number": "7RD-EU-TEST0000X"}
        entry.options = {"ble_vacuum_low_power": True, "ble_vacuum_poll_minutes": 0}
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coord = DysonBLEVacuumDataUpdateCoordinator(MagicMock(), entry)
        coord.hass = MagicMock()
        coord.async_update_listeners = MagicMock()
        coord.async_set_updated_data = MagicMock()
        coord._update_device_registry = MagicMock()
        device = MagicMock()
        device.mac_address = "AA:BB:CC:DD:EE:FF"
        device.is_connected = True
        device.state.attributes = {
            "charger_present": False,
            "session_active": "inactive",
        }
        device.received = {
            BLE_VACUUM_ATTR_CHARGER_PRESENT,
            BLE_VACUUM_ATTR_CLEANING_SESSION_ACTIVE,
        }
        device.has_session_attribute.side_effect = lambda attr: attr in device.received

        async def connect():
            device.is_connected = True

        async def disconnect():
            device.is_connected = False

        device.connect_and_authenticate = AsyncMock(side_effect=connect)
        device.disconnect = AsyncMock(side_effect=disconnect)
        device.poll_state = AsyncMock()
        device.write_attribute = AsyncMock(return_value=True)
        coord.ble_device = device
        return coord

    def test_idle_requires_both_current_session_attributes(self):
        from custom_components.hass_dyson.const import (
            BLE_VACUUM_ATTR_CHARGER_PRESENT,
        )

        coord = self.coordinator()
        device = coord.ble_device
        assert coord._current_session_is_idle()
        device.received.remove(BLE_VACUUM_ATTR_CHARGER_PRESENT)
        assert not coord._current_session_is_idle()
        device.received.add(BLE_VACUUM_ATTR_CHARGER_PRESENT)
        device.state.attributes["charger_present"] = True
        assert not coord._current_session_is_idle()
        device.state.attributes["charger_present"] = False
        device.state.attributes["session_active"] = "active"
        assert not coord._current_session_is_idle()
        device.state.attributes["session_active"] = "unknown"
        assert not coord._current_session_is_idle()

    @pytest.mark.asyncio
    async def test_idle_disconnects_without_reconnect_loop(self, monkeypatch):
        import asyncio

        from custom_components.hass_dyson import const

        monkeypatch.setattr(const, "BLE_VACUUM_IDLE_GRACE", 0.02)
        coord = self.coordinator()
        task = asyncio.create_task(coord._low_power_lifecycle_task())
        await asyncio.sleep(0.08)
        assert coord.intentionally_sleeping
        assert coord.connection_state == "sleeping"
        coord.ble_device.disconnect.assert_awaited_once()
        coord.ble_device.connect_and_authenticate.assert_not_awaited()
        coord._stop_event.set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    @pytest.mark.asyncio
    async def test_activity_cancels_idle_grace(self, monkeypatch):
        import asyncio

        from custom_components.hass_dyson import const

        monkeypatch.setattr(const, "BLE_VACUUM_IDLE_GRACE", 0.08)
        coord = self.coordinator()
        task = asyncio.create_task(coord._low_power_lifecycle_task())
        await asyncio.sleep(0.03)
        coord.ble_device.state.attributes["session_active"] = "active"
        coord._handle_state_update({"attributes": coord.ble_device.state.attributes})
        await asyncio.sleep(0.1)
        assert not coord.intentionally_sleeping
        coord.ble_device.disconnect.assert_not_awaited()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    def test_advertisement_gap_cooldown_and_address_rotation(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        coord = self.coordinator()
        coord._sleeping = True
        coord._sleep_started = 100.0
        info = SimpleNamespace(address="AA:BB:CC:DD:EE:FF", name=None)
        with patch("custom_components.hass_dyson.coordinator.time") as clock:
            clock.monotonic.return_value = 150.0
            coord._handle_advertisement(info, None)
            assert not coord._advertisement_wake
            clock.monotonic.return_value = 269.0
            coord._handle_advertisement(info, None)
            assert not coord._advertisement_wake
            clock.monotonic.return_value = 390.0
            coord._handle_advertisement(info, None)
            assert coord._advertisement_wake
            coord._advertisement_wake = False
            clock.monotonic.return_value = 511.0
            coord._handle_advertisement(info, None)
            assert not coord._advertisement_wake
            clock.monotonic.return_value = 700.0
            rotated = SimpleNamespace(
                address="11:22:33:44:55:66", name=coord.serial_number
            )
            coord._handle_advertisement(rotated, None)
            assert coord._advertisement_wake
            assert coord.ble_device.mac_address == rotated.address
            coord.hass.config_entries.async_update_entry.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("fresh", [True, False])
    async def test_poll_requires_recent_advertisement(self, fresh, monkeypatch):
        import asyncio
        import time

        from custom_components.hass_dyson import const

        monkeypatch.setattr(const, "BLE_VACUUM_IDLE_GRACE", 10.0)
        coord = self.coordinator()
        coord._poll_seconds = 0.02
        coord._sleeping = True
        coord.ble_device.is_connected = False
        coord._last_advertisement = time.monotonic() - (1 if fresh else 1000)
        task = asyncio.create_task(coord._low_power_lifecycle_task())
        await asyncio.sleep(0.06)
        if fresh:
            coord.ble_device.connect_and_authenticate.assert_awaited_once()
            assert coord.connection_state == "connected"
        else:
            coord.ble_device.connect_and_authenticate.assert_not_awaited()
            assert coord.intentionally_sleeping
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    @pytest.mark.asyncio
    async def test_failed_sleep_wake_does_not_enter_retry_loop(self):
        import asyncio
        import time
        from unittest.mock import AsyncMock

        coord = self.coordinator()
        coord._sleeping = True
        coord.ble_device.is_connected = False
        coord._last_advertisement = time.monotonic()
        coord._advertisement_wake = True
        coord.ble_device.connect_and_authenticate = AsyncMock(
            side_effect=RuntimeError("unreachable")
        )
        task = asyncio.create_task(coord._low_power_lifecycle_task())
        await asyncio.sleep(0.05)
        coord.ble_device.connect_and_authenticate.assert_awaited_once()
        assert coord.intentionally_sleeping
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    @pytest.mark.asyncio
    async def test_unexpected_disconnect_retries(self, monkeypatch):
        import asyncio
        from unittest.mock import AsyncMock

        from custom_components.hass_dyson import const

        monkeypatch.setattr(const, "BLE_VACUUM_RECONNECT_DELAYS", [0.01])
        coord = self.coordinator()
        coord.ble_device.is_connected = False
        coord.ble_device.connect_and_authenticate = AsyncMock(
            side_effect=RuntimeError("unreachable")
        )
        task = asyncio.create_task(coord._low_power_lifecycle_task())
        await asyncio.sleep(0.05)
        assert coord.ble_device.connect_and_authenticate.await_count >= 2
        assert not coord.intentionally_sleeping
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    @pytest.mark.asyncio
    async def test_shutdown_unregisters_callback_and_waits_for_write(self):
        import asyncio
        from unittest.mock import AsyncMock, MagicMock

        coord = self.coordinator()
        coord._unsub_advertisements = MagicMock()
        entered = asyncio.Event()
        release = asyncio.Event()

        async def write(_attr, _value):
            entered.set()
            await release.wait()
            return True

        coord.ble_device.write_attribute = AsyncMock(side_effect=write)
        write_task = asyncio.create_task(coord.async_write_attribute(b"\x01", b"\x01"))
        await entered.wait()
        shutdown_task = asyncio.create_task(coord.async_shutdown())
        await asyncio.sleep(0)
        coord.ble_device.disconnect.assert_not_awaited()
        release.set()
        assert await write_task
        await shutdown_task
        coord.ble_device.disconnect.assert_awaited_once()
        assert coord._unsub_advertisements is None

    @pytest.mark.asyncio
    async def test_shutdown_during_connect_prevents_new_write(self):
        import asyncio
        from unittest.mock import AsyncMock

        from homeassistant.exceptions import HomeAssistantError

        coord = self.coordinator()
        coord._sleeping = True
        coord.ble_device.is_connected = False
        entered = asyncio.Event()
        release = asyncio.Event()

        async def connect():
            entered.set()
            await release.wait()
            coord.ble_device.is_connected = True

        coord.ble_device.connect_and_authenticate = AsyncMock(side_effect=connect)
        write_task = asyncio.create_task(coord.async_write_attribute(b"\x01", b"\x01"))
        await entered.wait()
        shutdown_task = asyncio.create_task(coord.async_shutdown())
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(HomeAssistantError):
            await write_task
        await shutdown_task
        coord.ble_device.write_attribute.assert_not_awaited()
        coord.ble_device.disconnect.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_setup_registers_fresh_connectable_advertisements(self):
        import asyncio
        import sys
        from unittest.mock import AsyncMock, MagicMock, call, patch, sentinel

        import homeassistant.components as components

        bluetooth = MagicMock()
        bluetooth.BluetoothScanningMode.PASSIVE = sentinel.passive
        bluetooth.BluetoothCallbackReplay.DISABLED = sentinel.disabled
        coord = self.coordinator()
        coord._config_entry.data["ble_mac"] = "AA:BB:CC:DD:EE:FF"
        coord.hass.async_create_background_task.side_effect = lambda coro, name: (
            asyncio.create_task(coro, name=name)
        )
        coord.hass.async_create_task.side_effect = lambda coro: asyncio.create_task(
            coro
        )
        coord._async_cloud_firmware_tick = AsyncMock()
        cancel_advertisements = MagicMock()
        cancel_address = MagicMock()
        cancel_rotated_address = MagicMock()
        cancel_firmware = MagicMock()
        with (
            patch.dict(sys.modules, {"homeassistant.components.bluetooth": bluetooth}),
            patch.object(components, "bluetooth", bluetooth, create=True),
            patch.object(
                bluetooth,
                "async_register_callback",
                side_effect=[
                    cancel_advertisements,
                    cancel_address,
                    cancel_rotated_address,
                ],
            ) as register,
            patch(
                "homeassistant.helpers.event.async_track_time_interval",
                return_value=cancel_firmware,
            ),
            patch(
                "custom_components.hass_dyson.ble_vacuum.DysonBleVacuumDevice"
            ) as device_class,
        ):
            device_class.return_value = coord.ble_device
            await coord.async_setup()
            register.assert_has_calls(
                [
                    call(
                        coord.hass,
                        coord._handle_advertisement,
                        {"local_name": coord.serial_number},
                        sentinel.passive,
                        replay=sentinel.disabled,
                    ),
                    call(
                        coord.hass,
                        coord._handle_advertisement,
                        {"address": "AA:BB:CC:DD:EE:FF"},
                        sentinel.passive,
                        replay=sentinel.disabled,
                    ),
                ]
            )
            from types import SimpleNamespace

            coord._handle_advertisement(
                SimpleNamespace(address="11:22:33:44:55:66", name=coord.serial_number),
                None,
            )
            cancel_address.assert_called_once()
            register.assert_called_with(
                coord.hass,
                coord._handle_advertisement,
                {"address": "11:22:33:44:55:66"},
                sentinel.passive,
                replay=sentinel.disabled,
            )
            await coord.async_shutdown()
        cancel_advertisements.assert_called_once()
        cancel_address.assert_called_once()
        cancel_rotated_address.assert_called_once()
        cancel_firmware.assert_called_once()

    @pytest.mark.asyncio
    async def test_concurrent_writes_share_connection(self):
        import asyncio
        from unittest.mock import AsyncMock

        coord = self.coordinator()
        coord._sleeping = True
        coord.ble_device.is_connected = False

        async def connect():
            await asyncio.sleep(0.01)
            coord.ble_device.is_connected = True

        coord.ble_device.connect_and_authenticate = AsyncMock(side_effect=connect)
        assert await asyncio.gather(
            coord.async_write_attribute(b"\x01", b"\x01"),
            coord.async_write_attribute(b"\x02", b"\x00"),
        ) == [True, True]
        coord.ble_device.connect_and_authenticate.assert_awaited_once()
        assert coord.ble_device.write_attribute.await_count == 2
        assert not coord.intentionally_sleeping

    @pytest.mark.asyncio
    async def test_write_failures_are_reported(self):
        from unittest.mock import AsyncMock

        from homeassistant.exceptions import HomeAssistantError

        coord = self.coordinator()
        coord._sleeping = True
        coord.ble_device.is_connected = False
        coord.ble_device.connect_and_authenticate = AsyncMock(
            side_effect=RuntimeError("unreachable")
        )
        with pytest.raises(HomeAssistantError):
            await coord.async_write_attribute(b"\x01", b"\x01")
        assert coord.intentionally_sleeping
        coord.ble_device.write_attribute.assert_not_awaited()
        coord.ble_device.is_connected = True
        coord.ble_device.write_attribute.return_value = False
        with pytest.raises(HomeAssistantError):
            await coord.async_write_attribute(b"\x01", b"\x01")
