"""Read-only status over the encrypted SmartAir2 LAN protocol."""

from dataclasses import dataclass, field

from homeassistant.core import HomeAssistant

from ._vendor.haismart_hrdp import (
    async_read_status,
    getallproperty_epp_frame,
    HelloResp,
    parse_full_status,
)
from ._vendor.haismart_hrdp import device_model, model_rules
from ._vendor.haismart_hrdp.uss import CAE_EXTRA_REQUEST_COUNTER, epp_command
from ._vendor.haismart_hrdp.wire_models import COMPACT12

# Inbound compact12 CAE reports echo the request counter here. An unsolicited
# report has counter zero and can arrive before or after a query response.
_CAE_REPORT_COUNTER = slice(72, 76)


def _preload_bundles() -> None:
    """Decompress the bundled model data once (blocking file I/O)."""
    device_model.preload()
    model_rules.preload()


async def async_preload(hass: HomeAssistant) -> None:
    """Warm the vendored data caches off the event loop before the first decode."""
    await hass.async_add_executor_job(_preload_bundles)


@dataclass(frozen=True)
class USSStatus:
    power: bool | None
    current_temp: float | None
    target_temp: float | None
    key_version: int | None
    supports_control: bool
    mode_code: int | None
    fan_code: int | None
    swing_vertical: bool | None
    # the full-status report this state was decoded from (baseline for a group-set command)
    raw: bytes | None = field(default=None, repr=False, compare=False)


def is_compact12_status(report: bytes) -> bool:
    # Identify a decoded compact12 full-status report before using its control block.
    return (
        len(report) in COMPACT12.report_lengths
        and epp_command(report) == b"\x6d\x01"
        and COMPACT12.decode(report) is not None
    )


def _code(value: object) -> int | None:
    return int(value) if isinstance(value, str) and value.isdecimal() else None


def status_from_report(report: bytes, key_version: int | None) -> USSStatus | None:
    """Decode one status report, or ``None`` if it carries none of the basic readings."""
    fields = parse_full_status(report)
    power = fields.get("power")
    current = fields.get("current_temperature")
    target = fields.get("target_temperature")
    swing = fields.get("swing_vertical")
    status = USSStatus(
        power if type(power) is bool else None,
        float(current) if type(current) in (int, float) else None,
        float(target) if type(target) in (int, float) else None,
        key_version,
        fields.get("layout") == COMPACT12.family and epp_command(report) == b"\x6d\x01",
        _code(fields.get("operation_mode")),
        _code(fields.get("wind_speed")),
        swing if type(swing) is bool else None,
        report,
    )
    if any(value is not None for value in (status.power, status.current_temp, status.target_temp)):
        return status
    return None


async def async_read_uss_answer(
    host: str, device_id: str, key: str, version: int | None,
) -> USSStatus:
    """Ask the appliance for its state (getAllProperty) and return its answer.

    Accept only a compact12 report that echoes this session's query counter.
    An unsolicited report can contain an older snapshot, regardless of arrival order.
    """
    reported_version = None

    def remember_version(hello: HelloResp) -> None:
        nonlocal reported_version
        reported_version = hello.localkey_version or None

    reports = await async_read_status(
        host, device_id, key, timeout=5, expect_localkey_version=version,
        extra_request=getallproperty_epp_frame(), on_hello=remember_version,
    )
    expected_counter = CAE_EXTRA_REQUEST_COUNTER.to_bytes(4, "big")
    for report in reports:
        if report[_CAE_REPORT_COUNTER] != expected_counter or not is_compact12_status(report):
            continue
        if status := status_from_report(report, reported_version or version):
            return status
    raise ValueError("The appliance did not answer the status query")


async def async_read_uss_status(
    host: str, device_id: str, key: str, version: int | None,
) -> USSStatus:
    """Read the status push, querying properties if the module does not push state."""
    reported_version = None

    def remember_version(hello: HelloResp) -> None:
        nonlocal reported_version
        reported_version = hello.localkey_version or None

    for request in (None, getallproperty_epp_frame()):
        reports = await async_read_status(
            host,
            device_id,
            key,
            timeout=5,
            expect_localkey_version=version,
            extra_request=request,
            on_hello=remember_version,
        )
        for report in reports:
            status = status_from_report(report, reported_version or version)
            if status is not None:
                return status
    raise ValueError("No readable USS status")
