# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Post-install check, run by both installers (scripts/install_service.ps1 and the setup
program's installer.py) with the service's own Python.

It answers three questions, in order: does the service answer, can it read the firmware,
and can only administrators change the code and Python it runs? It also says whether the
FPS counter is ready.

Exit codes: 0 all good, 1 no answer, 2 firmware read failed, 3 running, with a warning (not
protected, or no FPS counter).
"""
import os

NO_ANSWER, FIRMWARE_FAILED, NOT_PROTECTED = 1, 2, 3
WARNING = NOT_PROTECTED


def run_check(client, out=print, runtime=None) -> int:
    """`runtime`: only accept the service that runs with the Python in this folder. During an
    update, another version could still be the one that answers."""
    try:
        info = client.call("ping")
    except Exception as e:  # noqa: BLE001 - report any failure as "no answer"
        out(f"The service did not answer: {e}")
        return NO_ANSWER
    rt = info.get("runtime") or {}
    out(f"LOQsmith service {info.get('version')}, Python {rt.get('python', '?')} "
        f"at {rt.get('path', '?')}")
    if runtime is not None and (os.path.normcase(str(rt.get("path")))
                                != os.path.normcase(str(runtime))):
        out(f"That is another version, not the one in {runtime}")
        return NO_ANSWER
    try:
        st = client.call("state")
    except Exception as e:  # noqa: BLE001
        out(f"Firmware read FAILED: {e}")
        return FIRMWARE_FAILED
    sensors = st.get("sensors") or {}
    out(f"Firmware OK: mode {st.get('mode_name')}, CPU {sensors.get('cpu_temp_c')} C")
    fps = info.get("fps") or {}
    if fps.get("ready") is False:
        out(f"WARNING: no FPS counter. {fps.get('detail')} Everything else works.")
    elif fps:
        out(f"FPS counter: {fps.get('detail')}")
    if rt.get("protected") is True:
        out("Protected: only administrators can change the service's code or its Python")
        return WARNING if fps.get("ready") is False else 0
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
