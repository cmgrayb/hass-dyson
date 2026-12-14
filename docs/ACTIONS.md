# HASS-Dyson Actions

## Get Cloud Devices Action

### Description

The Get Cloud Devices Action is added to Home Assistant when a cloud account is defined in the Dyson integration

The Action has two options:

1. Account E-mail: the email address or mobile number associated with the desired account to query
    - If this is unconfigured or blank, the first account found will be queried
2. Sanitize Data: when run with this option selected and set to true, the action will return only the data that the developers will need to assist in adding a missing feature, with no identifiable or unique information included

### Purpose

Retrieve device data from the Dyson API

### Intended Use Cases

#### Home Assistant Native Manual Device Support

When Sanitize is set to off or false, the action will return all of the information required to create a manual device in the integration.

Note: When adding devices in this manner, some sensors and data, such as firmware, will not be available or show as unknown.

To create manual devices with a temporary cloud account connection:

1. Create a Dyson Cloud Account configuration.
2. When configuring Cloud Account Settings, deselect the options to `Poll for new devices` and `Automatically add discovered devices`
3. In Developer Tools > Actions, run Get Cloud Devices (hass_dyson.get_cloud_devices) with `Sanitize Data` unconfigured or off
4. Use the information returned to configure your devices manually
5. The cloud account may be removed at any time without affecting the manually added devices

#### Feature Request Device Information

When Sanitize is set to on or true, the action will return issue-safe information that the developers of the integration will need.
This data contains no identifiable or private information about your specific device, only the metadata required to identify the type of device that it is.

Including the output of the action in sanitize data mode will greatly improve the speed of resolution of your feature request or bug report.

## Refresh Account Data Action

### Description

The Refresh Account Data Action is added to Home Assistant when a cloud account is defined in the Dyson integration.

The Action has one optional parameter:

1. Device ID: the device identifier of a specific device to refresh
    - If this is unconfigured or blank, all devices will be refreshed

### Purpose

Manually trigger a refresh of device data from the Dyson cloud service for troubleshooting or immediate updates.

### Intended Use Cases

#### Troubleshooting Device State Issues

When device states appear out of sync or stale, this action can force an immediate refresh of device data from the cloud.

#### After Manual Device Changes

If you've made changes to a device through the Dyson app or physical controls, use this action to immediately sync those changes to Home Assistant.

## Set Sleep Timer Action

### Description

The Set Sleep Timer Action is available for individual Dyson devices that support sleep timer functionality.

The Action has two required parameters:

1. Device ID: the device identifier for the target device
2. Minutes: the sleep timer duration in minutes (15-540 minutes / 15 minutes to 9 hours)

### Purpose

Set a sleep timer on a Dyson device to automatically turn off after the specified duration.

### Intended Use Cases

#### Scheduled Device Shutdown

Set the device to automatically turn off after a specific duration, useful for bedtime routines or energy saving.

## Cancel Sleep Timer Action

### Description

The Cancel Sleep Timer Action is available for individual Dyson devices that support sleep timer functionality.

The Action has one required parameter:

1. Device ID: the device identifier for the target device

### Purpose

Cancel any active sleep timer on a Dyson device.

### Intended Use Cases

#### Manual Timer Cancellation

Remove an existing sleep timer if you want the device to continue running indefinitely.

## Set Oscillation Angles Action

### Description

The Set Oscillation Angles Action is available for individual Dyson devices that support oscillation angle control.

The Action has three required parameters:

1. Device ID: the device identifier for the target device
2. Lower Angle: the lower bound of oscillation in degrees (0-350°)
3. Upper Angle: the upper bound of oscillation in degrees (0-350°)

Note: Lower angle must be less than or equal to upper angle.

### Purpose

Configure the oscillation range for devices that support directional airflow control.

### Intended Use Cases

#### Targeted Airflow

Set specific oscillation angles to direct airflow to particular areas of a room or avoid obstacles.

#### Zone Control

Configure the device to oscillate only within a specific zone rather than the full range.

## Reset Filter Action

### Description

The Reset Filter Action is available for individual Dyson devices that have replaceable filters.

The Action has two required parameters:

1. Device ID: the device identifier for the target device
2. Filter Type: the type of filter to reset ("hepa", "carbon", or "both")

### Purpose

