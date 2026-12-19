# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Fan tables via LENOVO_FAN_METHOD (read, and a verified no-change write).

Read:  Fan_Get_Table(FanID, SensorID) -> FanTable[] + SensorTable[] (uint32)
Write: Fan_Set_Table(FanTable: uint8[64]) - a packed frame, layout as used by
       Lenovo Legion Toolkit (GPL-3.0):
         [0]     FSTM = 1
         [1]     FSID = 0
         [2..5]  FSTL = 10 (uint32 little-endian, number of points)
         [6..25] ten uint16 little-endian fan values
         rest    zero
The ten fan values are LEVELS (1..10) that index Lenovo's Custom-mode RPM list in
LENOVO_FAN_TABLE_DATA (confirmed on LOQ 15ARP9: default table 1,2,...,8,8,8 maps to
1400...4800 RPM). `verify` writes back exactly the values it just read and checks every
fan/sensor table is unchanged; changing curves is locked until it has passed on this BIOS.

Safety rule for custom curves: every point must be at or above Lenovo's own Custom
curve (never slower fans), levels never decrease with temperature, and stay within
the firmware's level count. Quieter cooling is what Quiet mode is for.
"""
import datetime
import json
import struct

from . import journal, power, safety
from .wmi_client import WmiClient, WmiError

FAN_METHOD = "LENOVO_FAN_METHOD"
FAN_DATA = "LENOVO_FAN_TABLE_DATA"
POINTS = 10
FRAME_SIZE = 64
# Fan/sensor pairs seen in LENOVO_FAN_TABLE_DATA on LOQ 15ARP9.
DEFAULT_FANS = (1, 2)
DEFAULT_SENSORS = (1, 4, 5)
VERIFIED = journal.STATE_DIR / "fan_format.json"


def encode(values: list[int]) -> list[int]:
    if len(values) != POINTS:
        raise ValueError(f"a fan table needs exactly {POINTS} values, got {len(values)}")
    for v in values:
        if not 0 <= int(v) <= 0xFFFF:
            raise ValueError(f"fan value {v} does not fit in 16 bits")
    frame = struct.pack("<BBI", 1, 0, POINTS) + struct.pack(f"<{POINTS}H", *map(int, values))
    return list(frame.ljust(FRAME_SIZE, b"\0"))


def decode(frame) -> list[int]:
    raw = bytes(frame)
    if len(raw) < 26 or raw[0] != 1:
        raise ValueError("not a fan table frame")
    return list(struct.unpack_from(f"<{POINTS}H", raw, 6))


def firmware_tables(wmi: WmiClient) -> list[dict]:
    """Lenovo's stored per-mode curves (read-only data block)."""
    rows = []
    for r in wmi.instances(FAN_DATA):
        rows.append({
            "mode": power.name_of(r.get("Mode")), "fan": r.get("Fan_Id"),
            "sensor": r.get("Sensor_ID"),
            "rpm": list(r.get("FanTable_Data") or []),
            "temps": list(r.get("SensorTable_Data") or []),
            "max_rpm": r.get("CurrentFanMaxSpeed"),
        })
    return rows


def get_table(wmi: WmiClient, fan: int, sensor: int) -> dict:
    out = wmi.call(FAN_METHOD, "Fan_Get_Table", FanID=fan, SensorID=sensor)
    return {"fan": list(out.get("FanTable") or []), "sensor": list(out.get("SensorTable") or [])}


def snapshot_all(wmi: WmiClient, fans=DEFAULT_FANS, sensors=DEFAULT_SENSORS) -> dict:
    tables = {}
    for f in fans:
        for s in sensors:
            try:
                tables[f"{f}/{s}"] = get_table(wmi, f, s)
            except WmiError as e:
                tables[f"{f}/{s}"] = {"error": str(e)}
    return tables


def _set_table(wmi: WmiClient, values: list[int]) -> None:
    frame = encode(values)
    try:
        wmi.call(FAN_METHOD, "Fan_Set_Table", FanTable=frame)
    except WmiError as e:
        if "type" not in str(e).lower() and "mismatch" not in str(e).lower():
            raise
        # Some COM stacks want a byte buffer instead of a list of ints.
        wmi.call(FAN_METHOD, "Fan_Set_Table", FanTable=bytes(frame))


def is_verified(bios: str) -> bool:
    try:
        return json.loads(VERIFIED.read_text(encoding="utf-8")).get("bios") == bios
    except (OSError, ValueError):
        return False


def verify(wmi: WmiClient, bios: str, force: bool = False) -> dict:
    """Write back the current table unchanged and confirm nothing changed."""
    if power.get_mode(wmi) != power.CUSTOM:
        power.set_mode_value(wmi, power.CUSTOM, force, action="enter_custom")
    before = snapshot_all(wmi)
    base = before.get("1/1", {})
    values = base.get("fan")
    target = "fan table (verify, fan 1 / sensor 1)"
    if not values or len(values) != POINTS:
        journal.record("fan_verify", target, None, None, None, status="blocked",
                       error=f"Fan_Get_Table(1,1) returned {base}")
        raise WmiError(f"unexpected Fan_Get_Table(1,1) result: {base}")
    conflicts = safety.gate("fan_verify", target, values, values, force)
    safety.remember_original("fan_table:1/1", values)
    try:
        _set_table(wmi, values)
        after = snapshot_all(wmi)
    except (WmiError, ValueError) as e:
        journal.record("fan_verify", target, values, values, None, status="failed",
                       conflicts=conflicts, error=str(e))
        raise
    changed = [k for k in before if before[k] != after.get(k)]
    status = "noop" if not changed else "mismatch"
    entry = journal.record("fan_verify", target, values, values, after.get("1/1", {}).get("fan"),
                           status=status, conflicts=conflicts,
                           error=f"tables changed: {changed}" if changed else None)
    if not changed:
        VERIFIED.parent.mkdir(parents=True, exist_ok=True)
        VERIFIED.write_text(json.dumps({
            "bios": bios,
            "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "values_unit_sample": values,
        }, indent=2), encoding="utf-8")
    else:
        # The format is not what we think: leave Custom mode so the firmware's own
        # mode curve takes over, instead of running on a table we cannot trust.
        power.set_mode_value(wmi, power.MODES["balanced"], force=True,
                             action="fan_verify_revert")
    entry["changed"] = changed
    entry["before"], entry["after"] = before, after
    return entry


