"""Sanitized RB05 protocol and entity tests; no hardware or credentials."""

import asyncio
import copy
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.hass_dyson.device import DysonDevice
from custom_components.hass_dyson.device_utils import uses_jdm_commands
from custom_components.hass_dyson.select import async_setup_entry
from custom_components.hass_dyson.services import (
    SERVICE_SET_ROOM_CLEANING_MODES_SCHEMA,
    SERVICE_START_TARGET_CLEAN_SCHEMA,
    _handle_set_room_cleaning_modes,
    _handle_start_target_clean,
)
from custom_components.hass_dyson.spot_scrub import (
    MODE_CODES,
    decode_room_settings,
    mode_payload,
    read_preferences,
    resolve_room_modes,
    resolve_room_settings,
    room_modes_payload,
    room_settings_payload,
)
from custom_components.hass_dyson.spot_scrub_select import (
    DysonSpotScrubCleaningModeSelect,
)


@pytest.fixture
def preferences():
    """Response layout with synthetic room IDs and labels."""
    return {
        "prefer_on": 1,
        "room": [
            [1, "Room A", 2, 0, 0, 1, 0, 0, 1, 0, 1, 0],
            [2, '{"type":"hallway","name":"Room B"}', 2, 3, 0, 99, 0, 0, 0, 0, 2, 0],
        ],
        "uv_switch": [[1, 0], [2, 0]],
    }


@pytest.mark.parametrize("option,code", MODE_CODES.items())
def test_payload_preserves_settings(preferences, option, code):
    """Only the documented mode and response-only fields are transformed."""
    original = copy.deepcopy(preferences)
    payload = mode_payload(123, preferences, option)
    assert preferences == original
    assert payload["map_id"] == 123
    assert payload["uv_switch"] == preferences["uv_switch"]
    for before, after in zip(preferences["room"], payload["room_preference"]):
        assert len(after) == 11
        assert after[0] == before[0]
        assert after[2] == 0
        assert after[3] == code
        assert after[4:] == before[4:11]
    assert payload["room_preference"][1][1] == "Room B"


@pytest.mark.parametrize(
    "change", ["empty", "short", "tail", "uv", "duplicate", "label"]
)
def test_unknown_layout_rejected(preferences, change):
    """Never guess a new firmware layout or missing settings."""
    if change == "empty":
        preferences["room"] = []
    if change == "short":
        preferences["room"][0].pop()
    if change == "tail":
        preferences["room"][0][11] = 1
    if change == "uv":
        preferences.pop("uv_switch")
    if change == "duplicate":
        preferences["room"][1][0] = 1
    if change == "label":
        preferences["room"][1][1] = '{"type":"hallway"}'
    with pytest.raises(ValueError):
        mode_payload(123, preferences, "mop_only")


@pytest.fixture
def rb07_preferences():
    """RB07 reply shape: prefer_on 0, empty material list, no uv_switch."""
    return {
        "material": [],
        "prefer_on": 0,
        "room": [
            [3, '{"type":"bedroom","name":"Room A"}', 0, 0, 0, 0, 0, 0, 1, 0, 1, 0],
            [5, '{"type":"kitchen","name":"Room B"}', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        ],
    }


def test_rb07_payload_matches_mydyson(rb07_preferences):
    """Write the shape MyDyson sends an RB07: UV on for every room."""
    payload = room_settings_payload(
        456, rb07_preferences, {5: {"cleaning_mode": "vacuum_and_mop"}}
    )
    assert payload == {
        "map_id": 456,
        "prefer_type": 1,
        "room_preference": [
            [3, "Room A", 0, 0, 0, 0, 0, 0, 1, 0, 1],
            [5, "Room B", 0, 1, 0, 0, 0, 0, 0, 0, 0],
        ],
        "uv_switch": [[3, 1], [5, 1]],
    }


@pytest.mark.parametrize("change", ["material", "no_material", "tail"])
def test_rb07_unknown_layout_rejected(rb07_preferences, change):
    """Only the captured RB07 shape gets the default UV settings."""
    if change == "material":
        rb07_preferences["material"] = [[3, 1]]
    if change == "no_material":
        rb07_preferences.pop("material")
    if change == "tail":
        rb07_preferences["room"][0][11] = 1
    with pytest.raises(ValueError):
        mode_payload(456, rb07_preferences, "mop_only")


@pytest.mark.asyncio
async def test_ambiguous_map():
    """Refuse multiple current maps instead of changing the wrong map."""
    device = MagicMock()
    device.send_jdm_command = AsyncMock(
        return_value={"map_list": [{"id": 1, "cur": True}, {"id": 2, "cur": True}]}
    )
    with pytest.raises(ValueError):
        await read_preferences(device)
    device.send_jdm_command.assert_awaited_once()


@pytest.fixture
def device():
    """Real device transport with a mocked publisher."""
    hass = MagicMock()
    dev = DysonDevice(hass, "TEST-SERIAL", "192.0.2.1", "test", mqtt_prefix="RB05")
    dev._connected = True
    dev._mqtt_client = MagicMock()

    async def execute(func, *args):
        return func(*args)

    hass.async_add_executor_job = execute
    return dev


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [0, 1])
async def test_request_matches_reply_and_preserves_callbacks(device, code):
    """Echoes/wrong IDs are ignored; callbacks survive after completion."""
    observer = MagicMock()
    device.add_message_callback(observer)

    def publish(topic, payload):
        request = json.loads(payload)
        response = dict(request, code=code, data={"result": 0})
        device._notify_callbacks(topic, response)  # command echo, not status
        device._notify_callbacks(
            topic.replace("command", "status"), dict(response, msgId="wrong")
        )
        device._notify_callbacks(topic.replace("command", "status"), response)
        return MagicMock(rc=0)

    device._mqtt_client.publish.side_effect = publish
    if code:
        with pytest.raises(RuntimeError):
            await device.send_jdm_command("service.get_preference", {})
    else:
        assert await device.send_jdm_command("service.get_preference", {}) == {
            "result": 0
        }
    assert device._message_callbacks == [observer]
    assert observer.call_count == 3