Reset the filter life counter after replacing filters, ensuring accurate filter life monitoring.

### Intended Use Cases

#### Post-Filter Replacement

After replacing a HEPA filter, carbon filter, or both, use this action to reset the filter life counters to 100%.

#### Maintenance Tracking

Ensure the device accurately tracks filter usage and provides correct replacement notifications.

## Start Target Clean Action

Start one rectangle on the active map of a Spot+Scrub robot. The rectangle is
`[x_min, y_min, x_max, y_max]` in robot metres, not image pixels. This is
different from `start_zone_clean`, which selects named rooms.

```yaml
action: hass_dyson.start_target_clean
data:
  device_id: "<device ID>"
  map_id: "<active map ID>"
  rectangle: [-1.2, 0.3, 0.6, 1.5]
  cleaning_mode: vacuumAndMop
  vacuum_power: auto
  water_level: low
  mop_passes: 1
  dry_passes: 1
```

The mode may be `vacuum`, `vacuumAndMop`, `mop`, or `vacuumThenMop`; its
default is `vacuum`. Power defaults to `auto`, water to `low`, and both pass
counts to 1. A `mop_passes` value of 2 repeats the clean; `dry_passes: 2` did
not produce a second vacuum pass in the reference RB05 hardware tests. Target
settings do not change saved room preferences.

The robot must have an active cloud connection, report a ready state, and the
action verifies the active map. Dyson's cloud translates the target command;
local-only target cleaning has not been verified.
Starting while drying requests cancellation of drying first; washing blocks the
start. After a start is sent, another Spot+Scrub start is blocked until robot
telemetry confirms a new session. If confirmation never arrives, reload the
integration after checking the robot before trying again. A sent command is not
confirmation that cleaning began.

The floor-plan image can expose `map_calibration` for an unrotated locally
rendered image. Rotated images expose `map_transform` instead: its six
`world_to_image` values describe `x_pixel = a*x + b*y + c` and
`y_pixel = d*x + e*y + f`. Both include map ID, image dimensions and a SHA-256
fingerprint. Calibration is withheld for an unknown or mismatched reported map
and for images without a verified transform. For Spot+Scrub/JDM devices, the
floor plan and transform are rendered from the confirmed active persistent map,
so a reconnect or map switch does not require starting another clean.
Calibration remains unavailable when the robot does not report an active map
and the cloud does not identify exactly one current map. A card must verify the
image hash, map and readiness and support the relevant transform; the planner
card's hass-dyson adapter requires a separate update.

A valid rectangle does not guarantee that the area is reachable or free of
obstacles. Floor plans use the active persistent map, but the available API
does not provide a map revision to confirm its geometry. Supervise the first
run, re-create targets after remapping, and check the robot's current map
before replaying a saved action. Hardware validation of RB07 is still needed.

## Set Room Cleaning Modes Action

### Description

The Set Room Cleaning Modes Action is available for Dyson Spot+Scrub (RB05) robots.

The Action has two required parameters:

1. Device ID: the device identifier for the target robot
2. Room Modes: a mapping of room ID or MyDyson room name to either a cleaning mode ("vacuum_only", "vacuum_and_mop", "mop_only" or "vacuum_then_mop") or a mapping of settings:
   - `cleaning_mode`: as above
   - `vacuum_power`: "auto", "quick", "quiet" or "boost"
   - `hydration`: "very_low", "low", "medium" or "high"
   - `wash_repetitions`: 1 or 2

Rooms and settings that are not listed keep their current value. Room IDs and the current settings are shown in the `room_settings` attribute of the robot's Cleaning mode select. The robot must be docked or have finished cleaning, and the change is confirmed by reading the room preferences back from the robot. No clean is started.

### Purpose

Set per-room cleaning behaviour from Home Assistant, as the MyDyson app's per-room settings do. The Cleaning mode select sets one mode for every room.

### Intended Use Cases

#### Mopping Without Carpeted Rooms

```yaml
action: hass_dyson.set_room_cleaning_modes
data:
  device_id: <robot device id>
  room_modes:
    Kitchen: mop_only
    Bedroom: vacuum_only
    Living room:
      cleaning_mode: vacuum_then_mop
      hydration: high
      wash_repetitions: 2
```

#### Mode Presets for Voice Assistants and Matter Bridges