def restore_table(wmi: WmiClient, values: list[int], force: bool = False) -> dict:
    target = "fan table (fan 1 / sensor 1)"
    values = list(values or [])
    if len(values) != POINTS or not all(isinstance(v, int) and 1 <= v <= 16 for v in values):
        journal.record("restore", target, None, values, None, status="blocked",
                       error="saved fan table is malformed; not written")
        raise ValueError(f"refusing to restore a malformed fan table: {values}")
    current = get_table(wmi, 1, 1).get("fan")
    conflicts = safety.gate("restore", target, current, values, force)
    if current == list(values):
        return journal.record("restore", target, current, values, current, status="noop",
                              conflicts=conflicts)
    _set_table(wmi, values)
    rb = get_table(wmi, 1, 1).get("fan")
    return journal.record("restore", target, current, values, rb,
                          status="applied" if rb == list(values) else "mismatch",
                          conflicts=conflicts)


# ---- curve editing -------------------------------------------------------------

PRESETS = {
    # one or two levels above Lenovo's default at every point
    "cool": [3, 4, 5, 6, 7, 8, 8, 8, 8, 8],
    # full speed at every temperature
    "max": [8] * POINTS,
}


def custom_rpm(wmi: WmiClient) -> list[int]:
    """Lenovo's Custom-mode RPM list (level n -> rpm[n-1])."""
    for r in firmware_tables(wmi):
        if r["mode"] == "custom" and r["rpm"]:
            return r["rpm"]
    return []


def baseline(wmi: WmiClient) -> list[int]:
    """Lenovo's own Custom curve: the table seen before LOQsmith first changed it."""
    snap = (safety.load_snapshot() or {}).get("values", {})
    return list(snap.get("fan_table:1/1") or get_table(wmi, 1, 1)["fan"])


def check_curve(levels: list[int], floor: list[int], max_level: int) -> None:
    if len(levels) != POINTS:
        raise ValueError(f"a curve needs exactly {POINTS} levels, got {len(levels)}")
    for i, (v, f) in enumerate(zip(levels, floor), start=1):
        if not isinstance(v, int) or not 1 <= v <= max_level:
            raise ValueError(f"point {i}: level {v} is outside 1-{max_level}")
        if v < f:
            raise ValueError(f"point {i}: level {v} is below Lenovo's Custom curve ({f}); "
                             "LOQsmith never runs the fans slower than Lenovo's own curve")
    if any(b < a for a, b in zip(levels, levels[1:])):
        raise ValueError("levels must not decrease as temperature rises")


def set_curve(wmi: WmiClient, levels: list[int], bios: str, force: bool = False,
              action: str = "fan_set") -> dict:
    target = "fan curve (fan 1 / sensor 1)"
    if not is_verified(bios):
        journal.record(action, target, None, levels, None, status="blocked",
                       error="fan frame format not verified on this BIOS")
        raise RuntimeError("Run  loqsmith fan verify  first; curve changes are locked "
                           "until the frame format is confirmed on this BIOS.")
    rpm = custom_rpm(wmi)
    max_level = len(rpm) or POINTS
    floor = baseline(wmi)
    try:
        check_curve(levels, floor, max_level)
    except ValueError as e:
        journal.record(action, target, None, levels, None, status="blocked", error=str(e))
        raise
    if power.get_mode(wmi) != power.CUSTOM:
        power.set_mode_value(wmi, power.CUSTOM, force, action="enter_custom")
    old = get_table(wmi, 1, 1)["fan"]
    conflicts = safety.gate(action, target, old, levels, force)
    safety.remember_original("fan_table:1/1", old)
    if old == levels:
        return journal.record(action, target, old, levels, old, status="noop",
                              conflicts=conflicts)
    try:
        _set_table(wmi, levels)
        after = snapshot_all(wmi)
    except (WmiError, ValueError) as e:
        journal.record(action, target, old, levels, None, status="failed",
                       conflicts=conflicts, error=str(e))
        raise
    others = [k for k, t in after.items() if t.get("fan") not in (levels, None)]
    rb = after.get("1/1", {}).get("fan")
    status = "applied" if rb == levels else "mismatch"
    return journal.record(action, target, old, levels, rb, status=status, conflicts=conflicts,
                          error=f"other fan/sensor tables differ: {others}" if others else None)


def describe(levels: list[int], rpm: list[int]) -> str:
    return " ".join(f"{rpm[v - 1] if 0 < v <= len(rpm) else '?'}" for v in levels)
