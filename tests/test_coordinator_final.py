"""Test coordinator device communication logic."""

from enum import Enum
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.hass_dyson.const import (
    CONF_COUNTRY,
    CONF_CREDENTIAL,
    CONF_CULTURE,
    CONF_DEVICE_NAME,
    CONF_DISCOVERY_METHOD,
    CONF_MQTT_PREFIX,
    CONF_SERIAL_NUMBER,
    DISCOVERY_CLOUD,
    DISCOVERY_MANUAL,
    DISCOVERY_STICKER,
)
from custom_components.hass_dyson.coordinator import (
    DysonCloudAccountCoordinator,
    DysonDataUpdateCoordinator,
)


class ConnectionCategory(Enum):
    """Test enum matching the cloud API representation."""

    NON_CONNECTED = "nonConnected"
    BLE = "lecOnly"


@pytest.mark.parametrize("category", ["nonConnected", ConnectionCategory.NON_CONNECTED])
def test_non_connected_device_never_supports_mqtt(category):
    """Reject non-connected devices even if cloud configuration is populated."""
    device = SimpleNamespace(
        connection_category=category, connected_configuration=object()
    )
    coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
    assert not coordinator._device_has_mqtt_support(device)


@pytest.mark.asyncio
@pytest.mark.parametrize("auto_add", [True, False])
@pytest.mark.parametrize("category", ["nonConnected", ConnectionCategory.NON_CONNECTED])
async def test_cloud_polling_skips_non_connected_devices(auto_add, category):
    """Polls retain diagnostics but only create flows for connectable devices."""
    coordinator = DysonCloudAccountCoordinator.__new__(DysonCloudAccountCoordinator)
    coordinator.hass = MagicMock()
    coordinator.config_entry = MagicMock()
    coordinator.config_entry.data = {
        "poll_for_devices": True,
        "auto_add_devices": auto_add,
    }
    coordinator._email = "test@example.com"
    coordinator._last_known_devices = set()
    non_connected = SimpleNamespace(
        serial_number="NONCONNECTED", connection_category=category
    )
    ble = SimpleNamespace(
        serial_number="BLE", connection_category=ConnectionCategory.BLE
    )
    wifi = SimpleNamespace(serial_number="WIFI", connection_category="wifiOnly")
    coordinator._fetch_cloud_devices = AsyncMock(
        return_value=[non_connected, ble, wifi]
    )
    coordinator._create_device_entry = AsyncMock()
    coordinator._create_discovery_flow = AsyncMock()
    coordinator._create_ble_discovery_flow = AsyncMock()

    result = await coordinator._async_update_data()

    assert {d["serial_number"] for d in result["devices"]} == {
        "NONCONNECTED",
        "BLE",
        "WIFI",
    }
    coordinator._create_ble_discovery_flow.assert_awaited_once_with(ble)
    selected = (
        coordinator._create_device_entry
        if auto_add
        else coordinator._create_discovery_flow
    )
    selected.assert_awaited_once_with(wifi)
    assert coordinator._last_known_devices == {"BLE", "WIFI"}

    # A device that becomes connectable is discovered on a subsequent poll.
    non_connected.connection_category = "lecOnly"
    await coordinator._async_update_data()
    coordinator._create_ble_discovery_flow.assert_awaited_with(non_connected)

    non_connected.connection_category = "nonConnected"
    await coordinator._async_update_data()
    assert "NONCONNECTED" not in coordinator._last_known_devices
    non_connected.connection_category = "lecOnly"
    await coordinator._async_update_data()
    assert coordinator._create_ble_discovery_flow.await_count == 3


def test_cloud_coordinator_ignores_stored_non_connected_devices():
    """Stored unsupported devices do not prevent later discovery if connectable."""
    entry = MagicMock()
    entry.data = {
        "devices": [
            {"serial_number": "NONCONNECTED", "connection_category": "nonConnected"},
            {"serial_number": "BLE", "connection_category": "lecOnly"},
        ]
    }
    with patch(
        "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
    ):
        coordinator = DysonCloudAccountCoordinator(MagicMock(), entry)
    assert coordinator._last_known_devices == {"BLE"}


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
        CONF_SERIAL_NUMBER: "VS6-EU-HJA1234A",
        "email": "test@example.com",
        "auth_token": "test_auth_token_123",
        CONF_COUNTRY: "US",
        CONF_CULTURE: "en-US",
    }
    return config_entry


