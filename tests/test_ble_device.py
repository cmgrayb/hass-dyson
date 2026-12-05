"""Unit tests for ble_device.py — DysonBLEDevice and supporting utilities."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.hass_dyson.ble_device import (
    DysonBLEDevice,
    DysonFragmentAssembler,
    build_reauth_payload_a,
    build_reauth_payload_c,
    fragment_dyson_message,
    g20c_encrypt,
    ha_to_raw_brightness,
    ha_to_raw_brightness_lumens,
    hkdf_derive_aes_key,
    kelvin_to_mired,
    mired_to_kelvin,
    raw_lumens_to_ha_brightness,
    raw_to_ha_brightness,
)
from custom_components.hass_dyson.const import (
    EVENT_BLE_STATE_CHANGE,
)

# ── Fragment assembler ────────────────────────────────────────────────────────


class TestDysonFragmentAssembler:
    """Tests for DysonFragmentAssembler."""

    def test_single_fragment_message(self):
        """A single fragment carries 0x80|0 as header and assembles immediately."""
        asm = DysonFragmentAssembler()
        # header=0x80 (first+only), type=0x01, payload=[0xAA, 0xBB]
        fragment = bytes([0x80, 0x01, 0xAA, 0xBB])
        msg = asm.feed(fragment)
        assert msg is not None
        assert msg.type_id == 0x01
        assert msg.payload == bytes([0xAA, 0xBB])

    def test_two_fragment_message(self):
        """Two-fragment messages are reassembled correctly."""
        asm = DysonFragmentAssembler()
        # Fragment 1: header=0x81 (first,2 total), type=0x06, data=[0x01]
        f1 = bytes([0x81, 0x06, 0x01])
        result = asm.feed(f1)
        assert result is None, "Should not return before second fragment"
        # Fragment 2: header=0x01 (index 1), data=[0x02, 0x03]
        f2 = bytes([0x01, 0x02, 0x03])
        result = asm.feed(f2)
        assert result is not None
        assert result.type_id == 0x06
        assert result.payload == bytes([0x01, 0x02, 0x03])

    def test_reset_on_new_first_fragment(self):
        """Receiving a new first fragment mid-stream resets state."""
        asm = DysonFragmentAssembler()
        # Partial 3-fragment message
        asm.feed(bytes([0x82, 0x05, 0xAA]))  # first of 3
        asm.feed(bytes([0x01, 0xBB]))  # second of 3
        # New first fragment interrupts
        result = asm.feed(bytes([0x80, 0x07, 0xCC]))
        assert result is not None
        assert result.type_id == 0x07
        assert result.payload == bytes([0xCC])

    def test_empty_fragment_returns_none(self):
        """Empty bytes yield None without raising."""
        asm = DysonFragmentAssembler()
        assert asm.feed(b"") is None

    def test_first_fragment_too_short_raises(self):
        """A 1-byte first fragment raises ValueError."""
        asm = DysonFragmentAssembler()
        with pytest.raises(ValueError):
            asm.feed(bytes([0x80]))

    def test_orphan_continuation_fragment_returns_none(self):
        """Continuation fragment without a preceding first fragment returns None."""
        asm = DysonFragmentAssembler()
        assert asm.feed(bytes([0x01, 0xAA])) is None

    def test_duplicated_fragments_assemble_once(self):
        """Every fragment delivered twice still yields one intact message.

        BlueZ can deliver each GATT notification twice after a reconnect.  The
        82-byte PayloadB spans five fragments; before duplicates were ignored,
        the repeat of fragment 1 reset the assembler and the message was lost.
        """
        payload = bytes(range(82))
        frags = fragment_dyson_message(0x07, payload, capacity=20)
        assert len(frags) == 5
        asm = DysonFragmentAssembler()
        messages = []
        for frag in frags:
            for _ in range(2):
                msg = asm.feed(frag)
                if msg is not None:
                    messages.append(msg)
        assert len(messages) == 1
        assert messages[0].type_id == 0x07
        assert messages[0].payload == payload

    def test_out_of_sequence_fragment_still_resets(self):
        """A skipped fragment index still discards the partial message."""
        asm = DysonFragmentAssembler()
        asm.feed(bytes([0x82, 0x05, 0xAA]))  # first of 3
        assert asm.feed(bytes([0x02, 0xCC])) is None  # index 1 skipped
        # State was reset, so the real fragment 1 is now an orphan.
        assert asm.feed(bytes([0x01, 0xBB])) is None

    def test_same_index_different_data_resets(self):
        """A fragment repeating the last index with different bytes is not ignored."""
        asm = DysonFragmentAssembler()
        asm.feed(bytes([0x82, 0x05, 0xAA]))  # first of 3
        assert asm.feed(bytes([0x01, 0xBB])) is None
        assert asm.feed(bytes([0x01, 0xEE])) is None  # same index, new data
        # Partial message was discarded, so the final fragment cannot complete it.
        assert asm.feed(bytes([0x02, 0xCC])) is None


# ── Fragment builder ──────────────────────────────────────────────────────────


class TestFragmentDysonMessage:
    """Tests for fragment_dyson_message."""

    def test_short_payload_fits_single_fragment(self):
        """Short message produces one fragment."""
        frags = fragment_dyson_message(0x01, bytes(5), capacity=20)
        assert len(frags) == 1
        assert frags[0][0] == 0x80  # first+only; 0 more follow
        assert frags[0][1] == 0x01  # type id

    def test_long_payload_is_split(self):
        """Payload spanning 3 frames is split correctly."""
        # capacity=10 → 9 data bytes per frame
        # type+payload = 1 + 20 = 21 bytes → ceil(21/9) = 3 fragments
        frags = fragment_dyson_message(0x06, bytes(20), capacity=10)
        assert len(frags) == 3
        # First fragment header: 0x80 | (3-1) = 0x82
        assert frags[0][0] == 0x82
        # Second fragment header: index=1
        assert frags[1][0] == 0x01
        # Third fragment header: index=2
        assert frags[2][0] == 0x02

    def test_roundtrip_with_assembler(self):
        """Fragment then reassemble yields original message."""
        payload = bytes(range(50))
        frags = fragment_dyson_message(0x08, payload, capacity=20)
        asm = DysonFragmentAssembler()
        result = None
        for f in frags:
            result = asm.feed(f)
        assert result is not None
        assert result.type_id == 0x08
        assert result.payload == payload

    def test_invalid_capacity_raises(self):
        """Capacity < 2 raises ValueError."""
        with pytest.raises(ValueError, match="capacity"):
            fragment_dyson_message(0x01, b"\x00", capacity=1)


# ── Cryptography ──────────────────────────────────────────────────────────────


class TestHKDFDeriveAESKey:
    """Tests for hkdf_derive_aes_key."""

    def test_returns_sixteen_bytes(self):
        """Derived key is always 16 bytes."""
        ltk = b"\xde\xad\xbe\xef" * 8
        key = hkdf_derive_aes_key(ltk)
        assert isinstance(key, bytes)
        assert len(key) == 16

    def test_deterministic(self):
        """Same LTK always produces same key."""
        ltk = os.urandom(32)
        assert hkdf_derive_aes_key(ltk) == hkdf_derive_aes_key(ltk)

    def test_different_ltks_different_keys(self):
        """Different LTKs produce different keys."""
        key1 = hkdf_derive_aes_key(b"\x00" * 16)
        key2 = hkdf_derive_aes_key(b"\xff" * 16)
        assert key1 != key2

    def test_matches_expected_derivation(self):
        """Manual HKDF derivation matches function output."""
        from custom_components.hass_dyson.const import BLE_HKDF_INFO

        ltk = b"\x01\x02\x03\x04" * 4
        prk = hmac.new(b"", ltk, hashlib.sha256).digest()
        expected = hmac.new(prk, BLE_HKDF_INFO + b"\x01", hashlib.sha256).digest()[:16]
        assert hkdf_derive_aes_key(ltk) == expected


class TestG20CEncrypt:
    """Tests for the g20c Encrypt-then-MAC scheme."""

    def test_output_is_64_bytes(self):
        """g20c output for 16-byte plaintext is always 64 bytes."""
        key = os.urandom(16)
        pt = os.urandom(16)
        ct = g20c_encrypt(key, pt)
        assert len(ct) == 64

    def test_output_is_nondeterministic(self):
        """Two calls with the same key/plaintext produce different outputs (random IV)."""
        key = os.urandom(16)
        pt = os.urandom(16)
        assert g20c_encrypt(key, pt) != g20c_encrypt(key, pt)

    def test_structure_iv_ct_mac(self):
        """Output has correct IV(16) + CT(16) + MAC(32) structure."""
        key = os.urandom(16)
        out = g20c_encrypt(key, b"\x00" * 16)
        iv = out[:16]
        ct = out[16:32]
        mac = out[32:]
        assert len(iv) == 16
        assert len(ct) == 16
        assert len(mac) == 32
        # Verify MAC matches
        expected_mac = hmac.new(key, ct, hashlib.sha256).digest()
        assert mac == expected_mac


class TestBuildReauthPayloads:
    """Tests for PayloadA and PayloadC builders."""

    ACCOUNT_UUID = "12345678-1234-1234-1234-123456789abc"

    def test_payload_a_is_82_bytes(self):
        """PayloadA is always 82 bytes."""
        key = os.urandom(16)
        nonce = os.urandom(16)
        pa = build_reauth_payload_a(self.ACCOUNT_UUID, key, nonce)
        assert len(pa) == 82

    def test_payload_a_starts_with_uuid_and_padding(self):
        """PayloadA begins with UUID bytes followed by two zero bytes."""
        import uuid as _uuid

        key = os.urandom(16)
        nonce = os.urandom(16)
        pa = build_reauth_payload_a(self.ACCOUNT_UUID, key, nonce)
        assert pa[:16] == _uuid.UUID(self.ACCOUNT_UUID).bytes
        assert pa[16:18] == b"\x00\x00"

    def test_payload_c_is_66_bytes(self):
        """PayloadC is always 66 bytes."""
        key = os.urandom(16)
        challenge = os.urandom(16)
        pc = build_reauth_payload_c(key, challenge)
        assert len(pc) == 66

    def test_payload_c_starts_with_padding(self):
        """PayloadC starts with two zero padding bytes."""
        key = os.urandom(16)
        pc = build_reauth_payload_c(key, os.urandom(16))
        assert pc[:2] == b"\x00\x00"


# ── Scaling ───────────────────────────────────────────────────────────────────


class TestBrightnessScaling:
    """Tests for ha_to_raw_brightness / raw_to_ha_brightness."""

    @pytest.mark.parametrize(
        "ha, expected_raw",
        [
            (0, 1),  # minimum raw is always 1
            (128, 50),  # ~50 %
            (255, 100),  # 100 %
            (2, 1),  # rounds to 1
        ],
    )
    def test_ha_to_raw(self, ha, expected_raw):
        assert ha_to_raw_brightness(ha) == expected_raw

    @pytest.mark.parametrize(
        "raw, expected_ha",
        [
            (0, 0),
            (50, 128),  # approximately 128
            (100, 255),
        ],
    )
    def test_raw_to_ha(self, raw, expected_ha):
        assert abs(raw_to_ha_brightness(raw) - expected_ha) <= 1

    def test_ha_to_raw_negative_clamps(self):
        assert ha_to_raw_brightness(-5) == 1

    def test_ha_to_raw_over_255_clamps(self):
        assert ha_to_raw_brightness(300) == 100


class TestBrightnessLumensScaling:
    """Tests for ha_to_raw_brightness_lumens / raw_lumens_to_ha_brightness."""

    def test_ha_zero_maps_to_min_lumens(self):
        """HA brightness 0 maps to minimum lamp lumens (100)."""
        assert ha_to_raw_brightness_lumens(0) == 100

    def test_ha_max_maps_to_max_lumens(self):
        """HA brightness 255 maps to maximum lamp lumens (1000)."""
        assert ha_to_raw_brightness_lumens(255) == 1000

    def test_ha_negative_clamps_to_min(self):
        assert ha_to_raw_brightness_lumens(-10) == 100

    def test_ha_over_255_clamps_to_max(self):
        assert ha_to_raw_brightness_lumens(300) == 1000

    def test_midpoint_is_in_range(self):
        lm = ha_to_raw_brightness_lumens(128)
        assert 100 <= lm <= 1000

    def test_roundtrip(self):
        """Converting HA→lumens→HA stays within 1 HA unit."""
        for ha in (0, 64, 128, 191, 255):
            lm = ha_to_raw_brightness_lumens(ha)
            ha_back = raw_lumens_to_ha_brightness(lm)
            assert abs(ha_back - ha) <= 1, (
                f"roundtrip failed for ha={ha}: got {ha_back}"
            )

    def test_lumens_min_maps_to_ha_zero(self):
        assert raw_lumens_to_ha_brightness(100) == 0

    def test_lumens_max_maps_to_ha_255(self):
        assert raw_lumens_to_ha_brightness(1000) == 255


class TestColorTempScaling:
    """Tests for kelvin_to_mired / mired_to_kelvin."""

    def test_kelvin_to_mired_2700(self):
        assert kelvin_to_mired(2700) == 370

    def test_kelvin_to_mired_6500(self):
        assert kelvin_to_mired(6500) == 154

    def test_mired_to_kelvin_clamps_low(self):
        """Very high mired (low kelvin) clamps to BLE_MIN_KELVIN."""
        from custom_components.hass_dyson.const import BLE_MIN_KELVIN

        result = mired_to_kelvin(1000)  # would be 1000 K → below min
        assert result == BLE_MIN_KELVIN

    def test_mired_to_kelvin_clamps_high(self):
        """Very low mired (high kelvin) clamps to BLE_MAX_KELVIN."""
        from custom_components.hass_dyson.const import BLE_MAX_KELVIN

        result = mired_to_kelvin(50)  # would be 20000 K → above max
        assert result == BLE_MAX_KELVIN

    def test_roundtrip_kelvin(self):
        """kelvin → mired → kelvin stays within 50 K of original."""
        for k in [2700, 3000, 4000, 5000, 6500]:
            assert abs(mired_to_kelvin(kelvin_to_mired(k)) - k) <= 50


# ── DysonBLEDevice ────────────────────────────────────────────────────────────


class TestDysonBLEDevice:
    """Tests for DysonBLEDevice methods (without real BLE hardware)."""

    SERIAL = "CD06-GB-HAA0001A"
    MAC = "AA:BB:CC:DD:EE:FF"
    LTK_HEX = "deadbeefdeadbeefdeadbeefdeadbeef"
    ACCOUNT_UUID = "12345678-1234-1234-1234-123456789abc"

    def _make_device(self, hass=None, *, daylight_capable=True):
        """Construct a DysonBLEDevice with a mock hass."""
        if hass is None:
            hass = MagicMock()
            hass.bus = MagicMock()
            hass.bus.async_fire = MagicMock()
            hass.loop = asyncio.new_event_loop()
        return DysonBLEDevice(
            hass=hass,
            serial_number=self.SERIAL,
            mac_address=self.MAC,
            ltk_hex=self.LTK_HEX,
            account_uuid=self.ACCOUNT_UUID,
            daylight_capable=daylight_capable,
        )

    def test_init_default_state(self):
        """Device initialises with disconnected state."""
        dev = self._make_device()
        assert dev.serial_number == self.SERIAL
        assert dev.mac_address == "AA:BB:CC:DD:EE:FF"
        assert dev.state.connected is False
        assert dev.is_connected is False

    def test_is_connected_false_when_no_client(self):
        """is_connected returns False when _client is None."""
        dev = self._make_device()
        assert dev.is_connected is False

    def test_is_connected_false_when_not_authenticated(self):
        """is_connected returns False even with a mock client if not authenticated."""
        dev = self._make_device()
        client = MagicMock()
        client.is_connected = True
        dev._client = client
        dev.state.authenticated = False
        assert dev.is_connected is False

    def test_is_connected_true_when_client_authenticated(self):
        """is_connected returns True when client connected and authenticated."""
        dev = self._make_device()
        client = MagicMock()
        client.is_connected = True
        dev._client = client
        dev.state.authenticated = True
        assert dev.is_connected is True

    def test_disconnect_invalidates_optimistic_daylight_state(self):
        """Reconnects do not retain a daylight state that cannot be read back."""
        dev = self._make_device()
        dev.state.connected = True
        dev.state.authenticated = True
        dev.state.daylight_mode = False
        dev._manual_mode_valid_until = 999.0

        dev._on_bleak_disconnect(None)

        assert dev.state.daylight_mode is None
        assert dev._manual_mode_valid_until == 0.0

    def test_fire_state_change_calls_bus(self):
        """_fire_state_change fires EVENT_BLE_STATE_CHANGE on the event bus."""
        hass = MagicMock()
        hass.bus = MagicMock()
        hass.bus.async_fire = MagicMock()
        dev = self._make_device(hass)
        dev._fire_state_change()
        hass.bus.async_fire.assert_called_once()
        call_args = hass.bus.async_fire.call_args
        assert call_args[0][0] == EVENT_BLE_STATE_CHANGE
        data = call_args[0][1]
        assert data["serial_number"] == self.SERIAL

    @pytest.mark.asyncio
    async def test_set_power_raises_when_not_connected(self):
        """set_power raises RuntimeError when device is not connected."""
        dev = self._make_device()
        with pytest.raises(RuntimeError):
            await dev.set_power(True)

    @pytest.mark.asyncio
    async def test_set_brightness_raises_when_not_connected(self):
        """set_brightness raises RuntimeError when device is not connected."""
        dev = self._make_device()
        with pytest.raises(RuntimeError):
            await dev.set_brightness(128)

    @pytest.mark.asyncio
    async def test_set_daylight_mode_raises_when_not_connected(self):
        """set_daylight_mode raises RuntimeError when disconnected."""
        dev = self._make_device()
        with pytest.raises(RuntimeError):
            await dev.set_daylight_mode(True)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("enabled", "payload_name"),
        [
            (True, "BLE_DAYLIGHT_MODE_ENABLE_PAYLOAD"),
            (False, "BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD"),
        ],
    )
    async def test_set_daylight_mode_uses_acknowledged_write(
        self, enabled, payload_name, monkeypatch
    ):
        """Daylight mode uses the write-attribute characteristic with a response."""
        from custom_components.hass_dyson import const

        dev = self._make_device()
        client = MagicMock(is_connected=True)
        client.write_gatt_char = AsyncMock()
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True
        sleep = AsyncMock()
        monkeypatch.setattr(asyncio, "sleep", sleep)

        await dev.set_daylight_mode(enabled)

        client.write_gatt_char.assert_awaited_once_with(
            const.BLE_WRITE_ATTR_CHAR_UUID,
            getattr(const, payload_name),
            response=True,
        )
        assert dev.state.daylight_mode is enabled
        if enabled:
            sleep.assert_not_awaited()
        else:
            sleep.assert_awaited_once_with(0.2)

    @pytest.mark.asyncio
    async def test_set_color_temp_kelvin_raises_when_not_connected(self):
        """set_color_temp_kelvin raises RuntimeError when device is not connected."""
        dev = self._make_device()
        with pytest.raises(RuntimeError):
            await dev.set_color_temp_kelvin(4000)

    @pytest.mark.asyncio
    async def test_set_power_writes_gatt_char(self):
        """set_power writes the correct byte to BLE_POWER_UUID."""
        from custom_components.hass_dyson.const import BLE_POWER_UUID

        dev = self._make_device()
        client = MagicMock()
        client.is_connected = True
        client.write_gatt_char = AsyncMock()
        client.read_gatt_char = AsyncMock(return_value=bytearray([0x01]))
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True

        await dev.set_power(True)
        client.write_gatt_char.assert_any_call(BLE_POWER_UUID, b"\x01", response=False)

    @pytest.mark.asyncio
    async def test_set_power_off_writes_zero(self):
        """set_power(False) writes 0x00 to BLE_POWER_UUID."""
        from custom_components.hass_dyson.const import BLE_POWER_UUID

        dev = self._make_device()
        client = MagicMock()
        client.is_connected = True
        client.write_gatt_char = AsyncMock()
        client.read_gatt_char = AsyncMock(return_value=bytearray([0x00]))
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True

        await dev.set_power(False)
        client.write_gatt_char.assert_any_call(BLE_POWER_UUID, b"\x00", response=False)

    @pytest.mark.asyncio
    async def test_set_brightness_writes_lumens_uint16(self, monkeypatch):
        """Brightness enters manual mode, settles, then writes acknowledged lumens."""
        from unittest.mock import call

        from custom_components.hass_dyson.ble_device import ha_to_raw_brightness_lumens
        from custom_components.hass_dyson.const import (
            BLE_BRIGHTNESS_LUMENS_UUID,
            BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
            BLE_WRITE_ATTR_CHAR_UUID,
        )

        sleep = AsyncMock()
        monkeypatch.setattr(asyncio, "sleep", sleep)

        dev = self._make_device()
        client = MagicMock()
        client.is_connected = True
        client.write_gatt_char = AsyncMock()
        # Simulate lamp echoing back the written lumens value as 2-byte LE
        expected_lumens = ha_to_raw_brightness_lumens(191)
        client.read_gatt_char = AsyncMock(
            return_value=bytearray(expected_lumens.to_bytes(2, byteorder="little"))
        )
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True

        await dev.set_brightness(191)
        assert client.write_gatt_char.call_args_list == [
            call(
                BLE_WRITE_ATTR_CHAR_UUID,
                BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
                response=True,
            ),
            call(
                BLE_BRIGHTNESS_LUMENS_UUID,
                expected_lumens.to_bytes(2, byteorder="little"),
                response=True,
            ),
        ]
        sleep.assert_any_await(0.2)
        assert dev.state.daylight_mode is False

    @pytest.mark.asyncio
    async def test_manual_mode_skips_daylight_write_during_same_session(self):
        """Consecutive slider events avoid another mode write and delay."""
        from custom_components.hass_dyson.const import BLE_BRIGHTNESS_LUMENS_UUID

        dev = self._make_device()
        client = MagicMock(is_connected=True)
        client.write_gatt_char = AsyncMock()
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True
        dev.state.daylight_mode = False
        dev._manual_mode_valid_until = asyncio.get_running_loop().time() + 1

        await dev.set_brightness(128)

        client.write_gatt_char.assert_awaited_once()
        assert client.write_gatt_char.await_args.args[0] == BLE_BRIGHTNESS_LUMENS_UUID

    @pytest.mark.asyncio
    async def test_manual_mode_reasserts_after_session(self, monkeypatch):
        """A later interaction reasserts manual mode despite optimistic state."""
        from unittest.mock import call

        from custom_components.hass_dyson.const import (
            BLE_BRIGHTNESS_LUMENS_UUID,
            BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
            BLE_WRITE_ATTR_CHAR_UUID,
        )

        dev = self._make_device()
        client = MagicMock(is_connected=True)
        client.write_gatt_char = AsyncMock()
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True
        dev.state.daylight_mode = False
        dev._manual_mode_valid_until = 0.0
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())

        await dev.set_brightness(128)

        assert client.write_gatt_char.call_args_list[0] == call(
            BLE_WRITE_ATTR_CHAR_UUID,
            BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
            response=True,
        )
        assert client.write_gatt_char.call_args_list[1].args[0] == (
            BLE_BRIGHTNESS_LUMENS_UUID
        )

    @pytest.mark.asyncio
    async def test_non_daylight_brightness_uses_11000_percentage(self):
        """Explicitly non-daylight devices retain the original 11000 protocol."""
        from custom_components.hass_dyson.ble_device import ha_to_raw_brightness
        from custom_components.hass_dyson.const import BLE_BRIGHTNESS_UUID

        dev = self._make_device(daylight_capable=False)
        client = MagicMock(is_connected=True)
        client.write_gatt_char = AsyncMock()
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True

        await dev.set_brightness(191)

        expected_percent = ha_to_raw_brightness(191)
        client.write_gatt_char.assert_awaited_once_with(
            BLE_BRIGHTNESS_UUID,
            bytes([expected_percent]),
            response=False,
        )
        assert dev.state.brightness_raw == expected_percent

    def test_non_daylight_brightness_notification_uses_percentage(self):
        """11000 notifications decode their one-byte percentage payload."""
        dev = self._make_device(daylight_capable=False)

        dev._on_brightness_notification(None, bytearray([50]))

        assert dev.state.brightness_raw == 50
        assert dev.state.brightness == 128

    @pytest.mark.asyncio
    async def test_set_color_temp_kelvin_clamps_and_writes(self, monkeypatch):
        """Color temperature enters manual mode before its acknowledged write."""
        from unittest.mock import call

        from custom_components.hass_dyson.const import (
            BLE_COLOR_TEMP_UUID,
            BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
            BLE_WRITE_ATTR_CHAR_UUID,
        )

        sleep = AsyncMock()
        monkeypatch.setattr(asyncio, "sleep", sleep)

        dev = self._make_device()
        client = MagicMock()
        client.is_connected = True
        client.write_gatt_char = AsyncMock()
        client.read_gatt_char = AsyncMock(
            return_value=bytearray(b"\xa0\x0f")
        )  # 4000 K LE
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True

        await dev.set_color_temp_kelvin(4000)
        assert client.write_gatt_char.call_args_list == [
            call(
                BLE_WRITE_ATTR_CHAR_UUID,
                BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
                response=True,
            ),
            call(
                BLE_COLOR_TEMP_UUID,
                (4000).to_bytes(2, byteorder="little"),
                response=True,
            ),
        ]
        sleep.assert_any_await(0.2)

    def _client_advertising(self, properties, *, read_value=b"\xa0\x0f"):
        """Mock BleakClient whose characteristics advertise "properties"."""
        client = MagicMock()
        client.is_connected = True
        client.write_gatt_char = AsyncMock()
        client.read_gatt_char = AsyncMock(return_value=bytearray(read_value))
        client.services.get_characteristic = MagicMock(
            return_value=MagicMock(properties=list(properties))
        )
        return client

    @pytest.mark.parametrize(
        ("properties", "expected_response"),
        [
            (["read", "write", "write-without-response"], True),
            (["read", "write-without-response"], False),
        ],
    )
    @pytest.mark.asyncio
    async def test_light_writes_follow_advertised_properties(
        self, properties, expected_response, monkeypatch
    ):
        """The write flag comes from the GATT properties, not from the model family.

        A Solarcycle Morph (E5R) advertises "write-without-response" on 11009/11001
        and answers a Write Request with ATT 0x03 Write Not Permitted, so brightness
        and colour temperature silently did nothing when the flag was hardcoded.
        """
        from unittest.mock import call

        from custom_components.hass_dyson.const import (
            BLE_BRIGHTNESS_LUMENS_UUID,
            BLE_COLOR_TEMP_UUID,
            BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
            BLE_WRITE_ATTR_CHAR_UUID,
        )

        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        dev = self._make_device()
        dev._client = self._client_advertising(properties)
        dev.state.authenticated = True
        dev.state.connected = True

        await dev.set_brightness(191)
        await dev.set_color_temp_kelvin(4000)

        writes = dev._client.write_gatt_char.call_args_list
        assert (
            call(
                BLE_WRITE_ATTR_CHAR_UUID,
                BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
                response=expected_response,
            )
            in writes
        )
        for char_uuid in (BLE_BRIGHTNESS_LUMENS_UUID, BLE_COLOR_TEMP_UUID):
            assert any(
                entry.args[0] == char_uuid
                and entry.kwargs == {"response": expected_response}
                for entry in writes
            ), (
                f"{char_uuid} was not written with response={expected_response}: {writes}"
            )

    @pytest.mark.asyncio
    async def test_write_flag_falls_back_to_the_model_when_properties_are_unreadable(
        self, monkeypatch
    ):
        """Without a readable service cache, the previous per-model behaviour stands."""
        from unittest.mock import ANY

        from custom_components.hass_dyson.const import (
            BLE_BRIGHTNESS_LUMENS_UUID,
            BLE_BRIGHTNESS_UUID,
        )

        monkeypatch.setattr(asyncio, "sleep", AsyncMock())

        for daylight_capable, expected_uuid, expected_response in (
            (True, BLE_BRIGHTNESS_LUMENS_UUID, True),
            (False, BLE_BRIGHTNESS_UUID, False),
        ):
            dev = self._make_device(daylight_capable=daylight_capable)
            client = MagicMock()
            client.is_connected = True
            client.write_gatt_char = AsyncMock()
            client.read_gatt_char = AsyncMock(return_value=bytearray(b"\xa0\x0f"))
            client.services.get_characteristic = MagicMock(
                side_effect=KeyError("no cache")
            )
            dev._client = client
            dev.state.authenticated = True
            dev.state.connected = True

            await dev.set_brightness(191)

            client.write_gatt_char.assert_any_call(
                expected_uuid, ANY, response=expected_response
            )

    @pytest.mark.asyncio
    async def test_set_color_temp_kelvin_clamps_below_min(self, monkeypatch):
        """Values below 2700 K are clamped to 2700 K."""
        from custom_components.hass_dyson.const import (
            BLE_COLOR_TEMP_UUID,
            BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
            BLE_MIN_KELVIN,
            BLE_WRITE_ATTR_CHAR_UUID,
        )

        dev = self._make_device()
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        client = MagicMock()
        client.is_connected = True
        client.write_gatt_char = AsyncMock()
        client.read_gatt_char = AsyncMock(return_value=bytearray(b"\x8c\x0a"))
        dev._client = client
        dev.state.authenticated = True
        dev.state.connected = True

        await dev.set_color_temp_kelvin(1000)
        # Daylight mode disable first
        client.write_gatt_char.assert_any_call(
            BLE_WRITE_ATTR_CHAR_UUID,
            BLE_DAYLIGHT_MODE_DISABLE_PAYLOAD,
            response=True,
        )
        # Then clamped colour-temp write
        client.write_gatt_char.assert_any_call(
            BLE_COLOR_TEMP_UUID,
            BLE_MIN_KELVIN.to_bytes(2, byteorder="little"),
            response=True,
        )

    @pytest.mark.parametrize(
        "raw",
        [
            b"",
            b"\x00",
            b"\x01",
            bytes(8),
            bytes.fromhex("0000100000000000"),
            bytes.fromhex("2000100000000000"),
        ],
    )
    def test_undecoded_notification_does_not_report_motion(self, raw):
        """Status bytes do not establish either motion or absence of motion."""
        hass = MagicMock()
        hass.bus.async_fire = MagicMock()
        dev = self._make_device(hass)
        assert dev.state.motion_detected is None
        dev._on_motion_notification(None, bytearray(raw))
        assert dev.state.motion_detected is None
        assert dev.state.char_11008_hex == raw.hex()
        assert dev.state.last_motion_at == 0.0
        event, payload = hass.bus.async_fire.call_args.args
        assert event == EVENT_BLE_STATE_CHANGE
        assert payload["motion_detected"] is None
        assert payload["char_11008_hex"] == raw.hex()

    def test_unknown_notification_clears_a_stale_motion_state(self):
        """An old cached guess must not survive the corrected decoder."""
        dev = self._make_device()
        dev.state.motion_detected = True
        dev._on_motion_notification(None, bytearray.fromhex("0000100000000000"))
        assert dev.state.motion_detected is None

    def test_device_info_structure(self):
        """device_info dict has required HA device registry keys."""
        dev = self._make_device()
        info = dev.device_info
        assert "identifiers" in info
        assert "name" in info
        assert "manufacturer" in info
        assert info["manufacturer"] == "Dyson"


class TestGetBleakClientRediscovery:
    """Tests for the serial-name rediscovery fallback in _get_bleak_client()."""

    SERIAL = "CD06-GB-HAA0001A"
    MAC = "AA:BB:CC:DD:EE:FF"
    NEW_MAC = "11:22:33:44:55:66"

    def _make_device(self, on_mac_resolved=None):
        hass = MagicMock()
        hass.bus = MagicMock()
        hass.bus.async_fire = MagicMock()
        hass.loop = asyncio.new_event_loop()
        return DysonBLEDevice(
            hass=hass,
            serial_number=self.SERIAL,
            mac_address=self.MAC,
            ltk_hex="deadbeefdeadbeefdeadbeefdeadbeef",
            account_uuid="12345678-1234-1234-1234-123456789abc",
            on_mac_resolved=on_mac_resolved,
        )

    async def test_rediscovers_by_serial_name_and_updates_mac(self):
        """When the stored MAC isn't seen, a matching advertised name is adopted."""
        on_mac_resolved = MagicMock()
        device = self._make_device(on_mac_resolved=on_mac_resolved)

        rediscovered = MagicMock()
        rediscovered.name = self.SERIAL
        rediscovered.address = self.NEW_MAC
        rediscovered.device = MagicMock()

        bt = MagicMock()
        bt.async_last_service_info = MagicMock(return_value=None)
        bt.async_discovered_service_info = MagicMock(return_value=[rediscovered])

        import sys

        with pytest.MonkeyPatch().context() as mp:
            mp.setitem(sys.modules, "homeassistant.components.bluetooth", bt)
            mp.setitem(
                sys.modules,
                "bleak_retry_connector",
                MagicMock(establish_connection=AsyncMock(return_value=MagicMock())),
            )
            client = await device._get_bleak_client()

        assert client is not None
        assert device.mac_address == self.NEW_MAC
        on_mac_resolved.assert_called_once_with(self.NEW_MAC)

    async def test_no_matching_name_falls_back_to_raw_mac(self):
        """No advertisement matches the serial name — falls back to the raw MAC."""
        on_mac_resolved = MagicMock()
        device = self._make_device(on_mac_resolved=on_mac_resolved)

        unrelated = MagicMock()
        unrelated.name = "SOME-OTHER-DEVICE"

        bt = MagicMock()
        bt.async_last_service_info = MagicMock(return_value=None)
        bt.async_discovered_service_info = MagicMock(return_value=[unrelated])
        bt.async_scanner_count = MagicMock(return_value=1)

        import sys

        with pytest.MonkeyPatch().context() as mp:
            mp.setitem(sys.modules, "homeassistant.components.bluetooth", bt)
            client = await device._get_bleak_client()

        from bleak import BleakClient as _Real

        assert isinstance(client, _Real)
        assert device.mac_address == self.MAC
        on_mac_resolved.assert_not_called()


