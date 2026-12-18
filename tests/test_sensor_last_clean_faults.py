"""Faults on the Last Clean sensor, parsed from real clean-maps records."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from libdyson_rest.models.robot import CleanRecord

from custom_components.hass_dyson.sensor import DysonLastCleanSensor


def _event(name, time, **fields):
    """A v1 cleanTimeline event: the API sends all nine keys on every event."""
    event = {
        "eventName": name,
        "time": time,
        "zone": None,
        "targetZone": None,
        "persistentMapId": None,
        "reason": None,
        "faultCode": None,
        "faultType": None,
        "faultLocation": None,
    }
    event.update(fields)
    return event


def _v1_record(timeline):
    """A v1 (360 Vis Nav) clean-maps record, ids anonymised."""
    return {
        "cleanId": "36000000-0000-0000-0000-000000000000",
        "sequenceNumber": 5,
        "cleanTimeline": timeline,
        "persistentMap": {
            "id": "00000000-0000-0000-0000-000000000000",
            "cleanMapPosition": {"angle": 0, "x": 6450, "y": -51},
        },
    }


# A real Vis Nav clean that ended with the dock fault, trimmed to one zone
# visit; the events keep the API's order.
FAULTED_V1_TIMELINE = [
    _event("RUN_STARTED", "2026-12-16T07:07:13Z"),
    _event(
        "PERSISTENT_MAP_CHANGED",
        "2026-12-16T07:07:30Z",
        persistentMapId="00000000-0000-0000-0000-000000000000",
    ),
    _event("ZONE_LEFT", "2026-12-16T07:07:33Z", zone="0"),
    _event("ZONE_ENTERED", "2026-12-16T07:07:33Z", zone="10"),
    _event("TRAVERSE_STARTED", "2026-12-16T07:07:46Z", targetZone="4"),
    _event("CLEAN_STARTED", "2026-12-16T07:08:18Z"),
    _event("CLEAN_ENDED", "2026-12-16T07:21:11Z"),
    _event(
        "FAULT_REPLACE_ON_DOCK",
        "2026-12-16T07:37:00Z",
        faultCode="9.2.-1",
        faultType="CHARGE_STATION",
    ),
    _event("RUN_ENDED", "2026-12-16T07:37:00Z"),
]


@pytest.fixture
def mock_robot_coordinator():
    """A robot coordinator with no MQTT clean to stitch zones from."""
    coordinator = MagicMock()
    coordinator.serial_number = "VS9-GB-HJA0000A"
    coordinator.device_name = "Vis Nav"
    coordinator.device = None
    return coordinator


async def _attrs(coordinator, raw_record):
    """Run the Last Clean sensor's update on one record parsed by libdyson-rest."""
    sensor = DysonLastCleanSensor(coordinator, 0)
    with patch(
        "custom_components.hass_dyson.sensor.fetch_clean_maps",
        new=AsyncMock(return_value=[CleanRecord.from_dict(raw_record)]),
    ):
        await sensor.async_update()
    return sensor._attr_extra_state_attributes


class TestLastCleanFaults:
    """Last Clean fault_count and faults, from records parsed by libdyson-rest."""

    @pytest.mark.asyncio
    async def test_v1_dock_fault_is_counted_and_listed(self, mock_robot_coordinator):
        """A Vis Nav clean that ended in a dock fault counts and lists it."""
        attrs = await _attrs(mock_robot_coordinator, _v1_record(FAULTED_V1_TIMELINE))
        assert attrs["fault_count"] == 1
        assert attrs["faults"] == [
            {
                "time": "2026-12-16T07:37:00Z",
                "event": "FAULT_REPLACE_ON_DOCK",
                "code": "9.2.-1",
                "subsystem": "CHARGE_STATION",
                "name": None,
            }
        ]

    @pytest.mark.asyncio
    async def test_v1_clean_without_fault_events_reports_none(
        self, mock_robot_coordinator
    ):
        """A Vis Nav clean with no fault events reports zero and an empty list."""
        timeline = [e for e in FAULTED_V1_TIMELINE if e["faultCode"] is None]
        attrs = await _attrs(mock_robot_coordinator, _v1_record(timeline))
        assert attrs["fault_count"] == 0
        assert attrs["faults"] == []

    @pytest.mark.asyncio
    async def test_v1_fault_state_without_a_code_is_not_counted(
        self, mock_robot_coordinator
    ):
        """An event without a fault code is not counted, even under a FAULT_* name."""
        getting_info = _event("FAULT_GETTING_INFO", "2026-12-16T07:36:30Z")
        timeline = [*FAULTED_V1_TIMELINE[:7], getting_info, *FAULTED_V1_TIMELINE[7:]]
        attrs = await _attrs(mock_robot_coordinator, _v1_record(timeline))
        assert attrs["fault_count"] == 1
        assert [f["code"] for f in attrs["faults"]] == ["9.2.-1"]

    @pytest.mark.asyncio
    async def test_v1_fault_with_location_is_listed_in_timeline_order(
        self, mock_robot_coordinator
    ):
        """Two faults in one clean are listed in timeline order, location dropped."""
        lift = _event(
            "FAULT_USER_RECOVERABLE",
            "2026-12-16T07:15:00Z",
            faultCode="23.3.-1",
            faultType="LIFT",
            faultLocation={"x": 1200, "y": -340},
        )
        timeline = [*FAULTED_V1_TIMELINE[:6], lift, *FAULTED_V1_TIMELINE[6:]]
        attrs = await _attrs(mock_robot_coordinator, _v1_record(timeline))
        assert attrs["fault_count"] == 2
        assert [(f["event"], f["code"]) for f in attrs["faults"]] == [
            ("FAULT_USER_RECOVERABLE", "23.3.-1"),
            ("FAULT_REPLACE_ON_DOCK", "9.2.-1"),
        ]
        assert attrs["faults"][0] == {
            "time": "2026-12-16T07:15:00Z",
            "event": "FAULT_USER_RECOVERABLE",
            "code": "23.3.-1",
            "subsystem": "LIFT",
            "name": None,
        }

    @pytest.mark.asyncio
    async def test_v2_faults_carry_dysons_name_where_published(
        self, mock_robot_coordinator
    ):
        """Spot+Scrub codes get Dyson's name; unpublished codes keep name None."""
        record = {
            "cleanId": "c2",
            "startTime": 1752480000,
            "endTime": 1752483600,
            "cleanDuration": 60,
            "areaCleaned": 18.5,
            "isSpotClean": False,
            "zones": [],
            "faults": [
                {"type": "2108", "x": -0.449, "y": 0.003},
                {"type": "630", "x": 2.1, "y": -1.4},
            ],
        }
        attrs = await _attrs(mock_robot_coordinator, record)
        assert attrs["fault_count"] == 2
        assert attrs["faults"] == [
            {
                "time": None,
                "event": None,
                "code": "2108",
                "subsystem": None,
                "name": None,
            },
            {
                "time": None,
                "event": None,
                "code": "630",
                "subsystem": None,
                "name": "Wet roller stuck",
            },
        ]
