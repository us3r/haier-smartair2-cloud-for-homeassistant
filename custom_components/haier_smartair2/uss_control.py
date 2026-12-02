"""Encrypted SmartAir2 climate commands for the compact12 report family."""

from collections.abc import Mapping

from ._vendor.haismart_hrdp import async_send_op, build_epp_frame, reply_refused
from ._vendor.haismart_hrdp.wire_models import COMPACT12
from .uss_status import USSStatus, async_read_uss_answer, is_compact12_status

MODE_CODES = {"auto": 0, "cool": 1, "dry": 2, "heat": 4, "fan_only": 6}
FAN_CODES = {"high": 1, "medium": 2, "low": 3, "auto": 5}

# Name, public-state attribute, offset between its wire and public values.
_FIELDS = {
    "onOffStatus": ("power", 0),
    "targetTemperature": ("target_temp", 16),
    "operationMode": ("mode_code", 0),
    "windSpeed": ("fan_code", 0),
    "windDirectionVertical": ("swing_vertical", 0),
}


def build_compact12_command(report: bytes | None, changes: Mapping[str, int]) -> bytes:
    """Modify the requested fields of a current, validated compact12 report."""
    if report is None or not is_compact12_status(report):
        raise ValueError("No current compact12 status report")
    if not changes or changes.keys() - _FIELDS.keys():
        raise ValueError("Unsupported SmartAir2 setting")
    if any(type(value) is not int for value in changes.values()):
        raise ValueError("SmartAir2 settings must use integer wire values")
    for field in ("onOffStatus", "windDirectionVertical"):
        if field in changes and changes[field] not in (0, 1):
            raise ValueError("On/off settings must use 0 or 1")
    words = COMPACT12.encode_control(COMPACT12.baseline_words(report), changes)
    assert COMPACT12.group_cmd is not None
    return build_epp_frame(0x01, COMPACT12.group_cmd, words)


async def async_write_uss_status(
    host: str, device_id: str, key: str, version: int | None,
    changes: Mapping[str, int],
) -> tuple[USSStatus, bool]:
    """Send one command built from a fresh answer, then read the answer again to verify it.

    The group-set rewrites every settable field, so its baseline must be the appliance's current
    state. The module's own push at the start of the op session can be stale (it may replay a state
    from before a change made at the remote) or missing on some units, and building from it could
    switch the unit back on. So the baseline is the reply to a status query made just before the
    command, and the session push is ignored.
    """
    baseline = await async_read_uss_answer(host, device_id, key, version)
    if baseline.raw is None or not baseline.supports_control:
        raise ValueError("No current compact12 status report")
    frame = build_compact12_command(baseline.raw, changes)
    replies = await async_send_op(
        host, device_id, key, counter=1, timeout=5,
        epp_frame=frame,
        expect_localkey_version=version,
    )
    status = await async_read_uss_answer(host, device_id, key, version)
    confirmed = not reply_refused(replies) and all(
        getattr(status, _FIELDS[field][0]) == value + _FIELDS[field][1]
        for field, value in changes.items()
    )
    return status, confirmed
