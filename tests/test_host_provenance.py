"""Tests for local connection host provenance."""

from unittest.mock import MagicMock

import pytest

from custom_components.hass_dyson.const import (
    CONF_DHCP_HOST,
    CONF_HOSTNAME,
    HOST_SOURCE_CLOUD_API,
    HOST_SOURCE_CONFIGURED,
    HOST_SOURCE_DHCP,
    HOST_SOURCE_MDNS,
    HOST_SOURCE_UNKNOWN,
)
from custom_components.hass_dyson.coordinator import DysonDataUpdateCoordinator
from custom_components.hass_dyson.sensor import DysonIpAddressSensor


def _coordinator(
    host_source: str = HOST_SOURCE_UNKNOWN, host: str | None = None
) -> DysonDataUpdateCoordinator:
    """Return a coordinator with the requested host provenance."""
    coordinator = DysonDataUpdateCoordinator.__new__(DysonDataUpdateCoordinator)
    coordinator.config_entry = MagicMock()
    coordinator.config_entry.data = {}
    coordinator._host_source = host_source
    coordinator._serial_number = "TEST-SERIAL"
    coordinator.device = MagicMock()
    coordinator.device.host = host
    return coordinator


@pytest.mark.parametrize(
    ("data", "api_hostname", "expected_source", "expected_host"),
    [
        pytest.param(
            {CONF_HOSTNAME: "192.168.1.10"},
            "ignored.local",
            HOST_SOURCE_CONFIGURED,
            "192.168.1.10",
            id="configured_wins",
        ),
        pytest.param(
            {CONF_HOSTNAME: ""},
            "TEST-SERIAL.local",
            HOST_SOURCE_CLOUD_API,
            "TEST-SERIAL.local",
            id="cloud_api",
        ),
        pytest.param(
            {CONF_HOSTNAME: "", CONF_DHCP_HOST: "192.168.1.11"},
            None,
            HOST_SOURCE_DHCP,
            "192.168.1.11",
            id="dhcp",
        ),
        pytest.param(
            {CONF_HOSTNAME: ""},
            None,
            HOST_SOURCE_MDNS,
            "TEST-SERIAL.local",
            id="mdns_fallback",
        ),
    ],
)
def test_host_source_follows_the_branch_taken(
    data: dict, api_hostname: str | None, expected_source: str, expected_host: str
) -> None:
    """Each priority level in _get_device_host records where the host came from."""
    coordinator = _coordinator()
    coordinator.config_entry.data = data
    device_info = MagicMock()
    device_info.hostname = api_hostname

    assert coordinator._get_device_host(device_info) == expected_host
    assert coordinator.host_source == expected_source


@pytest.mark.parametrize(
    ("host", "host_source", "is_ip", "is_configured"),
    [
        pytest.param(
            "192.168.1.10", HOST_SOURCE_CONFIGURED, True, True, id="static_ip"
        ),
        pytest.param(
            "TEST-SERIAL.local", HOST_SOURCE_MDNS, False, False, id="unresolved_mdns"
        ),
        pytest.param(None, HOST_SOURCE_UNKNOWN, False, False, id="no_host_yet"),
    ],
)
def test_ip_sensor_reports_host_provenance(
    host: str | None, host_source: str, is_ip: bool, is_configured: bool
) -> None:
    """The IP sensor reports both its host and that host's source."""
    coordinator = _coordinator(host_source=host_source, host=host)
    sensor = DysonIpAddressSensor.__new__(DysonIpAddressSensor)
    sensor.coordinator = coordinator

    assert sensor.native_value == host
    assert sensor.extra_state_attributes == {
        "host_source": host_source,
        "is_ip_address": is_ip,
        "is_configured": is_configured,
    }