@pytest.mark.asyncio
async def test_timeout_and_late_reply(device):
    """Timed out requests remove callbacks and late replies are harmless."""
    device._mqtt_client.publish.return_value = MagicMock(rc=0)
    with pytest.raises(TimeoutError):
        await device.send_jdm_command("service.get_preference", {}, timeout=0.001)
    assert device._message_callbacks == []
    request = json.loads(device._mqtt_client.publish.call_args.args[1])
    device._notify_callbacks("RB05/TEST-SERIAL/status/jdm", dict(request, code=0))


@pytest.mark.asyncio
async def test_cancellation(device):
    """Cancelled requests do not retain callbacks."""
    device._mqtt_client.publish.return_value = MagicMock(rc=0)
    task = asyncio.create_task(device.send_jdm_command("service.get_preference", {}))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert device._message_callbacks == []


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [("RB05", True), ("RB07", True), ("277", False), ("N223", False), (None, False)],
)
def test_uses_jdm_commands(prefix, expected):
    """Spot+Scrub models share the JDM gate; Vis Nav and older robots do not."""
    assert uses_jdm_commands(MagicMock(mqtt_prefix=prefix)) is expected
    assert uses_jdm_commands(object()) is False


@pytest.mark.asyncio
async def test_rb07_publishes_on_its_own_topic(device):
    """An RB07 talks JDM on its own prefix, the same way an RB05 does."""
    device.mqtt_prefix = "RB07"

    def publish(topic, payload):
        request = json.loads(payload)
        device._notify_callbacks(
            topic.replace("command", "status"),
            dict(request, code=0, data={"result": 0}),
        )
        return MagicMock(rc=0)

    device._mqtt_client.publish.side_effect = publish
    assert await device.send_jdm_command("service.get_map_list", {}) == {"result": 0}
    assert (
        device._mqtt_client.publish.call_args.args[0] == "RB07/TEST-SERIAL/command/jdm"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["disconnected", "wrong_model", "publish"])
async def test_transport_failures(device, failure):
    """Fail without leaking callbacks or publishing to other Dyson models."""
    if failure == "disconnected":
        device._connected = False
    if failure == "wrong_model":
        device.mqtt_prefix = "277"
    device._mqtt_client.publish.return_value = MagicMock(rc=1)
    with pytest.raises((RuntimeError, ValueError)):
        await device.send_jdm_command("service.get_preference", {})
    assert device._message_callbacks == []
    if failure != "publish":
        device._mqtt_client.publish.assert_not_called()


@pytest.fixture
def selector(preferences):
    """Native selector with a simulated preference server."""
    coordinator = MagicMock()
    coordinator.serial_number = "TEST-SERIAL"
    coordinator.device.robot_state = "INACTIVE_CHARGING"
    entity = DysonSpotScrubCleaningModeSelect(coordinator)
    entity.async_write_ha_state = MagicMock()
    state = copy.deepcopy(preferences)

    async def request(method, params):
        if method == "service.get_map_list":
            return {"map_list": [{"id": 123, "cur": True}]}
        if method == "service.get_preference":
            return copy.deepcopy(state)
        assert method == "service.set_preference"
        state["room"] = [row + [0] for row in params["room_preference"]]
        return {"result": 0}

    coordinator.device.send_jdm_command = AsyncMock(side_effect=request)
    return entity


@pytest.mark.asyncio
@pytest.mark.parametrize("option", MODE_CODES)
async def test_select_and_readback(selector, option):
    """A mode is shown only after successful readback; no START is sent."""
    await selector.async_select_option(option)
    assert selector.current_option == option
    assert not selector.extra_state_attributes["mixed_modes"]
    calls = selector.coordinator.device.send_jdm_command.await_args_list
    assert [c.args[0] for c in calls] == [
        "service.get_map_list",
        "service.get_preference",
        "service.set_preference",
        "service.get_map_list",
        "service.get_preference",
    ]


@pytest.mark.asyncio
async def test_mixed_modes_and_read_failure(selector):
    """Mixed room preferences are not misrepresented as a single mode."""
    await selector.async_update()
    assert selector.current_option is None
    assert selector.extra_state_attributes["mixed_modes"]
    selector.coordinator.device.send_jdm_command.side_effect = TimeoutError()
    await selector.async_update()
    assert not selector.available