@pytest.fixture
def mock_config_entry_cloud_cn():
    """Mock config entry for cloud discovery in CN region."""
    config_entry = MagicMock()
    config_entry.data = {
        CONF_DISCOVERY_METHOD: DISCOVERY_CLOUD,
        CONF_SERIAL_NUMBER: "VS6-CN-ABC1234A",
        "email": "+8613800000000",
        "auth_token": "test_auth_token_cn_456",
        CONF_COUNTRY: "CN",
        CONF_CULTURE: "zh-CN",
    }
    return config_entry


@pytest.fixture
def mock_config_entry_sticker():
    """Mock config entry for sticker discovery."""
    config_entry = MagicMock()
    config_entry.data = {
        CONF_DISCOVERY_METHOD: DISCOVERY_STICKER,
        CONF_SERIAL_NUMBER: "VS6-EU-HJA1234A",
        CONF_CREDENTIAL: "devicepassword",
        "hostname": "192.168.1.100",
        "capabilities": ["environmental_data", "oscillation"],
        "device_category": "fan",
    }
    return config_entry


@pytest.fixture
def mock_config_entry_manual():
    """Mock config entry for manual discovery."""
    config_entry = MagicMock()
    config_entry.data = {
        CONF_DISCOVERY_METHOD: DISCOVERY_MANUAL,
        CONF_SERIAL_NUMBER: "VS6-EU-HJA1234A",
        CONF_CREDENTIAL: "device_password",
        CONF_MQTT_PREFIX: "438/VS6-EU-HJA1234A",
        CONF_DEVICE_NAME: "Living Room Fan",
        "hostname": "192.168.1.100",
        "device_type": "438",
        "device_category": ["ec"],
        "capabilities": ["environmental_data", "oscillation"],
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
        mock_device_info.serial = "VS6-EU-HJA1234A"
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
        assert devices[0].serial == "VS6-EU-HJA1234A"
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
    async def test_authenticate_cloud_client_with_password(self):
        """Test cloud client authentication with username/password."""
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


# ============================================================================
# ENHANCED COORDINATOR TESTS - From test_coordinator_comprehensive_enhanced.py
# ============================================================================


class TestDysonDataUpdateCoordinatorBasicProperties:
    """Test coordinator basic properties and initialization."""

    @pytest.mark.asyncio
    async def test_initialization(self, mock_hass, mock_config_entry_cloud):
        """Test coordinator initialization."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        assert coordinator.config_entry == mock_config_entry_cloud
        assert coordinator.device is None
        assert coordinator.device_capabilities == []
        assert coordinator.device_category == []
        assert coordinator.device_type == ""
        assert coordinator.firmware_version == "Unknown"
        assert coordinator.firmware_auto_update_enabled is False
        assert coordinator.firmware_latest_version is None
        assert coordinator.firmware_update_in_progress is False

    @pytest.mark.asyncio
    async def test_serial_number_from_config(self, mock_hass, mock_config_entry_cloud):
        """Test serial number property from config entry."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        assert coordinator.serial_number == "VS6-EU-HJA1234A"

    @pytest.mark.asyncio
    async def test_serial_number_fallback(self, mock_hass):
        """Test serial number fallback behavior."""
        config_entry = MagicMock()
        config_entry.data = {CONF_SERIAL_NUMBER: "FALLBACK123"}

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, config_entry)
            # Set required attributes manually after patching parent __init__
            coordinator.config_entry = config_entry

        assert coordinator.serial_number == "FALLBACK123"

    @pytest.mark.asyncio
    async def test_device_name_from_config(self, mock_hass, mock_config_entry_manual):
        """Test device name from config entry."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(
                mock_hass, mock_config_entry_manual
            )

        assert coordinator.device_name == "Living Room Fan"

    @pytest.mark.asyncio
    async def test_device_name_fallback(self, mock_hass, mock_config_entry_cloud):
        """Test device name fallback to serial number."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        assert coordinator.device_name == "Dyson VS6-EU-HJA1234A"

    @pytest.mark.asyncio
    async def test_firmware_auto_update_enabled_property(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test firmware auto update enabled property."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)
            coordinator._firmware_auto_update_enabled = True

        assert coordinator.firmware_auto_update_enabled is True


class TestDysonDataUpdateCoordinatorConnectionType:
    """Test connection type logic."""

    @pytest.mark.asyncio
    async def test_get_effective_connection_type_device_specific(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test getting device-specific connection type."""
        mock_config_entry_cloud.data["connection_type"] = "cloud_only"

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        connection_type = coordinator._get_effective_connection_type()
        assert connection_type == "cloud_only"

    @pytest.mark.asyncio
    async def test_get_effective_connection_type_from_parent(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test getting connection type from parent account entry."""
        mock_config_entry_cloud.data["parent_entry_id"] = "parent_123"

        # Mock parent account entry
        parent_entry = MagicMock()
        parent_entry.entry_id = "parent_123"
        parent_entry.data = {"connection_type": "local_cloud_fallback"}

        mock_hass.config_entries.async_entries.return_value = [parent_entry]

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        connection_type = coordinator._get_effective_connection_type()
        assert connection_type == "local_cloud_fallback"

    @pytest.mark.asyncio
    async def test_get_effective_connection_type_default(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test default connection type fallback."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        connection_type = coordinator._get_effective_connection_type()
        assert connection_type == "local_cloud_fallback"

    @pytest.mark.asyncio
    async def test_get_effective_connection_type_exception_handling(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test exception handling in connection type retrieval."""
        mock_config_entry_cloud.data["parent_entry_id"] = "parent_123"
        mock_hass.config_entries.async_entries.side_effect = Exception("Config error")

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        connection_type = coordinator._get_effective_connection_type()
        assert connection_type == "local_cloud_fallback"


class TestDysonDataUpdateCoordinatorDeviceSetup:
    """Test device setup methods."""

    @pytest.mark.asyncio
    async def test_async_setup_device_cloud(self, mock_hass, mock_config_entry_cloud):
        """Test async setup device with cloud discovery."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        with patch.object(coordinator, "_async_setup_cloud_device") as mock_setup_cloud:
            await coordinator._async_setup_device()
            mock_setup_cloud.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_setup_device_manual(self, mock_hass, mock_config_entry_manual):
        """Test async setup device with manual discovery."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(
                mock_hass, mock_config_entry_manual
            )

        with patch.object(
            coordinator, "_async_setup_manual_device"
        ) as mock_setup_manual:
            await coordinator._async_setup_device()
            mock_setup_manual.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_setup_device_sticker_raises_error(
        self, mock_hass, mock_config_entry_sticker
    ):
        """Test async setup device with sticker discovery raises error."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(
                mock_hass, mock_config_entry_sticker
            )

        with pytest.raises(
            UpdateFailed, match="Sticker discovery method temporarily disabled"
        ):
            await coordinator._async_setup_device()

    @pytest.mark.asyncio
    async def test_async_setup_device_unknown_method(self, mock_hass):
        """Test async setup device with unknown discovery method."""
        config_entry = MagicMock()
        config_entry.data = {
            CONF_DISCOVERY_METHOD: "unknown_method",
            CONF_SERIAL_NUMBER: "TEST-SERIAL-123",  # Add required serial number
        }

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, config_entry)
            # Set required attributes manually after patching parent __init__
            coordinator.config_entry = config_entry

        with pytest.raises(
            UpdateFailed, match="Unknown discovery method: unknown_method"
        ):
            await coordinator._async_setup_device()


class TestDysonDataUpdateCoordinatorCloudAuth:
    """Test cloud authentication methods."""

    @pytest.mark.asyncio
    async def test_cloud_client_uses_current_parent_token(self, mock_hass):
        """A reauthenticated account supersedes a stale device token."""
        parent = SimpleNamespace(data={"auth_token": "new-token"})
        mock_hass.config_entries.async_get_entry.return_value = parent
        entry = MagicMock()
        entry.data = {
            CONF_SERIAL_NUMBER: "TEST-ROBOT",
            "parent_entry_id": "account",
            "auth_token": "old-token",
        }
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, entry)
        coordinator.hass = mock_hass
        coordinator.config_entry = entry

        with patch(
            "custom_components.hass_dyson.coordinator.AsyncDysonClient"
        ) as client:
            await coordinator._authenticate_cloud_client()

        mock_hass.config_entries.async_get_entry.assert_called_once_with("account")
        assert client.call_args.kwargs["auth_token"] == "new-token"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("parent_id", "parent_data", "device_token", "expected_token"),
        [
            ("account", {"auth_token": "new-token"}, None, "new-token"),
            ("account", None, "device-token", "device-token"),
            (None, None, "device-token", "device-token"),
            ("account", {}, "stale-token", None),
        ],
    )
    async def test_cloud_client_availability_uses_effective_token(
        self, mock_hass, parent_id, parent_data, device_token, expected_token
    ):
        """REST calls use the owning account and preserve standalone behavior."""
        mock_hass.config_entries.async_get_entry.return_value = (
            SimpleNamespace(data=parent_data) if parent_data is not None else None
        )
        entry = MagicMock()
        entry.data = {
            CONF_SERIAL_NUMBER: "TEST-ROBOT",
            "parent_entry_id": parent_id,
            "auth_token": device_token,
        }
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, entry)
        coordinator.hass = mock_hass
        coordinator.config_entry = entry
        client = MagicMock()
        client.close = AsyncMock()

        with patch(
            "custom_components.hass_dyson.coordinator.AsyncDysonClient",
            return_value=client,
        ) as client_class:
            async with coordinator.async_cloud_client() as result:
                assert result is (client if expected_token else None)

        if expected_token:
            assert client_class.call_args.kwargs["auth_token"] == expected_token
            client.close.assert_awaited_once()
        else:
            client_class.assert_not_called()
            client.close.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_with_auth_token(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test cloud authentication with auth token."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)
            # Set required attributes manually after patching parent __init__
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_cloud

        mock_client = MagicMock()

        with patch(
            "custom_components.hass_dyson.coordinator.AsyncDysonClient"
        ) as mock_client_class:
            mock_client_class.return_value = mock_client

            result = await coordinator._authenticate_cloud_client()

            assert result == mock_client

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_with_username_password(self, mock_hass):
        """Test cloud authentication with email and password."""
        config_entry = MagicMock()
        config_entry.data = {
            CONF_SERIAL_NUMBER: "VS6-EU-HJA1234A",
            "email": "test@example.com",
            "password": "testpass123",
        }

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, config_entry)
            # Set required attributes manually after patching parent __init__
            coordinator.hass = mock_hass
            coordinator.config_entry = config_entry

        mock_client = MagicMock()
        mock_challenge = MagicMock()
        mock_challenge.challenge_id = "test_challenge_123"
        mock_user_status = MagicMock()
        mock_user_status.account_status.value = "active"

        mock_client.provision = AsyncMock()
        mock_client.get_user_status = AsyncMock(return_value=mock_user_status)
        mock_client.begin_login = AsyncMock(return_value=mock_challenge)
        mock_client.complete_login = AsyncMock()
        mock_client.close = AsyncMock()

        with patch(
            "custom_components.hass_dyson.coordinator.AsyncDysonClient"
        ) as mock_client_class:
            mock_client_class.return_value = mock_client
            # Ensure the coordinator's hass has async_add_executor_job as AsyncMock
            coordinator.hass.async_add_executor_job = AsyncMock(
                return_value=mock_client
            )

            result = await coordinator._authenticate_cloud_client()

            assert result == mock_client
            mock_client.provision.assert_called_once()
            mock_client.get_user_status.assert_called_once()
            mock_client.begin_login.assert_called_once()
            mock_client.complete_login.assert_called_once_with(
                "test_challenge_123", "", "test@example.com", "testpass123"
            )

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_missing_credentials(self, mock_hass):
        """Test cloud authentication with missing credentials."""
        config_entry = MagicMock()
        config_entry.data = {CONF_SERIAL_NUMBER: "VS6-EU-HJA1234A"}

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, config_entry)
            # Set required attributes manually after patching parent __init__
            coordinator.hass = mock_hass
            coordinator.config_entry = config_entry

        with pytest.raises(UpdateFailed, match="Missing cloud credentials"):
            await coordinator._authenticate_cloud_client()

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_auth_failure(self, mock_hass):
        """Test cloud authentication failure handling."""
        config_entry = MagicMock()
        config_entry.data = {
            CONF_SERIAL_NUMBER: "VS6-EU-HJA1234A",
            "email": "test@example.com",
            "password": "wrong_password",
        }

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, config_entry)
            # Set required attributes manually after patching parent __init__
            coordinator.hass = mock_hass
            coordinator.config_entry = config_entry

        mock_client = MagicMock()
        mock_client.provision = AsyncMock(side_effect=Exception("Auth failed"))
        mock_client.close = AsyncMock()

        with patch(
            "custom_components.hass_dyson.coordinator.AsyncDysonClient"
        ) as mock_client_class:
            mock_client_class.return_value = mock_client
            # Ensure the coordinator's hass has async_add_executor_job as AsyncMock
            coordinator.hass.async_add_executor_job = AsyncMock(
                return_value=mock_client
            )

            with pytest.raises(UpdateFailed, match="Cloud authentication failed"):
                await coordinator._authenticate_cloud_client()

            mock_client.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_authenticate_cloud_client_cn_region(
        self, mock_hass, mock_config_entry_cloud_cn
    ):
        """Test cloud authentication with auth token for CN region."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)

            # Mock hass with async_add_executor_job
            async def mock_executor_job(func):
                return func()

            mock_hass.async_add_executor_job = AsyncMock(side_effect=mock_executor_job)
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_cloud_cn

        with patch(
            "custom_components.hass_dyson.coordinator.AsyncDysonClient"
        ) as mock_client_class:
            mock_client = AsyncMock()
            mock_client_class.return_value = mock_client

            result = await coordinator._authenticate_cloud_client()

            # Verify CN-specific parameters are passed
            mock_client_class.assert_called_once_with(
                email="+8613800000000",
                auth_token="test_auth_token_cn_456",
                country="CN",
                culture="zh-CN",
            )
            assert result == mock_client


class TestDysonDataUpdateCoordinatorCloudDeviceDiscovery:
    """Test cloud device discovery methods."""

    @pytest.mark.asyncio
    async def test_find_cloud_device_success(self, mock_hass, mock_config_entry_cloud):
        """Test successful cloud device discovery."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        mock_device_info = MagicMock()
        mock_device_info.serial_number = "VS6-EU-HJA1234A"

        mock_other_device = MagicMock()
        mock_other_device.serial_number = "OTHER123"

        mock_cloud_client = MagicMock()
        mock_cloud_client.get_devices = AsyncMock(
            return_value=[mock_other_device, mock_device_info]
        )

        result = await coordinator._find_cloud_device(mock_cloud_client)

        assert result == mock_device_info

    @pytest.mark.asyncio
    async def test_find_cloud_device_not_found(
        self, mock_hass, mock_config_entry_cloud
    ):
        """Test cloud device not found."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, mock_config_entry_cloud)

        mock_other_device = MagicMock()
        mock_other_device.serial_number = "OTHER123"

        mock_cloud_client = MagicMock()
        mock_cloud_client.get_devices = AsyncMock(return_value=[mock_other_device])

        with pytest.raises(
            UpdateFailed, match="Device VS6-EU-HJA1234A not found in cloud account"
        ):
            await coordinator._find_cloud_device(mock_cloud_client)


class TestDysonDataUpdateCoordinatorManualSetup:
    """Test manual device setup methods."""

    @pytest.mark.asyncio
    async def test_async_setup_manual_device_success(
        self, mock_hass, mock_config_entry_manual
    ):
        """Test successful manual device setup."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(
                mock_hass, mock_config_entry_manual
            )
            # Set required attributes manually after patching parent __init__
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_manual
            # Initialize device attributes
            coordinator._device_type = ""
            coordinator._device_category = []
            coordinator._device_capabilities = []
            coordinator.device = None

        mock_device = MagicMock()
        mock_device.connect = AsyncMock(return_value=True)
        mock_device.set_firmware_version = MagicMock()
        mock_device.add_environmental_callback = MagicMock()
        mock_device.add_message_callback = MagicMock()

        with patch(
            "custom_components.hass_dyson.coordinator.DysonDevice"
        ) as mock_device_class:
            mock_device_class.return_value = mock_device

            await coordinator._async_setup_manual_device()

            assert coordinator.device == mock_device
            assert coordinator.device_type == "438"
            assert coordinator.device_category == ["ec"]
            assert coordinator.device_capabilities == [
                "environmental_data",
                "oscillation",
            ]

            mock_device.connect.assert_called_once()
            mock_device.set_firmware_version.assert_called_once_with("Unknown")
            mock_device.add_environmental_callback.assert_called_once()
            mock_device.add_message_callback.assert_called_once()

    @pytest.mark.asyncio
    async def test_async_setup_manual_device_missing_hostname(self, mock_hass):
        """Test manual device setup with missing hostname."""
        config_entry = MagicMock()
        config_entry.data = {
            CONF_DISCOVERY_METHOD: DISCOVERY_MANUAL,
            CONF_SERIAL_NUMBER: "VS6-EU-HJA1234A",
            CONF_CREDENTIAL: "device_password",
            CONF_MQTT_PREFIX: "438/VS6-EU-HJA1234A",
        }

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(mock_hass, config_entry)

        with pytest.raises(UpdateFailed, match="Manual device setup requires hostname"):
            await coordinator._async_setup_manual_device()

    @pytest.mark.asyncio
    async def test_async_setup_manual_device_connection_failure(
        self, mock_hass, mock_config_entry_manual
    ):
        """Test manual device setup with connection failure."""
        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonDataUpdateCoordinator(
                mock_hass, mock_config_entry_manual
            )
            # Set required attributes manually after patching parent __init__
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_manual

        mock_device = MagicMock()
        mock_device.connect = AsyncMock(return_value=False)

        with patch(
            "custom_components.hass_dyson.device.DysonDevice"
        ) as mock_device_class:
            mock_device_class.return_value = mock_device

            with pytest.raises(
                UpdateFailed, match="Failed to connect to manual device VS6-EU-HJA1234A"
            ):
                await coordinator._async_setup_manual_device()