Map a small set of presets (for example a dropdown helper exposed through a Matter bridge) to full per-room plans with an automation.

## Set Robot Schedule Action

### Description

The Set Robot Schedule Action is available for Dyson Spot+Scrub robots (RB05 and RB07). These robots keep their cleaning schedules on the robot itself, and the MyDyson app shows whatever the robot holds.

Parameters:

1. Device ID (required): the device identifier for the target robot
2. Schedule ID (optional): the schedule to change. Leave it out to create a new schedule.
3. Days: any of "mon", "tue", "wed", "thu", "fri", "sat", "sun" (full day names also work). Required for a new schedule.
4. Time: local start time. Required for a new schedule.
5. Enabled: whether the schedule is switched on. New schedules default to on.
6. Rooms: optional non-empty ordered list of room IDs or names. The requested order is written to the schedule, but the robot's physical cleaning order has not yet been verified.
7. Room Modes: optional per-room settings for this schedule, in the same form as the Set Room Cleaning Modes Action.

New schedules inherit the robot's current room settings and, if Rooms is omitted, its current room selection. For existing schedules, omitted room selection and unspecified room settings are preserved, including when changing Room Modes. An explicit empty list, unknown or ambiguous room names, unknown IDs, and duplicate references to a room are rejected. Numeric IDs take precedence over names consisting entirely of digits when they match an ID.

Room-related changes are rejected if Home Assistant knows its schedule copy is out of sync, or if the schedule's map, room rows, or UV settings cannot be safely matched to the current map. Resynchronize the schedule or check the current map before trying again.

The action returns the schedule (`schedule_id`, `enabled`, `days`, `time`, `repeat`, `rooms`, `room_ids`, `room_selection_complete`, `map_id`). `rooms` and `room_ids` contain selected room names and their corresponding integer IDs in payload order; that order is not a verified cleaning order. `room_selection_complete` is false when the room selection cannot be fully interpreted, so the lists may be partial or empty. An empty list with `room_selection_complete: true` means no rooms are selected.

Each schedule also gets a switch entity to turn it on or off, the robot's Schedules sensor lists every schedule, and the Schedule calendar shows the enabled ones. The sensor and switch expose the same selection fields as the action response. The calendar displays selected names and indicates when the list is incomplete or unknown.

The same selection interpretation is used for JDM robots; selection-specific capture evidence is currently from RB05. Explicit selection writes and their physical execution have not yet been verified on a robot. A successful action confirms that the robot accepted the command, not that its full schedule or cleaning order was independently read back.

Home Assistant keeps its own copy of the schedules: the robot only reports a summary (count and checksum). Schedules created or changed in MyDyson while Home Assistant is connected are picked up automatically. If one was changed while Home Assistant was not running, a repair issue appears and the Schedules sensor's `in_sync` attribute turns false; switching that schedule off and on again in MyDyson resyncs it.

The robot summarizes only the schedules of its active map, so Home Assistant compares each map separately: `in_sync` (and the repair issue) describes the active map, reported as the Schedules sensor's `active_map_id`, and schedules on other maps are kept untouched. Every schedule carries its `map_id` so cards can filter by map.

Room-selection completeness describes the stored order's format; it does not mean that Home Assistant's copy is in sync with the robot.

### Purpose

Create, change, enable/disable and delete robot schedules from Home Assistant, as the MyDyson app does.

### Intended Use Cases

#### Weekday Morning Clean

```yaml
action: hass_dyson.set_robot_schedule
data:
  device_id: <robot device id>
  days: [mon, tue, wed, thu, fri]
  time: "08:15"
  rooms: [Kitchen, "10"]
  room_modes:
    Kitchen: vacuum_then_mop
response_variable: schedule
```

#### Pause Schedules While Away

Turn the schedule switches off from a presence automation, and back on when someone is home.

## Delete Robot Schedule Action

### Description

The Delete Robot Schedule Action is available for Dyson Spot+Scrub robots (RB05 and RB07). It has two required parameters: Device ID and Schedule ID (shown on the robot's Schedules sensor and on each schedule switch). MyDyson no longer shows the schedule afterwards.

### Purpose

Remove a robot schedule from Home Assistant. If Home Assistant still lists a schedule that was already deleted in MyDyson while Home Assistant was not running, this action also removes Home Assistant's stale copy.