@pytest.mark.asyncio
async def test_docked_not_charging_is_idle(selector):
    """A docked robot that is not charging still accepts a mode change."""
    selector.coordinator.device.robot_state = "INACTIVE_DISCHARGING"
    await selector.async_select_option("vacuum_only")
    assert selector.current_option == "vacuum_only"


@pytest.mark.asyncio
async def test_moving_guard(selector):
    """An active clean cannot have its preferences changed."""
    selector.coordinator.device.robot_state = "FULL_CLEAN_RUNNING"
    with pytest.raises(HomeAssistantError):
        await selector.async_select_option("mop_only")
    selector.coordinator.device.send_jdm_command.assert_not_called()


@pytest.mark.asyncio
async def test_readback_mismatch(selector, preferences):
    """An acknowledged but ineffective write is an error, not success."""
    selector.coordinator.device.send_jdm_command.side_effect = [
        {"map_list": [{"id": 123, "cur": True}]},
        preferences,
        {"result": 0},
        {"map_list": [{"id": 123, "cur": True}]},
        preferences,
    ]
    with pytest.raises(HomeAssistantError):
        await selector.async_select_option("mop_only")
    assert not selector.available


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["RB05", "RB07", "277", "527K"])
async def test_only_jdm_robots_get_selector(prefix):
    """Vis Nav and air purifiers are not given this control."""
    coordinator = MagicMock()
    coordinator.device.mqtt_prefix = prefix
    coordinator.device_capabilities = []
    coordinator.device_category = []
    entry = MagicMock(entry_id="test")
    hass = MagicMock(data={"hass_dyson": {"test": coordinator}})
    add = MagicMock()
    await async_setup_entry(hass, entry, add)
    assert sum(
        isinstance(e, DysonSpotScrubCleaningModeSelect) for e in add.call_args.args[0]
    ) == (prefix in ("RB05", "RB07"))


def test_room_modes_payload_changes_only_listed_rooms(preferences):
    """Unlisted rooms keep their mode; listed ones get the requested code."""
    original = copy.deepcopy(preferences)
    payload = room_modes_payload(123, preferences, {2: "mop_only"})
    assert preferences == original
    rows = payload["room_preference"]
    assert rows[0][3] == preferences["room"][0][3]
    assert rows[1][3] == MODE_CODES["mop_only"]
    assert rows[1][1] == "Room B"
    with pytest.raises(ValueError):
        room_modes_payload(123, preferences, {9: "mop_only"})


def test_resolve_room_modes(preferences):
    """Rooms resolve by id or case-insensitive decoded name."""
    assert resolve_room_modes(
        preferences, {"1": "mop_only", "room b": "vacuum_only"}
    ) == {
        1: "mop_only",
        2: "vacuum_only",
    }
    for bad in ({"Room C": "mop_only"}, {"9": "mop_only"}, {"1": "scrub"}):
        with pytest.raises(ValueError):
            resolve_room_modes(preferences, bad)


def test_room_modes_schema():
    """Keys are coerced to strings and modes must be known."""
    data = SERVICE_SET_ROOM_CLEANING_MODES_SCHEMA(
        {"device_id": "abc", "room_modes": {10: "mop_only"}}
    )
    assert data["room_modes"] == {"10": "mop_only"}
    for bad in ({}, {"10": "scrub"}):
        with pytest.raises(Exception):
            SERVICE_SET_ROOM_CLEANING_MODES_SCHEMA(
                {"device_id": "abc", "room_modes": bad}
            )


async def _call_room_service(selector, room_modes):
    call = MagicMock()
    call.data = {"device_id": "abc", "room_modes": room_modes}
    with patch(
        "custom_components.hass_dyson.services._get_coordinator_from_device_id",
        AsyncMock(return_value=selector.coordinator),
    ):
        await _handle_set_room_cleaning_modes(MagicMock(), call)


@pytest.mark.asyncio
async def test_room_service_writes_and_verifies(selector, preferences):
    """The service writes listed rooms only and reads them back."""
    await _call_room_service(selector, {"Room B": "mop_only"})
    device = selector.coordinator.device
    calls = device.send_jdm_command.await_args_list
    assert [c.args[0] for c in calls] == [
        "service.get_map_list",
        "service.get_preference",
        "service.set_preference",
        "service.get_map_list",
        "service.get_preference",
    ]
    sent = calls[2].args[1]["room_preference"]
    assert [row[3] for row in sent] == [preferences["room"][0][3], 2]


@pytest.mark.asyncio
async def test_room_service_guards(selector):
    """Refuse while moving, for unknown rooms, and on unconfirmed writes."""
    device = selector.coordinator.device
    device.robot_state = "FULL_CLEAN_RUNNING"
    with pytest.raises(HomeAssistantError):
        await _call_room_service(selector, {"1": "mop_only"})
    device.send_jdm_command.assert_not_awaited()

    device.robot_state = "INACTIVE_CHARGED"
    with pytest.raises(ServiceValidationError):
        await _call_room_service(selector, {"Nowhere": "mop_only"})
    assert all(
        c.args[0] != "service.set_preference"
        for c in device.send_jdm_command.await_args_list
    )

    original = device.send_jdm_command.side_effect

    async def ignore_writes(method, params):
        if method == "service.set_preference":
            return {"result": 0}
        return await original(method, params)

    device.send_jdm_command.side_effect = ignore_writes
    with pytest.raises(HomeAssistantError):
        await _call_room_service(selector, {"1": "mop_only"})