class TestDysonCloudAccountCoordinatorCNRegion:
    """Test cloud account coordinator with CN region."""

    @pytest.mark.asyncio
    async def test_cloud_account_coordinator_cn_initialization(
        self, mock_hass, mock_config_entry_cloud_cn
    ):
        """Test cloud account coordinator initialization for CN region."""
        from custom_components.hass_dyson.coordinator import (
            DysonCloudAccountCoordinator,
        )

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonCloudAccountCoordinator.__new__(
                DysonCloudAccountCoordinator
            )
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_cloud_cn
            coordinator._country = mock_config_entry_cloud_cn.data[CONF_COUNTRY]
            coordinator._culture = mock_config_entry_cloud_cn.data[CONF_CULTURE]

            # Verify CN region attributes are stored correctly
            assert coordinator._country == "CN"
            assert coordinator._culture == "zh-CN"

    @pytest.mark.asyncio
    async def test_fetch_cloud_devices_cn_region(
        self, mock_hass, mock_config_entry_cloud_cn
    ):
        """Test fetching cloud devices with CN region parameters."""
        from custom_components.hass_dyson.coordinator import (
            DysonCloudAccountCoordinator,
        )

        with patch(
            "custom_components.hass_dyson.coordinator.DataUpdateCoordinator.__init__"
        ):
            coordinator = DysonCloudAccountCoordinator.__new__(
                DysonCloudAccountCoordinator
            )

            # Mock hass with async_add_executor_job
            async def mock_executor_job(func):
                return func()

            mock_hass.async_add_executor_job = AsyncMock(side_effect=mock_executor_job)
            coordinator.hass = mock_hass
            coordinator.config_entry = mock_config_entry_cloud_cn
            coordinator._email = mock_config_entry_cloud_cn.data.get("email")
            coordinator._auth_token = mock_config_entry_cloud_cn.data.get("auth_token")
            coordinator._country = mock_config_entry_cloud_cn.data[CONF_COUNTRY]
            coordinator._culture = mock_config_entry_cloud_cn.data[CONF_CULTURE]
            coordinator._last_known_devices = set()

            # Mock device data returned from cloud
            mock_device_data = [
                {
                    "Serial": "VS6-CN-ABC1234D",
                    "Name": "Test CN Device",
                    "ProductType": "438",
                }
            ]

            with patch(
                "custom_components.hass_dyson.coordinator.AsyncDysonClient"
            ) as mock_client_class:
                # Mock the context manager behavior
                mock_client = AsyncMock()
                mock_client.get_devices = AsyncMock(return_value=mock_device_data)
                mock_client.__aenter__ = AsyncMock(return_value=mock_client)
                mock_client.__aexit__ = AsyncMock(return_value=None)
                mock_client_class.return_value = mock_client

                result = await coordinator._fetch_cloud_devices()

                # Verify AsyncDysonClient was called with CN region parameters
                mock_client_class.assert_called_once_with(
                    email="+8613800000000",
                    auth_token="test_auth_token_cn_456",
                    country="CN",
                    culture="zh-CN",
                )

                # Verify device data was returned correctly
                assert result == mock_device_data
                mock_client.get_devices.assert_called_once()


