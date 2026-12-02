"""Tests for letting a docked robot vacuum go to sleep.

A 360 Vis Nav on its dock goes to sleep when nothing talks to it, and every
REQUEST-CURRENT-STATE / REQUEST-CURRENT-FAULTS keeps it awake (issue #582).
The periodic polls are therefore skipped for a robot that is not out cleaning
or mapping, and the vacuum entity has to follow the STATE-CHANGE messages the
robot pushes on its own.

Message shapes come from a live capture (277, firmware RB03PR.01.08.006.5079).
"""

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.hass_dyson.device import DysonDevice


def _device(category: list[str] | None, prefix: str = "277") -> DysonDevice:
    """Build a connected device without touching the network."""
    hass = MagicMock()
    hass.is_running = True
    device = DysonDevice(
        hass=hass,
        serial_number="VS9-GB-HJA0000A",
        host="192.168.1.100",
        credential="test",
        mqtt_prefix=prefix,
        device_category=category,
    )
    device._mqtt_client = MagicMock()
    device._connected = True
    return device


def _robot() -> DysonDevice:
    return _device(["robot"])


def _fan() -> DysonDevice:
    return _device(["ec"], prefix="475")


async def _run_heartbeat(device: DysonDevice) -> None:
    """Let the heartbeat loop pass a few intervals, then stop it."""
    device._request_current_state = AsyncMock()
    device._request_current_faults = AsyncMock()
    device._heartbeat_interval = 0.02
    device._last_heartbeat = time.time() - 1
    task = asyncio.create_task(device._heartbeat_loop())
    await asyncio.sleep(0.15)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


class TestRobotIdleOnDock:
    """_robot_idle_on_dock is True only for a robot outside a session."""

    def test_docked_robot_is_idle(self):
        device = _robot()
        device._handle_current_state(
            {"msg": "CURRENT-STATE", "state": "INACTIVE_CHARGED"}, "topic"
        )
        assert device._robot_idle_on_dock() is True

    def test_robot_before_first_state_is_idle(self):
        """The state requested on connect still arrives; no poll is needed."""
        assert _robot()._robot_idle_on_dock() is True

    def test_cleaning_robot_is_not_idle(self):
        device = _robot()
        device._handle_state_change(
            {
                "msg": "STATE-CHANGE",
                "oldstate": "INACTIVE_CHARGED",
                "newstate": "FULL_CLEAN_INITIATED",
            }
        )
        assert device._robot_idle_on_dock() is False

    def test_fan_is_never_idle_on_dock(self):
        assert _fan()._robot_idle_on_dock() is False


class TestHeartbeatSkipsDockedRobot:
    """The heartbeat must not keep a docked robot awake."""

    @pytest.mark.asyncio
    async def test_docked_robot_gets_no_heartbeat(self):
        device = _robot()
        device._handle_current_state(
            {"msg": "CURRENT-STATE", "state": "INACTIVE_CHARGED"}, "topic"
        )
        await _run_heartbeat(device)
        device._request_current_state.assert_not_called()
        device._request_current_faults.assert_not_called()

    @pytest.mark.asyncio
    async def test_cleaning_robot_gets_heartbeat(self):
        device = _robot()
        device._handle_current_state(
            {"msg": "CURRENT-STATE", "state": "FULL_CLEAN_RUNNING"}, "topic"
        )
        await _run_heartbeat(device)
        assert device._request_current_state.call_count >= 1
        assert device._request_current_faults.call_count >= 1

    @pytest.mark.asyncio
    async def test_fan_gets_heartbeat(self):
        device = _fan()
        await _run_heartbeat(device)
        assert device._request_current_state.call_count >= 1
        assert device._request_current_faults.call_count >= 1

    @pytest.mark.asyncio
    async def test_heartbeat_resumes_when_robot_starts_cleaning(self):
        """A pushed STATE-CHANGE opens the session, so polling picks up again."""
        device = _robot()
        device._handle_current_state(
            {"msg": "CURRENT-STATE", "state": "INACTIVE_CHARGED"}, "topic"
        )
        device._handle_state_change(
            {
                "msg": "STATE-CHANGE",
                "oldstate": "INACTIVE_CHARGED",
                "newstate": "FULL_CLEAN_INITIATED",
            }
        )
        await _run_heartbeat(device)
        assert device._request_current_state.call_count >= 1