def test_decode_room_settings(preferences):
    """Known codes decode; unknown ones are reported as None."""
    assert decode_room_settings(preferences["room"][0]) == {
        "cleaning_mode": "vacuum_only",
        "vacuum_power": "auto",
        "hydration": "medium",
        "wash_repetitions": 1,
    }
    assert decode_room_settings(preferences["room"][1])["hydration"] == "very_low"
    preferences["room"][0][4] = 7
    assert decode_room_settings(preferences["room"][0])["vacuum_power"] is None


def test_room_settings_payload(preferences):
    """Only the requested setting fields change; the rest is preserved."""
    payload = room_settings_payload(
        123,
        preferences,
        {1: {"vacuum_power": "quick", "hydration": "very_low", "wash_repetitions": 2}},
    )
    before = preferences["room"][0]
    after = payload["room_preference"][0]
    assert after[3:7] == [before[3], 3, 99, 1]
    assert after[7:] == before[7:11]
    assert payload["room_preference"][1][3:11] == preferences["room"][1][3:11]


def test_resolve_room_settings(preferences):
    """Values may be a mode or a mapping; unknown settings or values fail."""
    assert resolve_room_settings(
        preferences,
        {"1": "mop_only", "Room B": {"hydration": "high", "wash_repetitions": "2"}},
    ) == {
        1: {"cleaning_mode": "mop_only"},
        2: {"hydration": "high", "wash_repetitions": 2},
    }
    for bad in (
        {"1": {"suction": "max"}},
        {"1": {"hydration": "soaking"}},
        {"1": {"wash_repetitions": 3}},
        {"1": {}},
    ):
        with pytest.raises(ValueError):
            resolve_room_settings(preferences, bad)


@pytest.mark.asyncio
async def test_room_service_writes_settings(selector, preferences):
    """The service writes per-room settings and confirms them by read-back."""
    await _call_room_service(
        selector, {"Room A": {"hydration": "high", "vacuum_power": "boost"}}
    )
    calls = selector.coordinator.device.send_jdm_command.await_args_list
    sent = calls[2].args[1]["room_preference"][0]
    assert sent[4:6] == [1, 2]
    with pytest.raises(ServiceValidationError):
        await _call_room_service(selector, {"Room A": {"hydration": "soaking"}})


@pytest.mark.asyncio
async def test_room_selects_discover_and_write(selector, preferences):
    """Rooms become selects; one setting is written and confirmed by read-back."""
    from custom_components.hass_dyson import spot_scrub_room_select as rs

    coordinator = selector.coordinator
    hass = MagicMock()
    hass.async_create_task = lambda coro: coro.close()
    added = []
    with patch.object(rs, "async_track_time_interval", return_value=MagicMock()):
        await rs.async_setup_room_selects(hass, coordinator, added.extend)
        store = rs.get_room_store(coordinator)
        await store.async_refresh()
    assert len(added) == 2 * len(rs.ROOM_SETTINGS)
    hydration = next(e for e in added if e.unique_id == "TEST-SERIAL_room_2_hydration")
    hydration.async_write_ha_state = MagicMock()
    assert hydration.current_option == "very_low"
    assert (
        "2x"
        in next(
            e for e in added if e.unique_id == "TEST-SERIAL_room_1_wash_repetitions"
        ).options
    )
    await hydration.async_select_option("high")
    assert hydration.current_option == "high"
    sent = coordinator.device.send_jdm_command.await_args_list[-3].args[1]
    assert [row[5] for row in sent["room_preference"]] == [
        preferences["room"][0][5],
        2,
    ]
    coordinator.device.robot_state = "FULL_CLEAN_RUNNING"
    with pytest.raises(HomeAssistantError):
        await hydration.async_select_option("low")


def test_room_store_timer_follows_listeners(selector):
    """The refresh timer runs only while something listens."""
    from custom_components.hass_dyson import spot_scrub_room_select as rs

    store = rs.SpotScrubRoomStore(selector.coordinator)
    unsub = MagicMock()
    with patch.object(rs, "async_track_time_interval", return_value=unsub) as track:
        first = store.async_add_listener(MagicMock(), MagicMock())
        second = store.async_add_listener(MagicMock(), MagicMock())
        assert track.call_count == 1
        first()
        unsub.assert_not_called()
        second()
        unsub.assert_called_once()


def test_mqtt_debug_line_masks_the_serial(device, caplog):
    """Each message is logged once, tagged, with the serial masked."""
    caplog.set_level(logging.DEBUG, logger="custom_components.hass_dyson.device")
    message = MagicMock(
        topic="RB07/TEST-SERIAL/status/jdm",
        payload=b'{"msg": "X", "sn": "TEST-SERIAL"}',
    )
    device._on_message(device._mqtt_client, None, message)
    lines = [r.getMessage() for r in caplog.records if "MQTT RX" in r.getMessage()]
    assert len(lines) == 1
    assert "/status/jdm" in lines[0]
    assert "TEST-SERIAL" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["RB05", "RB07"])