class TestCapabilityRefinementReusesConnectState:
    """Test that refinement reuses the CURRENT-STATE received on connect."""

    @pytest.fixture
    def mock_coordinator(self):
        """Create a mock coordinator with a connected device."""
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
            coordinator.device.get_state = AsyncMock(
                return_value={"product-state": {"hume": "OFF", "fpwr": "ON"}}
            )
            coordinator._device_capabilities = []
            return coordinator

    @pytest.mark.asyncio
    async def test_skips_request_when_state_already_received(self, mock_coordinator):
        """No extra request or wait when the connect-time state has arrived."""
        mock_coordinator.device.has_current_state = True

        with patch("asyncio.sleep", new=AsyncMock()) as mock_sleep:
            await mock_coordinator._refine_capabilities_from_device_state()

        mock_coordinator.device.send_command.assert_not_called()
        mock_sleep.assert_not_called()
        assert "Humidifier" in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_requests_state_when_not_yet_received(self, mock_coordinator):
        """Fall back to requesting state and waiting when nothing arrived yet."""
        mock_coordinator.device.has_current_state = False
        mock_coordinator.device.async_wait_for_current_state = AsyncMock(
            return_value=False
        )

        with patch("asyncio.sleep", new=AsyncMock()) as mock_sleep:
            await mock_coordinator._refine_capabilities_from_device_state()

        mock_coordinator.device.send_command.assert_awaited_once_with(
            "REQUEST-CURRENT-STATE"
        )
        mock_sleep.assert_awaited_once_with(2)
        assert "Humidifier" in mock_coordinator._device_capabilities

    @pytest.mark.asyncio
    async def test_waits_for_connect_state_before_requesting(self, mock_coordinator):
        """Use the connect-time state if it arrives within the wait window."""
        mock_coordinator.device.has_current_state = False
        mock_coordinator.device.async_wait_for_current_state = AsyncMock(
            return_value=True
        )

        with patch("asyncio.sleep", new=AsyncMock()) as mock_sleep:
            await mock_coordinator._refine_capabilities_from_device_state()

        mock_coordinator.device.async_wait_for_current_state.assert_awaited_once_with(
            2.0
        )
        mock_coordinator.device.send_command.assert_not_called()
        mock_sleep.assert_not_called()
        assert "Humidifier" in mock_coordinator._device_capabilities
