# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Post-install check, run by scripts/install_service.ps1 with the service's own Python.

It answers three questions, in order: does the service answer, can it read the firmware,
and can only administrators change the code and Python it runs?

Exit codes: 0 all good, 1 no answer, 2 firmware read failed, 3 running but not protected.
"""

NO_ANSWER, FIRMWARE_FAILED, NOT_PROTECTED = 1, 2, 3


def run_check(client, out=print) -> int:
    try:
        info = client.call("ping")
    except Exception as e:  # noqa: BLE001 - report any failure as "no answer"
        out(f"The service did not answer: {e}")
        return NO_ANSWER
    rt = info.get("runtime") or {}
    out(f"LOQsmith service {info.get('version')}, Python {rt.get('python', '?')} "
        f"at {rt.get('path', '?')}")
    try:
        st = client.call("state")
    except Exception as e:  # noqa: BLE001
        out(f"Firmware read FAILED: {e}")
        return FIRMWARE_FAILED
    sensors = st.get("sensors") or {}
    out(f"Firmware OK: mode {st.get('mode_name')}, CPU {sensors.get('cpu_temp_c')} C")
    if rt.get("protected") is True:
        out("Protected: only administrators can change the service's code or its Python")
        return 0
    if rt.get("protected") is False:
        out("WARNING: these can be changed by normal users, who could then run code as SYSTEM:")
        for path, who in (rt.get("weak") or {}).items():
            out(f"  {path}  ({', '.join(who)})")
    else:
        out(f"WARNING: could not check who can change the service's files: "
            f"{rt.get('error') or 'this service version does not report it'}")
    return NOT_PROTECTED


def main() -> int:  # pragma: no cover - needs the real pipe
    from .pipe import PipeClient
    return run_check(PipeClient())