async def test_start_waits_for_mode_write(selector, prefix):
    """A start sent right after a mode change goes out only once it is written."""
    from custom_components.hass_dyson import spot_scrub_room_select as rs
    from custom_components.hass_dyson.vacuum import DysonVacuumEntity

    coordinator = selector.coordinator
    coordinator.device.mqtt_prefix = prefix
    events = []
    request = coordinator.device.send_jdm_command.side_effect

    async def slow_request(method, params):
        await asyncio.sleep(0.05)
        events.append(method)
        return await request(method, params)

    async def start_clean(**kwargs):
        events.append("START")

    coordinator.device.send_jdm_command.side_effect = slow_request
    coordinator.device.robot_start_clean = AsyncMock(side_effect=start_clean)
    vacuum = DysonVacuumEntity(coordinator)

    with patch.object(rs, "START_SETTLE_SECONDS", 0.01):
        # Apple Home sends the mode first and the start ~200 ms later.
        await asyncio.gather(
            selector.async_select_option("vacuum_only"),
            vacuum.async_start(),
        )

    assert events[-1] == "START"
    assert "service.set_preference" in events
    assert selector.current_option == "vacuum_only"


@pytest.mark.asyncio
async def test_start_does_not_wait_for_other_robots(selector):
    """Robots without JDM room settings start without the settle delay."""
    from custom_components.hass_dyson import spot_scrub_room_select as rs
    from custom_components.hass_dyson.vacuum import DysonVacuumEntity

    selector.coordinator.device.mqtt_prefix = "276"
    vacuum = DysonVacuumEntity(selector.coordinator)
    with patch.object(
        rs.SpotScrubRoomStore, "async_wait_before_start", AsyncMock()
    ) as wait:
        await vacuum._async_wait_for_room_settings()
    wait.assert_not_awaited()


@pytest.mark.asyncio
async def test_start_waits_for_room_service(selector):
    """The room-settings action shares the wait, so automations are covered."""
    from custom_components.hass_dyson import spot_scrub_room_select as rs

    store = rs.get_room_store(selector.coordinator)
    events = []

    async def slow_resolve_write():
        async with store.lock:
            await asyncio.sleep(0.05)
            events.append("write")

    async def start():
        await store.async_wait_before_start()
        events.append("START")

    with patch.object(rs, "START_SETTLE_SECONDS", 0.01):
        # The write begins after the start was requested, inside the settle time.
        await asyncio.gather(start(), _after(0.005, slow_resolve_write))

    assert events[-2:] == ["write", "START"]


async def _after(delay, factory):
    await asyncio.sleep(delay)
    await factory()


def test_prefer_on_zero_is_written(preferences):
    """Matter firmware reports prefer_on 0 after each run; rows still apply."""
    preferences["prefer_on"] = 0
    payload = mode_payload(123, preferences, "mop_only")
    assert payload["prefer_type"] == 1
    assert all(row[3] == 2 for row in payload["room_preference"])


class _ArmDevice:
    def __init__(self, preferences, reply=None):
        self.preferences = preferences
        self.reply = reply
        self.sent = []

    async def send_jdm_command(self, method, params, timeout=10):
        if method == "service.get_map_list":
            return {"map_list": [{"id": 123, "cur": True}]}
        if method == "service.get_preference":
            return self.preferences
        self.sent.append((method, params))
        if isinstance(self.reply, Exception):
            raise self.reply
        return {}


@pytest.mark.asyncio
async def test_arm_rewrites_current_rows_unchanged(preferences):
    from custom_components.hass_dyson.spot_scrub import arm_room_preferences

    preferences["prefer_on"] = 0
    device = _ArmDevice(preferences)
    assert await arm_room_preferences(device) is True
    ((method, payload),) = device.sent
    assert method == "service.set_preference"
    assert payload["map_id"] == 123 and payload["prefer_type"] == 1
    for sent, read in zip(payload["room_preference"], preferences["room"]):
        assert len(sent) == 11 and sent[2] == 0
        assert sent[3:11] == read[3:11]


@pytest.mark.asyncio
async def test_arm_tolerates_nonzero_reply_and_bad_layout(preferences):
    from custom_components.hass_dyson.spot_scrub import arm_room_preferences

    assert (
        await arm_room_preferences(_ArmDevice(preferences, RuntimeError("1"))) is True
    )
    preferences["room"] = []
    device = _ArmDevice(preferences)
    assert await arm_room_preferences(device) is False
    assert device.sent == []


def test_room_plan_fills_dropped_rooms_and_wins_before_start(preferences):
    """A Matter start leaves only its own rooms; HA's plan restores the rest."""
    from custom_components.hass_dyson.spot_scrub import RoomPlan

    plan = RoomPlan(None, "serial")
    full = room_settings_payload(123, preferences, {1: {"cleaning_mode": "mop_only"}})
    plan.remember(full)
    # Robot after a Matter run: only room 2, vacuum only, prefer_on 1.
    truncated = {
        "prefer_on": 1,
        "room": [[2, "Room B", 2, 0, 0, 0, 0, 1, 0, 0, 1, 0]],
        "uv_switch": [[2, 1]],
    }
    filled = plan.fill_missing(123, truncated)
    assert [row[0] for row in filled["room"]] == [2, 1]
    assert filled["room"][1][3] == MODE_CODES["mop_only"]
    payload = plan.apply(123, room_settings_payload(123, filled, {}))
    by_id = {row[0]: row for row in payload["room_preference"]}
    assert by_id[2][3:10] == full["room_preference"][1][3:10]
    assert by_id[1][3] == MODE_CODES["mop_only"]
    assert plan.fill_missing(999, truncated) is truncated


