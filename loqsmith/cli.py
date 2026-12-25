# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""LOQsmith CLI - hardware control for Lenovo LOQ laptops (Windows).

Run as `loqsmith <command>` (via loqsmith.cmd) or `python -m loqsmith <command>`.

With the LOQsmith service installed, every command runs from a normal terminal: the
service does the firmware work, checks every value and logs which program asked, the
same as for the tray app. Without the service, commands need an admin terminal and
talk to the firmware directly. Two diagnostics always read the firmware directly and so
always need an admin terminal: `features` and `fan show --raw`.

Read-only:
  loqsmith status
  loqsmith sensors --watch 1         live temperatures, GPU power and clock
  loqsmith fps --watch 1             frame rate of the program in front (--app game.exe:
                                     of that program, whatever is in front)
  loqsmith watch                     press Fn+Q, see each mode's number
  loqsmith tune list                 tunable settings, current values, allowed values
  loqsmith journal                   every write attempt so far
  loqsmith fan show                  fan curves (--raw: every table Lenovo stores)
  loqsmith features                  firmware tunables per mode
  loqsmith rules                     automatic profiles and which ones hold right now

Changes hardware:
  loqsmith mode set performance
  loqsmith tune set gpu_tgp 60       switches to Custom mode first
  loqsmith tune preset cool
  loqsmith fan preset cool           also: fan set <10 levels>, fan verify
  loqsmith guard                     watchdog while you game in Custom mode
  loqsmith restore                   original values and mode
  loqsmith restore --factory         firmware defaults for Custom mode
  loqsmith vantage pause             stop Lenovo Vantage's background services (reversible)
  loqsmith vantage resume            put them back exactly as they were
  loqsmith vantage status
  loqsmith battery conservation      normal | conservation | rapid (no argument: status)
  loqsmith lock winkey on            fn | winkey | touchpad, on | off (no argument: status)
  loqsmith backlight 1               keyboard light level, 0 = off (no argument: status)
  loqsmith display 60                built-in screen refresh rate (no argument: status)