class TestDysonBLEDeviceReauth:
    """Tests for the LTK re-auth flow (mocked GATT)."""

    SERIAL = "CD06-GB-HAA0001A"

    @pytest.mark.asyncio
    async def test_parse_product_info_short_payload_is_safe(self):
        """Too-short product info payload does not crash."""
        hass = MagicMock()
        hass.bus.async_fire = MagicMock()
        dev = DysonBLEDevice(
            hass=hass,
            serial_number=self.SERIAL,
            mac_address="AA:BB:CC:DD:EE:FF",
            ltk_hex="deadbeefdeadbeefdeadbeefdeadbeef",
            account_uuid="12345678-1234-1234-1234-123456789abc",
        )
        dev._parse_product_info(b"\x01\x02")  # Short — should not raise
        assert dev.state.firmware_major is None

    @pytest.mark.asyncio
    async def test_parse_product_info_valid_payload(self):
        """Valid product info payload populates firmware fields."""
        hass = MagicMock()
        hass.bus.async_fire = MagicMock()
        dev = DysonBLEDevice(
            hass=hass,
            serial_number=self.SERIAL,
            mac_address="AA:BB:CC:DD:EE:FF",
            ltk_hex="deadbeefdeadbeefdeadbeefdeadbeef",
            account_uuid="12345678-1234-1234-1234-123456789abc",
        )
        payload = bytes([3, 2, 0x00, 0xFF, 0x01, 0x02, 0x03, 0x04])
        dev._parse_product_info(payload)
        assert dev.state.firmware_major == 3
        assert dev.state.firmware_minor == 2