@pytest.mark.asyncio
async def test_robot_start_clean_arms_rows_first(device):
    """START goes out only after the room rows are written again."""
    device._send_robot_command = AsyncMock()
    order = []
    device._send_robot_command.side_effect = lambda *_: order.append("start")

    async def arm(_device):
        order.append("arm")
        return True

    with (
        patch(
            "custom_components.hass_dyson.device.uses_jdm_commands",
            return_value=True,
        ),
        patch("custom_components.hass_dyson.spot_scrub.arm_room_preferences", arm),
    ):
        await device.robot_start_clean(cleaning_mode="global")
    assert order == ["arm", "start"]


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["RB05", "RB07"])
async def test_target_clean_sends_rectangle_without_room_preferences(model):
    """Target settings are local to the target, not room preference writes."""
    device = MagicMock(
        mqtt_prefix=model,
        is_connected=True,
        connection_status="Cloud",
        robot_state="INACTIVE_CHARGED",
        robot_dock_state="IDLE",
        robot_action_required_faults=[],
        robot_clean_id=None,
        robot_session_active=False,
    )
    device.send_jdm_command = AsyncMock(
        return_value={"map_list": [{"id": 123, "cur": True}]}
    )
    device.robot_start_clean = AsyncMock()
    coordinator = MagicMock(device=device)
    store = MagicMock(lock=asyncio.Lock(), target_start_pending=False)
    call = MagicMock(
        data=SERVICE_START_TARGET_CLEAN_SCHEMA(
            {"device_id": "device", "map_id": "123", "rectangle": [-1, 2, 3, 4]}
        )
    )
    with (
        patch(
            "custom_components.hass_dyson.services._get_coordinator_from_device_id",
            AsyncMock(return_value=coordinator),
        ),
        patch(
            "custom_components.hass_dyson.services.get_room_store", return_value=store
        ),
    ):
        await _handle_start_target_clean(MagicMock(), call)
    programme = device.robot_start_clean.await_args.kwargs["cleaning_programme"]
    assert programme["spotZones"] == [
        {
            "id": "1",
            "points": [
                {"x": -1, "y": 2},
                {"x": -1, "y": 4},
                {"x": 3, "y": 4},
                {"x": 3, "y": 2},
            ],
        }
    ]
    assert programme["defaultSpotZoneSettings"]["cleanType"] == "vacuum"
    assert all(
        call.args[0] == "service.get_map_list"
        for call in device.send_jdm_command.await_args_list
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("dock_state", "map_id", "cancel_fails", "error"),
    [
        ("IDLE", 456, False, ServiceValidationError),
        ("WASHING_MOP", 123, False, HomeAssistantError),
        ("DRYING_MOP", 123, True, HomeAssistantError),
    ],
)
async def test_target_clean_rejects_unsafe_start(
    dock_state, map_id, cancel_fails, error
):
    """Wrong maps, dock work and drying-cancel failure never send START."""
    device = MagicMock(
        mqtt_prefix="RB05",
        is_connected=True,
        connection_status="Cloud",
        robot_state="INACTIVE_CHARGED",
        robot_dock_state=dock_state,
        robot_action_required_faults=[],
        robot_clean_id=None,
        robot_session_active=False,
    )
    device.send_jdm_command = AsyncMock(
        return_value={"map_list": [{"id": map_id, "cur": True}]}
    )
    device.robot_start_clean = AsyncMock()
    device.robot_cancel_drying = AsyncMock(
        side_effect=RuntimeError("cancel failed") if cancel_fails else None
    )
    call = MagicMock(
        data=SERVICE_START_TARGET_CLEAN_SCHEMA(
            {"device_id": "device", "map_id": "123", "rectangle": [0, 0, 1, 1]}
        )
    )
    with (
        patch(
            "custom_components.hass_dyson.services._get_coordinator_from_device_id",
            AsyncMock(return_value=MagicMock(device=device)),
        ),
        patch(
            "custom_components.hass_dyson.services.get_room_store",
            return_value=MagicMock(lock=asyncio.Lock(), target_start_pending=False),
        ),
        pytest.raises(error),
    ):
        await _handle_start_target_clean(MagicMock(), call)
    device.robot_start_clean.assert_not_awaited()


