# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""backlight_test.py - find out why Fn+Space misbehaves after LOQsmith sets the keyboard light.

LOQsmith sets the light through Lenovo's Energy Management driver. This laptop also
reports the light through Lenovo's lighting interface (WMI LENOVO_LIGHTING_METHOD,
lighting ID 0, levels 1-3). If Fn+Space keeps its own idea of the current level and
only one of these updates it, a change made through the other one makes Fn+Space
count from the old level, so it seems to skip or jump.

The test:
  1. watches two normal Fn+Space presses, to learn the order it cycles through;
  2. changes the light through the driver, then watches one Fn+Space press;
  3. changes it through the lighting interface, then watches one Fn+Space press;
  4. puts your original level back, even if something fails or you press Ctrl+C.

Only the keyboard light is changed. Run from an ADMIN PowerShell in the LOQsmith folder,
with Lenovo Vantage paused in LOQsmith (yellow warning > Pause Vantage):

    python scripts\\backlight_test.py

Everything is written to logs\\backlight_test_log.txt.
"""
import ctypes
import datetime
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
LOG = ROOT / "logs" / "backlight_test_log.txt"
NAMES = {0: "off", 1: "low", 2: "high"}
LIGHT = {"o": "off", "l": "low", "h": "high"}


def log(row: dict) -> None:
    LOG.parent.mkdir(exist_ok=True)
    row = {"time": datetime.datetime.now().isoformat(timespec="seconds"), **row}
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def ask_light(question: str) -> str:
    while True:
        answer = input(f"  {question} [o = off / l = low / h = high] ").strip().lower()[:1]
        if answer in LIGHT:
            log({"question": question, "answer": LIGHT[answer]})
            return LIGHT[answer]
        print("  Please type o, l or h.")


def press_fn_space(what: str) -> None:
    input(f"  Press Fn+Space ONCE on the laptop keyboard{what}, then press Enter here. ")


def pick_target(current: int, nxt, levels: int) -> int:
    """The level that is neither the current one nor the one Fn+Space goes to next, so
    'continued from the new level', 'continued from the old level' and 'did nothing'
    all end on different levels."""
    others = [x for x in range(levels) if x not in (current, nxt(current))]
    return others[0] if others else (current + 1) % levels


def verdict(before: int, target: int, after: int | None, nxt) -> str:
    if after is None:
        return "unclear: the level could not be read after Fn+Space"
    if after == nxt(target):
        return "in step: Fn+Space continued from the new level"
    if after == nxt(before):
        return "OUT OF STEP: Fn+Space continued from the level before the change"
    if after == target:
        return "Fn+Space did not change the light"
    return f"unexpected: went to {NAMES.get(after, after)}"


def main() -> int:
    try:
        admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        admin = False
    if not admin:
        sys.exit("Run this from an admin PowerShell.")
    from loqsmith import energy, safety
    from loqsmith.wmi_client import WmiClient

    w, drv = WmiClient(), energy.EnergyDriver()
    top = drv.kb_max()
    if top is None:
        sys.exit("This laptop's keyboard light does not answer on the driver interface.")
    conflicts = safety.running_conflicts()
    if conflicts:
        print("Lenovo Vantage is running:\n  " + "\n  ".join(conflicts)
              + "\nFor a result that matches how LOQsmith is used, pause it in LOQsmith first.")
        if input("  Continue anyway? [y/n] ").strip().lower()[:1] != "y":
            return 1

    def lighting():
        out = w.call("LENOVO_LIGHTING_METHOD", "Get_Lighting_Current_Status", Lighting_ID=0)
        return out.get("Current_Brightness_Level"), out.get("Current_State_Type")

    def read(step: str) -> int | None:
        row = {"step": step}
        for key, fn in (("driver_level", drv.kb_level), ("lighting_level_and_type", lighting)):
            try:
                row[key] = fn()
            except Exception as e:  # noqa: BLE001
                row[key] = f"error: {e}"
        log(row)
        print(f"    driver says {row['driver_level']}, lighting interface says "
              f"{row['lighting_level_and_type']}")
        level = row["driver_level"]
        return level if isinstance(level, int) else None

    def read_after_write(step: str, target: int) -> int | None:
        for _ in range(10):                    # give the firmware a moment, as LOQsmith does
            if drv.kb_level() == target:
                break
            time.sleep(0.05)
        return read(step)

    def set_lighting(level: int) -> None:
        w.call("LENOVO_LIGHTING_METHOD", "Set_Lighting_Current_Status",
               Lighting_ID=0, Current_State_Type=0, Current_Brightness_Level=level + 1)

    original = drv.kb_level()
    log({"start": True, "original_driver_level": original, "levels": f"0-{top}",
         "vantage_running": conflicts})
    print(f"Your keyboard light is {NAMES.get(original, original)}; it is put back at the end.\n")
    levels = top + 1
    transitions = []                           # (level before, level after) per press
    lighting_ok = False
    results = {}
    try:
        print("1. Two normal Fn+Space presses, to learn the order")
        prev = read("start")
        for n in (1, 2):
            press_fn_space("")
            now = read(f"baseline press {n}")
            if prev is not None and now is not None:
                transitions.append((prev, now))
            prev = now
        # the second press is the one to trust: the first may still be paying for an
        # earlier change made outside Fn+Space
        step = 1
        if transitions:
            a, b = transitions[-1]
            if b == (a - 1) % levels and levels > 2:
                step = -1
            elif b == a:
                print("  Fn+Space did not change the level the driver reports.")

        def nxt(level: int) -> int:
            return (level + step) % levels

        log({"baseline_transitions": transitions, "cycle_direction": step})

        print("\n2. Change through the driver (how LOQsmith does it now)")
        before = prev if prev is not None else drv.kb_level()
        target = pick_target(before, nxt, levels)
        drv.set_kb_level(target)
        print(f"  Set to {NAMES[target]}.")
        read_after_write("driver set", target)
        press_fn_space(" now")
        after = read("driver round, after Fn+Space")
        seen_light = ask_light("What is the light now?")
        results["driver"] = verdict(before, target, after, nxt)
        log({"round": "driver", "before": before, "target": target, "after": after,
             "you_saw": seen_light, "expected_in_step": nxt(target), "verdict": results["driver"]})
        print(f"  -> {results['driver']}")

        print("\n3. Change through Lenovo's lighting interface")
        before = after if after is not None else drv.kb_level()
        target = pick_target(before, nxt, levels)
        set_lighting(target)
        print(f"  Asked for {NAMES[target]}.")
        lighting_ok = read_after_write("lighting set", target) == target
        ask_light("What is the light now, before pressing anything?")
        press_fn_space(" now")
        after = read("lighting round, after Fn+Space")
        seen_light = ask_light("And now?")
        results["lighting"] = verdict(before, target, after, nxt)
        log({"round": "lighting", "before": before, "target": target, "after": after,
             "you_saw": seen_light, "lighting_write_took": lighting_ok,
             "expected_in_step": nxt(target), "verdict": results["lighting"]})
        print(f"  -> {results['lighting']}")
    finally:
        try:
            if original is not None:
                if lighting_ok:
                    set_lighting(original)
                if drv.kb_level() != original:
                    drv.set_kb_level(original)
            read("restored")
        except Exception as e:  # noqa: BLE001
            log({"restore_error": str(e)})
            print(f"Could not put the light back ({e}); use Fn+Space to set it yourself.")
    print("\nResult")
    for name, text in results.items():
        print(f"  {name:9} {text}")
    print(f"Saved: {LOG}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
