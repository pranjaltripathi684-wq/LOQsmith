# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""LOQsmith CLI - hardware control for Lenovo LOQ laptops (prototype, Windows).

Run as `loqsmith <command>` (via loqsmith.cmd) or `python -m loqsmith <command>`.

Read-only:
  loqsmith status
  loqsmith features                  firmware tunables per mode
  loqsmith sensors --watch 1         live temps, clocks, GPU power
  loqsmith watch                     press Fn+Q, see each mode's number
  loqsmith tune list                 tunable settings, current values, allowed values
  loqsmith journal                   every write attempt so far
  loqsmith fan show                  stored and live fan curves

Changes hardware (admin terminal):
  loqsmith mode set performance
  loqsmith tune set gpu_tgp 60       switches to Custom mode first
  loqsmith tune preset cool
  loqsmith guard                     watchdog while you game in Custom mode
  loqsmith restore                   original values and mode
  loqsmith restore --factory         firmware defaults for Custom mode
  loqsmith vantage pause             stop Lenovo Vantage's background services (reversible)
  loqsmith vantage resume            put them back exactly as they were
  loqsmith vantage status
"""
import argparse
import platform
import sys
import time
from pathlib import Path

if platform.system() != "Windows":
    sys.exit("LOQsmith currently runs on Windows only.")

from loqsmith import actions, fans, features, journal, power, safety, sensors, tuning, watchdog  # noqa: E402
from loqsmith.wmi_client import WmiClient, WmiError  # noqa: E402


def show(entry: dict) -> str:
    st = journal.status_of(entry)
    s = f"[{st}] {entry['action']} {entry['target']}: {entry['old']} -> {entry['requested']}"
    if entry.get("readback") is not None:
        s += f" (read back {entry['readback']})"
    if entry.get("error"):
        s += f"  note: {entry['error']}"
    return s


# ---- read-only ---------------------------------------------------------------

def cmd_status(wmi, _args):
    cim = WmiClient("root\\cimv2")
    prod = cim.instances("Win32_ComputerSystemProduct")[0]
    bios = cim.instances("Win32_BIOS")[0]
    print(f"Model      : {prod.get('Version')} ({prod.get('Name')})")
    print(f"BIOS       : {bios.get('SMBIOSBIOSVersion')}")
    print(f"Admin      : {safety.is_admin()}")
    try:
        m = power.get_mode(wmi)
        print(f"Power mode : {power.name_of(m)} ({m})")
    except WmiError as e:
        print(f"Power mode : unavailable - {e}")
    conflicts = safety.running_conflicts()
    print(f"Conflicts  : {', '.join(conflicts) if conflicts else 'none'}")
    snap = safety.load_snapshot()
    print(f"Snapshot   : {snap['taken'] + ' ' + str(snap['values']) if snap else 'not taken yet'}")


def cmd_features(wmi, _args):
    groups = features.read_all(wmi)
    order = ["quiet", "balanced", "performance", "extreme", "custom"]
    print(f"{'ID':<8}{'Name (guessed)':<36}{'Range':<10}{'Now':>5}   "
          + "  ".join(f"{m[:4]:>4}" for m in order) + "   custom writable")
    for (dev, feat), g in sorted(groups.items()):
        defaults = "  ".join(f"{str(g['modes'].get(m, {}).get('default', '-')):>4}"
                             for m in order)
        w = g["modes"].get("custom", {}).get("writable")
        rng = f"{g['min']}-{g['max']}"
        print(f"{dev:02X}.{feat:02X}   {g['name'][:34]:<36}{rng:<10}"
              f"{str(g['current']):>5}   {defaults}   {'yes' if w else 'no'}")
    print("\nColumns quie..cust are firmware defaults per mode. Nothing was changed.")


def cmd_sensors(wmi, args):
    n = 0
    try:
        while True:
            n += 1
            s = sensors.read(wmi, include_nvidia=not args.no_gpu)
            nv = s.get("nvidia") or {}
            line = (f"{time.strftime('%H:%M:%S')}  CPU {s['cpu_temp_c']}C "
                    f"{s['cpu_freq_mhz']}MHz | GPU {s['gpu_temp_c']}C")
            if nv:
                line += (f" {nv.get('power.draw')}W/{nv.get('power.limit')}W "
                         f"{nv.get('clocks.gr')}MHz load {nv.get('utilization.gpu')}%")
            print(line, flush=True)
            if not args.watch or (args.count and n >= args.count):
                break
            time.sleep(args.watch)
    except KeyboardInterrupt:
        pass


def cmd_watch(wmi, args):
    print("Listening for power-mode changes. Press Fn+Q; Ctrl+C to stop.", flush=True)
    end = time.time() + args.seconds
    last = power.get_mode(wmi)
    try:
        while time.time() < end:
            ev = wmi.next_event(power.EVENT, 1000)
            if ev is None:
                continue
            now = power.get_mode(wmi)
            journal.record("external_mode_change", "power_mode", last, None, now,
                           status="observed", source="watch")
            print(f"{time.strftime('%H:%M:%S')}  event mode={ev.get('mode')}  "
                  f"GetSmartFanMode={now} ({power.name_of(now)})", flush=True)
            last = now
    except KeyboardInterrupt:
        pass


def cmd_journal(_wmi, args):
    rows = journal.tail(args.n)
    if not rows:
        print("No write attempts recorded yet.")
    for r in rows:
        print(f"{r['time']}  {show(r)}")
    print(f"\nFile: {journal.JOURNAL}")


# ---- changes hardware ----------------------------------------------------------

def cmd_mode(wmi, args):
    if args.action == "get":
        m = power.get_mode(wmi)
        print(f"{power.name_of(m)} ({m})")
        return
    print(show(power.set_mode(wmi, args.mode, force=args.force)))


def cmd_tune(wmi, args):
    if args.action == "list":
        print(f"{'Setting':<11}{'ID':<7}{'Now':>5}  {'Default':>7}  Allowed (Custom mode)")
        for r in tuning.describe(wmi):
            flag = "" if r["writable"] else "  (read-only)"
            print(f"{r['key']:<11}{r['id']:<7}{str(r['current']):>5}  {str(r['default']):>7}  "
                  f"{r['allowed']}{flag}")
            if r["key"] in tuning.NOTES:
                print(f"{'':<11}note: {tuning.NOTES[r['key']]}")
        print("\nPresets: " + "; ".join(f"{n} = {v}" for n, v in tuning.PRESETS.items()))
        print("Setting names are best guesses from the firmware ranges.")
        return
    if args.action == "set":
        if not args.key or args.value is None:
            sys.exit("usage: tune set <setting> <value>   (see: tune list)")
        entry = tuning.set_feature(wmi, args.key, args.value, force=args.force)
        print(show(entry))
        if entry["status"] == "mismatch" and args.key.startswith("gpu_"):
            print("hint: on LOQ 15ARP9 the firmware only accepts GPU changes while the GPU "
                  "is idle. Close games/3D apps and try again.")
    elif args.action == "preset":
        if not args.key:
            sys.exit(f"usage: tune preset <{'|'.join(tuning.PRESETS)}>")
        for e in tuning.apply_preset(wmi, args.key, force=args.force):
            print(show(e))
    print("\nNow in Custom mode. Consider running:  loqsmith guard")


def _bios() -> str:
    return actions.bios_version()


def cmd_fan(wmi, args):
    if args.action == "show":
        rows = fans.firmware_tables(wmi)
        print("Lenovo's stored fan curves (LENOVO_FAN_TABLE_DATA, read-only):")
        for r in sorted(rows, key=lambda r: (str(r["mode"]), r["fan"], r["sensor"])):
            print(f"  {r['mode']:<11} fan {r['fan']} sensor {r['sensor']}  "
                  f"temps {r['temps']}  rpm {r['rpm']}")
        mode = power.get_mode(wmi)
        print(f"\nLive table from Fan_Get_Table (current mode: {power.name_of(mode)}):")
        rpm = fans.custom_rpm(wmi)
        for key, t in fans.snapshot_all(wmi).items():
            if "error" in t:
                print(f"  fan/sensor {key}: error {t['error']}")
            else:
                print(f"  fan/sensor {key}: levels {t['fan']}  ->  rpm {fans.describe(t['fan'], rpm)}")
        verified = fans.is_verified(_bios())
        print("\nNothing was changed. " + ("Curve editing is unlocked (format verified)."
              if verified else "Curve editing unlocks after: loqsmith fan verify"))
        print("Presets: " + "; ".join(f"{n} = {v}" for n, v in fans.PRESETS.items()))
        return
    if args.action in ("set", "preset"):
        if args.action == "preset":
            if len(args.values) != 1 or args.values[0] not in fans.PRESETS:
                sys.exit(f"usage: fan preset <{'|'.join(fans.PRESETS)}>")
            levels = fans.PRESETS[args.values[0]]
        else:
            try:
                levels = [int(v) for v in args.values]
            except ValueError:
                sys.exit("usage: fan set <10 levels>, e.g.  fan set 3 4 5 6 7 8 8 8 8 8")
        e = fans.set_curve(wmi, levels, _bios(), force=args.force)
        print(show(e))
        print(f"rpm per point: {fans.describe(e['readback'] or levels, fans.custom_rpm(wmi))}")
        print("\nNow in Custom mode. Lenovo's curve comes back with: loqsmith restore")
        return
    if args.action == "verify":
        bios = _bios()
        e = fans.verify(wmi, bios, force=args.force)
        print(show(e))
        if e["changed"]:
            print("\nWARNING: tables changed after writing identical values:", e["changed"])
            print("The frame format is NOT confirmed on this BIOS. LOQsmith switched to "
                  "Balanced,\nwhich uses Lenovo's own fan curve. Avoid Custom mode (Fn+Q) "
                  "until this is resolved,\nand share this output.")
        else:
            print(f"\nVerified: the frame format round-trips on BIOS {bios}. "
                  "Fan behaviour was not changed.")
        if not e["changed"]:
            print("Still in Custom mode. Run  loqsmith restore  to return to your original mode.")


def cmd_restore(wmi, args):
    for e in actions.restore_all(wmi, _bios(), force=args.force, factory=args.factory):
        print(show(e))


def cmd_vantage(_wmi, args):
    from loqsmith import vantage
    ctl = vantage.WindowsServices()
    if args.action == "status":
        st = vantage.status(ctl)
        print("Lenovo Vantage: " + (f"paused by LOQsmith since {st['paused_at']}"
                                    if st["paused"] else "not paused by LOQsmith"))
        for svc in st["services"]:
            print(f"  {svc['display']} ({svc['name']}): {svc['now']}")
        return
    entries = vantage.pause(ctl) if args.action == "pause" else vantage.resume(ctl)
    if not entries:
        print("Nothing to do: " + ("Lenovo Vantage's services are not installed."
                                   if args.action == "pause"
                                   else "Lenovo Vantage was not paused by LOQsmith."))
    for e in entries:
        print(show(e))


def cmd_guard(wmi, args):
    print(f"Watchdog: reverting Custom mode to {args.fallback} if CPU >= {args.cpu_max}C or "
          f"GPU >= {args.gpu_max}C for {args.strikes} readings. Ctrl+C to stop.", flush=True)

    def tick(s, mode, hot, event):
        line = (f"{time.strftime('%H:%M:%S')}  {power.name_of(mode):<11} "
                f"CPU {s['cpu_temp_c']}C  GPU {s['gpu_temp_c']}C"
                + (f"  hot x{hot}" if hot else ""))
        print(line, flush=True)
        if event:
            print("  >>> " + event, flush=True)

    try:
        watchdog.run(wmi, interval=args.interval, cpu_max=args.cpu_max, gpu_max=args.gpu_max,
                     strikes=args.strikes, fallback=args.fallback, on_tick=tick)
    except KeyboardInterrupt:
        pass


def main():
    ap = argparse.ArgumentParser(prog="loqsmith")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("features")
    s = sub.add_parser("sensors")
    s.add_argument("--watch", type=float, default=0, help="refresh every N seconds")
    s.add_argument("--no-gpu", action="store_true", help="skip nvidia-smi (lets the dGPU sleep)")
    s.add_argument("--count", type=int, default=0, help="stop after N readings (with --watch)")
    w = sub.add_parser("watch")
    w.add_argument("--seconds", type=int, default=120)
    j = sub.add_parser("journal")
    j.add_argument("-n", type=int, default=20)

    m = sub.add_parser("mode")
    m.add_argument("action", choices=["get", "set"])
    m.add_argument("mode", nargs="?", choices=sorted(power.MODES))
    m.add_argument("--force", action="store_true",
                   help="write even if Vantage/Legion services are running")
    t = sub.add_parser("tune")
    t.add_argument("action", choices=["list", "set", "preset"])
    t.add_argument("key", nargs="?", help="setting name (tune set) or preset name")
    t.add_argument("value", nargs="?", type=int)
    t.add_argument("--force", action="store_true")
    r = sub.add_parser("restore")
    r.add_argument("--factory", action="store_true",
                   help="use firmware defaults for Custom mode instead of the saved originals")
    r.add_argument("--force", action="store_true")
    fp = sub.add_parser("fan")
    fp.add_argument("action", choices=["show", "verify", "set", "preset"])
    fp.add_argument("values", nargs="*", help="10 levels (fan set) or a preset name")
    fp.add_argument("--force", action="store_true")
    v = sub.add_parser("vantage")
    v.add_argument("action", choices=["status", "pause", "resume"])
    g = sub.add_parser("guard")
    g.add_argument("--interval", type=float, default=2.0)
    g.add_argument("--cpu-max", type=int, default=watchdog.DEFAULT_CPU_MAX)
    g.add_argument("--gpu-max", type=int, default=watchdog.DEFAULT_GPU_MAX)
    g.add_argument("--strikes", type=int, default=3)
    g.add_argument("--fallback", choices=["quiet", "balanced", "performance"],
                   default="balanced")

    args = ap.parse_args()
    if args.cmd == "mode" and args.action == "set" and not args.mode:
        ap.error("mode set needs a mode: " + ", ".join(power.MODES))

    handlers = {"status": cmd_status, "features": cmd_features, "sensors": cmd_sensors,
                "watch": cmd_watch, "journal": cmd_journal, "mode": cmd_mode,
                "tune": cmd_tune, "restore": cmd_restore, "guard": cmd_guard, "fan": cmd_fan,
                "vantage": cmd_vantage}
    journal.use_shared_state_if_installed()
    if not safety.is_admin():
        sys.exit("error: LOQsmith needs an admin terminal. Windows blocks Lenovo's firmware "
                 "interface (even reading it) for normal users.\n"
                 "Open PowerShell with 'Run as administrator', then:\n"
                 '  cd "' + str(Path(__file__).resolve().parents[1]) + '"')
    try:
        handlers[args.cmd](WmiClient(), args)
    except (WmiError, RuntimeError, ValueError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