@pytest.mark.asyncio
async def test_target_clean_cancels_drying_before_start():
    """Drying is cancelled and the active map rechecked before a target start."""
    device = MagicMock(
        mqtt_prefix="RB05",
        is_connected=True,
        connection_status="Cloud",
        robot_state="INACTIVE_CHARGED",
        robot_dock_state="DRYING_MOP",
        robot_action_required_faults=[],
        robot_clean_id=None,
        robot_session_active=False,
    )
    device.send_jdm_command = AsyncMock(
        return_value={"map_list": [{"id": 123, "cur": True}]}
    )
    device.robot_cancel_drying = AsyncMock()
    device.robot_start_clean = AsyncMock()
    call = MagicMock(
        data=SERVICE_START_TARGET_CLEAN_SCHEMA(
            {"device_id": "device", "map_id": 123, "rectangle": [0, 0, 1, 1]}
        )
    )
    with (
        patch(
            "custom_components.hass_dyson.services._get_coordinator_from_device_id",
            AsyncMock(return_value=MagicMock(device=device)),
        ),
        patch(
            "custom_components.hass_dyson.services.get_room_store",
            return_value=MagicMock(lock=asyncio.Lock(), target_start_pending=False),
        ),
    ):
        await _handle_start_target_clean(MagicMock(), call)
    device.robot_cancel_drying.assert_awaited_once()
    assert device.send_jdm_command.await_count == 2
    device.robot_start_clean.assert_awaited_once()


@pytest.mark.asyncio
async def test_target_clean_requires_cloud_connection():
    """The cloud-translated target command is not sent over unverified local MQTT."""
    device = MagicMock(
        mqtt_prefix="RB05",
        is_connected=True,
        connection_status="Local",
        robot_state="INACTIVE_CHARGED",
        robot_dock_state="IDLE",
        robot_action_required_faults=[],
    )
    device.robot_start_clean = AsyncMock()
    call = MagicMock(
        data=SERVICE_START_TARGET_CLEAN_SCHEMA(
            {"device_id": "device", "map_id": 123, "rectangle": [0, 0, 1, 1]}
        )
    )
    with (
        patch(
            "custom_components.hass_dyson.services._get_coordinator_from_device_id",
            AsyncMock(return_value=MagicMock(device=device)),
        ),
        patch(
            "custom_components.hass_dyson.services.get_room_store",
            return_value=MagicMock(lock=asyncio.Lock(), target_start_pending=False),
        ),
        pytest.raises(HomeAssistantError, match="cloud connection"),
    ):
        await _handle_start_target_clean(MagicMock(), call)
    device.robot_start_clean.assert_not_awaited()


@pytest.mark.asyncio
async def test_drying_cancel_reports_failed_publish(device):
    """A failed MQTT publish does not look like a successful drying cancellation."""
    device._mqtt_client.publish.return_value.is_published.return_value = False
    with pytest.raises(RuntimeError, match="not published"):
        await device.robot_cancel_drying()


@pytest.mark.asyncio
async def test_target_start_rejects_duplicate_until_session_observed(device):
    """Target and normal starts cannot overlap an unconfirmed or active job."""
    device._state_data = {"cleanId": "old"}
    device._send_robot_command = AsyncMock()
    await device.robot_start_clean(cleaning_mode="spotZoneConfigured")
    with pytest.raises(RuntimeError, match="previous robot start"):
        await device.robot_start_clean(cleaning_mode="global")
    device._state_data["cleanId"] = "new"
    device._robot_session_active = True
    with pytest.raises(RuntimeError, match="active cleaning session"):
        await device.robot_start_clean(cleaning_mode="spotZoneConfigured")
    device._robot_session_active = False
    await device.robot_start_clean(cleaning_mode="spotZoneConfigured")
    assert device._send_robot_command.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first_mode", "second_mode"),
    [("spotZoneConfigured", "global"), ("global", "spotZoneConfigured")],
)
async def test_concurrent_starts_are_serialized(device, first_mode, second_mode):
    """Only one start is sent when different start paths overlap."""
    sending = asyncio.Event()
    release = asyncio.Event()

    async def send(_command):
        sending.set()
        await release.wait()

    device._send_robot_command = AsyncMock(side_effect=send)
    with patch(
        "custom_components.hass_dyson.spot_scrub.arm_room_preferences",
        new_callable=AsyncMock,
    ):
        first = asyncio.create_task(device.robot_start_clean(cleaning_mode=first_mode))
        await sending.wait()
        second = asyncio.create_task(
            device.robot_start_clean(cleaning_mode=second_mode)
        )
        await asyncio.sleep(0)
        release.set()
        await first
        with pytest.raises(RuntimeError, match="previous robot start"):
            await second
    device._send_robot_command.assert_awaited_once()


@pytest.mark.asyncio
async def test_observed_session_clears_pending_without_clean_id(device):
    """An observed completed job permits another start even without a clean ID."""
    device._send_robot_command = AsyncMock()
    await device.robot_start_clean(cleaning_mode="spotZoneConfigured")
    device._update_robot_session("SPOT_CLEANING_RUNNING")
    device._update_robot_session("FULL_CLEAN_FINISHED")
    await device.robot_start_clean(cleaning_mode="spotZoneConfigured")
    assert device._send_robot_command.await_count == 2