"""
import argparse
import platform
import sys
import time

if platform.system() != "Windows":
    sys.exit("LOQsmith currently runs on Windows only.")

from loqsmith import (actions, automation, display, energy, fans, features,  # noqa: E402
                      journal, package, power, safety, sysinfo, tuning, watchdog)
from loqsmith.wmi_client import WmiClient, WmiError  # noqa: E402

NEEDS_SERVICE_OR_ADMIN = (
    "error: the LOQsmith service is not running. Without it LOQsmith needs an admin "
    "terminal, because Windows blocks Lenovo's firmware interface (even reading it) for "
    "normal users.\nInstall the service once and every command works from a normal "
    f"terminal. {package.install_steps()}")
DIRECT_ONLY = ("error: '{what}' reads the firmware directly, so it needs an admin terminal "
               "(the service only answers LOQsmith's own fixed list of requests).")
VIA = {"lighting": "Lenovo's lighting interface",
       "lighting+driver": "Lenovo's lighting interface, then the Energy driver",
       "driver": "the Energy driver"}


# ---- where commands run ---------------------------------------------------------

def _service():
    """ServiceHardware if the LOQsmith service answers, else None."""
    try:
        from loqsmith.service.client import ServiceHardware
        from loqsmith.service.pipe import PipeClient, service_available
        client = PipeClient()
        if not service_available(client):
            return None
        journal.set_state_dir(journal.SHARED_STATE_DIR)
        return ServiceHardware(client)
    except Exception:  # noqa: BLE001 - no pipe, no pywin32: fall back to direct access
        return None


def connect():
    """The service (works for a normal user) if it answers, else direct firmware access,
    which needs an admin terminal."""
    hw = _service()
    if hw is not None:
        return hw
    if not safety.is_admin():
        sys.exit(NEEDS_SERVICE_OR_ADMIN)
    from loqsmith.ops import Hardware
    return Hardware()


class Session:
    """Connects on first use, so commands that need no firmware never ask for it."""

    def __init__(self, connector=connect):
        self._connector = connector
        self._hw = None

    @property
    def hw(self):
        if self._hw is None:
            self._hw = self._connector()
        return self._hw

    @property
    def via_service(self) -> bool:
        return bool(getattr(self.hw, "uses_service", False))

    @staticmethod
    def direct_wmi(what: str) -> WmiClient:
        if not safety.is_admin():
            sys.exit(DIRECT_ONLY.format(what=what))
        return WmiClient()


def show(entry: dict) -> str:
    st = journal.status_of(entry)
    s = f"[{st}] {entry['action']} {entry['target']}: {entry['old']} -> {entry['requested']}"
    if entry.get("readback") is not None:
        s += f" (read back {entry['readback']})"
    if entry.get("via"):
        s += f" through {VIA.get(entry['via'], entry['via'])}"
    for key in ("note", "error"):
        if entry.get(key):
            s += f"  note: {entry[key]}"
    return s


# ---- read-only -------------------------------------------------------------------

def cmd_status(s: Session, _args):
    try:
        cim = WmiClient("root\\cimv2")          # readable by normal users
        prod = cim.instances("Win32_ComputerSystemProduct")[0]
        bios = cim.instances("Win32_BIOS")[0]
        print(f"Model      : {prod.get('Version')} ({prod.get('Name')})")
        print(f"BIOS       : {bios.get('SMBIOSBIOSVersion')}")
    except (WmiError, IndexError) as e:
        print(f"Model      : unavailable - {e}")
    st = s.hw.state()
    print("Control    : " + ("through the LOQsmith service (no admin needed)" if s.via_service
                             else "direct firmware access (admin terminal)"))
    print(f"Power mode : {st['mode_name']} ({st['mode']})")
    if st.get("read_only"):
        print(f"Read-only  : {st['read_only']}")
    conflicts = st.get("conflicts") or []
    print(f"Conflicts  : {', '.join(conflicts) if conflicts else 'none'}")
    if st.get("vantage_paused"):
        print("Vantage    : paused by LOQsmith (loqsmith vantage resume)")
    try:
        snap = safety.load_snapshot()
        saved = f"{snap.get('taken')} {snap['values']}" if snap else "not taken yet"
    except safety.OriginalsDamaged:
        saved = "damaged, so  loqsmith restore  cannot use it"
    print(f"Snapshot   : {saved}")


def cmd_features(s: Session, _args):
    wmi = s.direct_wmi("features")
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


GPU_FIRST_WAIT_S = 3.0     # a graphics chip that was asleep needs a moment to answer


def cmd_sensors(s: Session, args):
    n, gpu = 0, not args.no_gpu
    try:
        while True:
            n += 1
            r = s.hw.state(gpu_details=gpu)["sensors"]
            end = time.monotonic() + GPU_FIRST_WAIT_S
            while n == 1 and gpu and not r.get("nvidia") and time.monotonic() < end:
                time.sleep(0.3)
                r = s.hw.state(gpu_details=gpu)["sensors"]
            nv = r.get("nvidia") or {}
            line = (f"{time.strftime('%H:%M:%S')}  CPU {r.get('cpu_temp_c')}C "
                    f"| GPU {r.get('gpu_temp_c')}C")
            if nv:
                line += (f" {nv.get('power.draw')}W/{nv.get('power.limit')}W "
                         f"{nv.get('clocks.gr')}MHz load {nv.get('utilization.gpu')}%")
            print(line, flush=True)
            if not args.watch or (args.count and n >= args.count):
                break
            time.sleep(args.watch)
    except KeyboardInterrupt:
        pass


FPS_FIRST_WAIT_S = 6.0     # PresentMon needs a moment to start and to see frames
FPS_KEEP_ASKING_S = 5.0    # the service stops measuring 30 s after the last request


def _fps_line(r: dict) -> str:
    if r["status"] == "off":
        return f"FPS off: {r.get('detail') or r.get('reason')}"
    if r["status"] != "ok":
        return f"no frame rate: {r.get('detail')}"
    low = f"   1% low {r['low1']:.0f}" if r.get("low1") else ""
    return f"{r['exe']}  {r['fps']:.0f} FPS{low}   ({r['runtime']})"


def cmd_fps(s: Session, args):
    from loqsmith.service.client import read_fps
    if args.app:
        def front():
            return 0, args.app                   # by name only
    else:
        front = sysinfo.foreground
    n = 0
    try:
        end = time.monotonic() + FPS_FIRST_WAIT_S
        r = read_fps(s.hw, front)
        while r["status"] == "waiting" and time.monotonic() < end:
            time.sleep(0.5)
            r = read_fps(s.hw, front)
        while True:
            n += 1
            print((f"{time.strftime('%H:%M:%S')}  " if args.watch else "") + _fps_line(r),
                  flush=True)
            if not args.watch or (args.count and n >= args.count):
                break
            left = args.watch
            while left > 0:
                time.sleep(min(left, FPS_KEEP_ASKING_S))
                left -= FPS_KEEP_ASKING_S
                r = read_fps(s.hw, front)
    except KeyboardInterrupt:
        pass


def cmd_watch(s: Session, args):
    print("Watching the power mode. Press Fn+Q; Ctrl+C to stop.", flush=True)
    end = time.time() + args.seconds
    last = s.hw.state()["mode"]
    print(f"{time.strftime('%H:%M:%S')}  mode {last} ({power.name_of(last)})", flush=True)
    try:
        while time.time() < end:
            time.sleep(args.poll)
            now = s.hw.state()["mode"]
            if now != last:
                print(f"{time.strftime('%H:%M:%S')}  mode {now} ({power.name_of(now)})",
                      flush=True)
                last = now
    except KeyboardInterrupt:
        pass
    if s.via_service:
        print("The service also logs these changes in History as 'observed'.")


def cmd_journal(s: Session, args):
    rows = s.hw.journal(args.n)
    if not rows:
        print("No write attempts recorded yet.")
    for r in rows:
        print(f"{r['time']}  {show(r)}")
    print(f"\nFile: {journal.JOURNAL}")


# ---- changes hardware ------------------------------------------------------------

def _custom_note(s: Session) -> str:
    return ("\nNow in Custom mode. The service's watchdog keeps an eye on temperatures."
            if s.via_service else "\nNow in Custom mode. Consider running:  loqsmith guard")


def cmd_mode(s: Session, args):
    if args.action == "get":
        st = s.hw.state()
        print(f"{st['mode_name']} ({st['mode']})")
        return
    print(show(s.hw.set_mode(args.mode, force=args.force)))


def cmd_tune(s: Session, args):
    if args.action == "list":
        d = s.hw.details()
        print(f"{'Setting':<11}{'ID':<7}{'Now':>5}  {'Default':>7}  Allowed (Custom mode)")
        for r in d["tuning"]:
            allowed = (r["allowed"] if r.get("allowed") is not None
                       else f"{r['min']}-{r['max']} step {r['step']}")
            flag = "" if r["writable"] else "  (read-only)"
            print(f"{r['key']:<11}{str(r.get('id', '')):<7}{str(r['current']):>5}  "
                  f"{str(r['default']):>7}  {allowed}{flag}")
            if r.get("note"):
                print(f"{'':<11}note: {r['note']}")
        print("\nPresets: " + "; ".join(f"{n} = {v}" for n, v in d["presets"].items()))
        print("Setting names are best guesses from the firmware ranges.")
        return
    if args.action == "set":
        if not args.key or args.value is None:
            sys.exit("usage: tune set <setting> <value>   (see: tune list)")
        if args.key not in tuning.KEYS:
            sys.exit(f"error: unknown setting {args.key!r} (see: loqsmith tune list)")
        for entry in s.hw.set_features({args.key: args.value}, force=args.force):
            print(show(entry))
            if entry["status"] == "mismatch" and args.key.startswith("gpu_"):
                print("hint: on LOQ 15ARP9 the firmware only accepts GPU changes while the "
                      "GPU is idle. Close games/3D apps and try again.")
    elif args.action == "preset":
        if args.key not in tuning.PRESETS:
            sys.exit(f"usage: tune preset <{'|'.join(tuning.PRESETS)}>")
        for e in s.hw.tuning_preset(args.key, force=args.force):
            print(show(e))
    print(_custom_note(s))


def _fan_raw(wmi):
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
    print("\nNothing was changed.")


def cmd_fan(s: Session, args):
    if args.action == "show":
        if args.raw:
            _fan_raw(s.direct_wmi("fan show --raw"))
            return
        f = s.hw.details()["fan"]
        if f.get("error"):
            sys.exit(f"error: {f['error']}")
        rpm = f.get("rpm") or []
        print(f"Lenovo's curve (the minimum): {f['baseline']}  ->  rpm "
              f"{fans.describe(f['baseline'], rpm)}")
        print(f"Custom-mode curve now       : {f['levels']}  ->  rpm "
              f"{fans.describe(f['levels'], rpm)}")
        for name, temps in (f.get("temps") or {}).items():
            print(f"  {name}: temperature steps {temps}")
        print("\nNothing was changed. " + ("Curve editing is unlocked (format verified)."
              if f.get("verified") else "Curve editing unlocks after: loqsmith fan verify"))
        print("Presets: " + "; ".join(f"{n} = {v}" for n, v in fans.PRESETS.items()))
        print("Every table Lenovo stores: loqsmith fan show --raw  (admin terminal)")
        return
    if args.action in ("set", "preset"):
        if args.action == "preset":
            if len(args.values) != 1 or args.values[0] not in fans.PRESETS:
                sys.exit(f"usage: fan preset <{'|'.join(fans.PRESETS)}>")
            levels = list(fans.PRESETS[args.values[0]])
            e = s.hw.fan_preset(args.values[0], force=args.force)
        else:
            try:
                levels = [int(v) for v in args.values]
            except ValueError:
                sys.exit("usage: fan set <10 levels>, e.g.  fan set 3 4 5 6 7 8 8 8 8 8")
            e = s.hw.fan_curve(levels, force=args.force)
        print(show(e))
        rpm = (s.hw.details().get("fan") or {}).get("rpm")
        if rpm:
            print(f"rpm per point: {fans.describe(e.get('readback') or levels, rpm)}")
        print("\nNow in Custom mode. Lenovo's curve comes back with: loqsmith restore")
        return
    if args.action == "verify":
        e = s.hw.fan_verify(force=args.force)
        bios = actions.bios_version()
        print(show(e))
        if e.get("changed"):
            print("\nWARNING: tables changed after writing identical values:", e["changed"])
            print("The frame format is NOT confirmed on this BIOS. LOQsmith switched to "
                  "Balanced,\nwhich uses Lenovo's own fan curve. Avoid Custom mode (Fn+Q) "
                  "until this is resolved,\nand share this output.")
        else:
            print(f"\nVerified: the frame format round-trips on BIOS {bios}. "
                  "Fan behaviour was not changed.")
            print("Still in Custom mode. Run  loqsmith restore  to return to your original mode.")


def cmd_restore(s: Session, args):
    for e in s.hw.restore(force=args.force, factory=args.factory):
        print(show(e))


def cmd_battery(s: Session, args):
    if args.mode:
        print(show(s.hw.set_battery_mode(args.mode, force=args.force)))
    st = s.hw.state()
    now = (st.get("devices") or {}).get("battery_mode")
    print(f"Battery mode : {now or 'not available on this laptop'}")
    info = st.get("battery") or {}
    if info:
        print(f"Charge       : {info.get('percent')}% "
              f"({'on AC' if info.get('on_ac') else 'on battery'})")
        print(f"Health       : {info.get('health_percent')}% "
              f"({info.get('full_mwh')} of {info.get('design_mwh')} mWh), "
              f"{info.get('cycles')} cycles")


LOCKS = {"fn": "fn_lock", "winkey": "win_key_lock", "touchpad": "touchpad_lock"}


def cmd_lock(s: Session, args):
    if args.which:
        if not args.state:
            sys.exit("say on or off, e.g.  loqsmith lock winkey on")
        setter = getattr(s.hw, f"set_{LOCKS[args.which]}")
        print(show(setter(args.state == "on", force=args.force)))
    now = s.hw.state().get("devices") or {}
    for name, key in LOCKS.items():
        value = now.get(key)
        print(f"{name:<9}: " + ("not available" if value is None else ("on" if value else "off")))


def cmd_backlight(s: Session, args):
    if args.level is not None:
        print(show(s.hw.set_keyboard_backlight(args.level, force=args.force)))
    light = (s.hw.state().get("devices") or {}).get("keyboard_backlight")
    print("Keyboard light: " + ("not available" if light is None
                                else f"level {light['level']} of 0-{light['max']}"))


def _panel_ids() -> list:
    """The built-in panel's IDs, from the service if it runs. Without them the display
    code falls back to the primary display, so this never needs admin."""
    hw = _service()
    try:
        if hw is not None:
            return hw.state().get("panel_ids") or []
        if safety.is_admin():
            return display.internal_panel_ids(WmiClient())
    except Exception:  # noqa: BLE001
        pass
    return []


def cmd_display(_s: Session, args):
    ids = _panel_ids()
    d = display.Display()
    if args.hz:
        print(show(d.set_hz(ids, args.hz)))
    st = d.status(ids)
    print("Built-in screen: " + ("not active" if st is None else
                                 f"{st['hz']} Hz (offers {', '.join(map(str, st['rates']))} Hz)"))


def cmd_vantage(s: Session, args):
    if args.action == "status":
        st = s.hw.vantage_status()
        print("Lenovo Vantage: " + (f"paused by LOQsmith since {st['paused_at']}"
                                    if st["paused"] else "not paused by LOQsmith"))
        for svc in st["services"]:
            print(f"  {svc['display']} ({svc['name']}): {svc['now']}")
        return
    entries = s.hw.vantage_pause() if args.action == "pause" else s.hw.vantage_resume()
    if not entries:
        print("Nothing to do: " + ("Lenovo Vantage's services are not installed."
                                   if args.action == "pause"
                                   else "Lenovo Vantage was not paused by LOQsmith."))
    for e in entries:
        print(show(e))


def cmd_rules(_s: Session, _args):
    """Rules run in the tray app; this only reads them (no firmware, no admin)."""
    path = automation.user_dir() / automation.RULES_FILE
    rules, problems = automation.load_rules(path)
    facts = sysinfo.facts()
    print(f"Rules file: {path}")
    if not rules:
        print("No rules yet. Add them in the LOQsmith window, Automation tab.")
    for i, r in enumerate(rules, 1):
        state = ("off" if not r["enabled"]
                 else "holds now" if automation.matches(r, facts) else "waiting")
        print(f"{i}. [{state}] {r['name']}: {automation.describe_when(r)} -> "
              f"{automation.describe_do(r)}")
    for p in problems:
        print(f"left out: {p}")
    print("Rules run in the tray app (loqsmith-tray), which has to be running.")


def cmd_guard(s: Session, args):
    if s.via_service:
        print(f"The LOQsmith service already runs this watchdog all the time: Custom mode "
              f"goes back to Balanced when the CPU reaches {watchdog.DEFAULT_CPU_MAX}C or "
              f"the GPU {watchdog.DEFAULT_GPU_MAX}C for 3 readings in a row.\n"
              "Showing what it sees. Ctrl+C to stop.", flush=True)
        if (args.cpu_max, args.gpu_max, args.strikes, args.fallback) != (
                watchdog.DEFAULT_CPU_MAX, watchdog.DEFAULT_GPU_MAX, 3, "balanced"):
            print("note: other limits apply only without the service (admin terminal).")
        seen = None
        try:
            while True:
                st = s.hw.state()
                r = st.get("sensors") or {}
                print(f"{time.strftime('%H:%M:%S')}  {st['mode_name']:<11} "
                      f"CPU {r.get('cpu_temp_c')}C  GPU {r.get('gpu_temp_c')}C", flush=True)
                if st.get("last_alert") and st["last_alert"] != seen:
                    seen = st["last_alert"]
                    print("  >>> " + str(seen[1]), flush=True)
                time.sleep(args.interval)
        except KeyboardInterrupt:
            pass
        return
    print(f"Watchdog: reverting Custom mode to {args.fallback} if CPU >= {args.cpu_max}C or "
          f"GPU >= {args.gpu_max}C for {args.strikes} readings. Ctrl+C to stop.", flush=True)

    def tick(r, mode, hot, event):
        line = (f"{time.strftime('%H:%M:%S')}  {power.name_of(mode):<11} "
                f"CPU {r['cpu_temp_c']}C  GPU {r['gpu_temp_c']}C"
                + (f"  hot x{hot}" if hot else ""))
        print(line, flush=True)
        if event:
            print("  >>> " + event, flush=True)

    try:
        watchdog.run(WmiClient(), interval=args.interval, cpu_max=args.cpu_max,
                     gpu_max=args.gpu_max, strikes=args.strikes, fallback=args.fallback,
                     on_tick=tick)
    except KeyboardInterrupt:
        pass


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="loqsmith")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("features")
    sub.add_parser("rules")
    sn = sub.add_parser("sensors")
    sn.add_argument("--watch", type=float, default=0, help="refresh every N seconds")
    sn.add_argument("--no-gpu", action="store_true",
                    help="skip nvidia-smi (lets the dGPU sleep)")
    sn.add_argument("--count", type=int, default=0, help="stop after N readings (with --watch)")
    fr = sub.add_parser("fps")
    fr.add_argument("--watch", type=float, default=0, help="refresh every N seconds")
    fr.add_argument("--app", help="a program's file name, e.g. game.exe, instead of the "
                                  "program in front")
    fr.add_argument("--count", type=int, default=0, help="stop after N readings (with --watch)")
    w = sub.add_parser("watch")
    w.add_argument("--seconds", type=int, default=120)
    w.add_argument("--poll", type=float, default=0.5, help=argparse.SUPPRESS)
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
    fp.add_argument("--raw", action="store_true",
                    help="fan show: every table Lenovo stores (admin terminal)")
    fp.add_argument("--force", action="store_true")
    b = sub.add_parser("battery")
    b.add_argument("mode", nargs="?", choices=energy.BATTERY_MODES)
    b.add_argument("--force", action="store_true")
    lk = sub.add_parser("lock")
    lk.add_argument("which", nargs="?", choices=sorted(LOCKS))
    lk.add_argument("state", nargs="?", choices=["on", "off"])
    lk.add_argument("--force", action="store_true")
    bl = sub.add_parser("backlight")
    bl.add_argument("level", nargs="?", type=int)
    bl.add_argument("--force", action="store_true")
    dp = sub.add_parser("display")
    dp.add_argument("hz", nargs="?", type=int)
    v = sub.add_parser("vantage")
    v.add_argument("action", choices=["status", "pause", "resume"])
    g = sub.add_parser("guard")
    g.add_argument("--interval", type=float, default=2.0)
    g.add_argument("--cpu-max", type=int, default=watchdog.DEFAULT_CPU_MAX)
    g.add_argument("--gpu-max", type=int, default=watchdog.DEFAULT_GPU_MAX)
    g.add_argument("--strikes", type=int, default=3)
    g.add_argument("--fallback", choices=["quiet", "balanced", "performance"],
                   default="balanced")
    return ap


HANDLERS = {"status": cmd_status, "features": cmd_features, "sensors": cmd_sensors,
            "watch": cmd_watch, "journal": cmd_journal, "mode": cmd_mode, "tune": cmd_tune,
            "restore": cmd_restore, "guard": cmd_guard, "fan": cmd_fan,
            "vantage": cmd_vantage, "battery": cmd_battery, "lock": cmd_lock,
            "backlight": cmd_backlight, "display": cmd_display, "rules": cmd_rules,
            "fps": cmd_fps}


def main(argv=None, session: Session | None = None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.cmd == "mode" and args.action == "set" and not args.mode:
        ap.error("mode set needs a mode: " + ", ".join(power.MODES))
    journal.use_shared_state_if_installed()
    try:
        HANDLERS[args.cmd](session or Session(), args)
        journal.flush()             # without the service, nobody would try again later
    except (WmiError, RuntimeError, ValueError, OSError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