class TestFaultPollSkipsDockedRobot:
    """The coordinator's periodic fault request follows the same rule."""

    @pytest.mark.asyncio
    async def test_docked_robot_is_not_asked_for_faults(self):
        device = _robot()
        device._request_current_faults = AsyncMock()
        await device.request_current_faults()
        device._request_current_faults.assert_not_called()

    @pytest.mark.asyncio
    async def test_cleaning_robot_is_asked_for_faults(self):
        device = _robot()
        device._handle_current_state(
            {"msg": "CURRENT-STATE", "state": "FULL_CLEAN_RUNNING"}, "topic"
        )
        device._request_current_faults = AsyncMock()
        await device.request_current_faults()
        device._request_current_faults.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_fan_is_asked_for_faults(self):
        device = _fan()
        device._request_current_faults = AsyncMock()
        await device.request_current_faults()
        device._request_current_faults.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_disconnected_robot_still_raises(self):
        device = _robot()
        device._connected = False
        with pytest.raises(RuntimeError):
            await device.request_current_faults()


class TestPushedStateIsUsed:
    """robot_state follows STATE-CHANGE without a polled CURRENT-STATE."""

    def test_pushed_state_replaces_polled_state(self):
        """The sequence seen live after an aborted clean.

        The last polled reply said FULL_CLEAN_ABORTED; the robot then docked
        and pushed INACTIVE_CHARGED. With no further poll the entity used to
        stay on "returning" for good.
        """
        device = _robot()
        device._handle_current_state(
            {
                "msg": "CURRENT-STATE",
                "state": "FULL_CLEAN_ABORTED",
                "batteryChargeLevel": 95,
            },
            "topic",
        )
        assert device.robot_state == "FULL_CLEAN_ABORTED"
        assert device.robot_session_active is True

        device._handle_state_change(
            {
                "msg": "STATE-CHANGE",
                "oldstate": "FULL_CLEAN_ABORTED",
                "newstate": "INACTIVE_CHARGED",
                "batteryChargeLevel": 100,
            }
        )
        assert device.robot_state == "INACTIVE_CHARGED"
        assert device.robot_battery_level == 100
        assert device.robot_session_active is False
        assert device._robot_idle_on_dock() is True

    def test_pushed_start_is_visible_at_once(self):
        device = _robot()
        device._handle_current_state(
            {"msg": "CURRENT-STATE", "state": "INACTIVE_CHARGED"}, "topic"
        )
        device._handle_state_change(
            {
                "msg": "STATE-CHANGE",
                "oldstate": "INACTIVE_CHARGED",
                "newstate": "FULL_CLEAN_INITIATED",
            }
        )
        assert device.robot_state == "FULL_CLEAN_INITIATED"

    def test_later_polled_state_still_applies(self):
        device = _robot()
        device._handle_state_change(
            {"msg": "STATE-CHANGE", "newstate": "FULL_CLEAN_INITIATED"}
        )
        device._handle_current_state(
            {"msg": "CURRENT-STATE", "state": "FULL_CLEAN_RUNNING"}, "topic"
        )
        assert device.robot_state == "FULL_CLEAN_RUNNING"

    def test_battery_is_kept_when_the_message_has_none(self):
        device = _robot()
        device._handle_current_state(
            {
                "msg": "CURRENT-STATE",
                "state": "INACTIVE_CHARGING",
                "batteryChargeLevel": 80,
            },
            "topic",
        )
        device._handle_state_change(
            {"msg": "STATE-CHANGE", "newstate": "INACTIVE_CHARGED"}
        )
        assert device.robot_battery_level == 80

    def test_fan_state_change_adds_no_robot_state(self):
        """Fans report under product-state and have no top-level newstate."""
        device = _fan()
        device._handle_state_change(
            {"msg": "STATE-CHANGE", "product-state": {"fpwr": ["OFF", "ON"]}}
        )
        assert "state" not in device._state_data
        assert device._state_data["product-state"]["fpwr"] == "ON"