@pytest.mark.asyncio
async def test_target_mode_telemetry_controls_pause_and_clears_after_session(device):
    """External target telemetry survives pause but not the next session."""
    device._send_robot_command = AsyncMock()
    device._current_connection_type = "Cloud"
    device._handle_current_state(
        {"state": "SPOT_CLEANING_RUNNING", "currentCleaningMode": "spotZoneConfigured"},
        "status",
    )
    device._handle_state_change({"newstate": "FULL_CLEAN_PAUSED"})
    await device.robot_resume()
    assert device._send_robot_command.await_args.args[0]["cleaningMode"] == (
        "spotZoneConfigured"
    )
    device._handle_state_change({"newstate": "FULL_CLEAN_FINISHED"})
    device._handle_state_change({"newstate": "FULL_CLEAN_RUNNING"})
    with pytest.raises(RuntimeError, match="not known"):
        await device.robot_pause()
    device._send_robot_command.assert_awaited_once()


@pytest.mark.asyncio
async def test_target_clean_does_not_arm_room_settings(device):
    """Target START does not write persistent room preferences."""
    device._send_robot_command = AsyncMock()
    with patch(
        "custom_components.hass_dyson.spot_scrub.arm_room_preferences",
        new_callable=AsyncMock,
    ) as arm:
        await device.robot_start_clean(
            cleaning_mode="spotZoneConfigured", cleaning_programme={}
        )
    arm.assert_not_awaited()
    assert device._send_robot_command.await_args.args[0]["mode-reason"] == "RAPP"


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["robot_pause", "robot_resume"])
async def test_target_session_control_includes_cleaning_mode(method):
    """Target pause and resume identify the target clean to Dyson."""
    device = MagicMock(
        mqtt_prefix="RB05",
        is_connected=True,
        robot_current_cleaning_mode="spotZoneConfigured",
        connection_status="Cloud",
    )
    device._send_robot_command = AsyncMock()
    await getattr(DysonDevice, method)(device)
    assert device._send_robot_command.await_args.args[0]["cleaningMode"] == (
        "spotZoneConfigured"
    )


@pytest.mark.parametrize(
    "rectangle",
    [[0, 0, 0, 1], [1, 0, 0, 1], [0, 0, float("nan"), 1], [True, 0, 1, 1]],
)
def test_target_rectangle_rejects_invalid_values(rectangle):
    """Invalid or unsafe geometry cannot become a robot command."""
    from custom_components.hass_dyson.spot_scrub import target_rectangle_points

    with pytest.raises(ValueError):
        target_rectangle_points(rectangle)


@pytest.mark.asyncio
async def test_arm_reports_unconfirmed_write(preferences):
    """A write that times out is reported, and the start still goes ahead."""
    from custom_components.hass_dyson.spot_scrub import arm_room_preferences

    device = _ArmDevice(preferences, TimeoutError())
    assert await arm_room_preferences(device) is False
    assert [method for method, _ in device.sent] == ["service.set_preference"]


@pytest.mark.asyncio
async def test_room_plan_is_stored_per_robot(preferences):
    """With a real hass the plan is loaded once and saved after each write."""
    from homeassistant.core import HomeAssistant

    from custom_components.hass_dyson.spot_scrub import RoomPlan

    stored = {"123": {"1": {"row": [1, "Room A", 0, 2, 0, 1, 0, 0, 1, 0, 1]}}}
    with patch("homeassistant.helpers.storage.Store") as store_cls:
        store = store_cls.return_value
        store.async_load = AsyncMock(return_value=stored)
        plan = RoomPlan(MagicMock(spec=HomeAssistant), "TEST-SERIAL")
        await plan.async_load()
        await plan.async_load()
    assert store_cls.call_args.args[1:] == (1, "hass_dyson.room_plan.TEST-SERIAL")
    store.async_load.assert_awaited_once()
    assert plan.rooms(123) == stored["123"]
    plan.remember(room_settings_payload(123, preferences, {}))
    ((data_func, delay),) = [c.args for c in store.async_delay_save.call_args_list]
    assert delay == 2 and set(data_func()["123"]) == {"1", "2"}


def test_room_plan_ignores_unusable_writes(preferences):
    """Payloads without a map or rows, and unplanned rooms, are left alone."""
    from custom_components.hass_dyson.spot_scrub import RoomPlan

    plan = RoomPlan(None, "serial")
    plan.remember({"room_preference": []})
    plan.remember({"map_id": 123, "room_preference": "bad"})
    assert plan.rooms(123) == {}
    full = room_settings_payload(123, preferences, {})
    plan.remember({**full, "room_preference": full["room_preference"][:1]})
    payload = plan.apply(123, full)
    assert payload["room_preference"][1] == full["room_preference"][1]


@pytest.mark.asyncio
async def test_sent_room_rows_are_remembered(device, preferences):
    """Only a set_preference HA publishes is kept in the room plan."""
    from custom_components.hass_dyson.spot_scrub import get_room_plan

    def publish(topic, payload):
        request = json.loads(payload)
        device._notify_callbacks(
            topic.replace("command", "status"),
            dict(request, code=0, data={"result": 0}),
        )
        return MagicMock(rc=0)

    device._mqtt_client.publish.side_effect = publish
    await device.send_jdm_command("service.get_preference", {})
    assert get_room_plan(device).rooms(123) == {}
    await device.send_jdm_command(
        "service.set_preference", room_settings_payload(123, preferences, {})
    )
    assert set(get_room_plan(device).rooms(123)) == {"1", "2"}
