# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""
probe.py - read-only capability probe for Lenovo LOQ / Legion laptops (Windows).

What it does
  * Default: reads every LENOVO_* class in root\\WMI (methods, parameters,
    qualifiers, instances/settings) plus basic system info and running
    Lenovo services. Nothing is written to the hardware.
  * --getters: also CALLS read-only methods - names starting with Get/IsSupport
    that take no inputs - and reads the current value of every feature ID
    listed in LENOVO_CAPABILITY_DATA_01 via LENOVO_OTHER_METHOD.GetFeatureValue.
    Set* and every other method are never called.

Serial numbers and UUIDs are redacted so the JSON is safe to share.

Requires: Windows, Python 3.10+, `pip install pywin32`
Usage:    python probe.py              (try as normal user first)
          python probe.py --getters    (from an admin terminal)
"""
import argparse
import ctypes
import datetime
import json
import platform
import re
import sys

try:
    import pythoncom
    import win32com.client
except ImportError:
    sys.exit("pywin32 is required:  pip install pywin32")

PROBE_VERSION = "0.1.0"
GETTER = re.compile(r"^(Get|IsSupport)", re.I)
REDACT = re.compile(r"serial|uuid|identifyingnumber", re.I)
EVENT_BASES = {"__event", "__extrinsicevent", "wmievent"}


# ---------- helpers ---------------------------------------------------------

def short(err):
    return str(err).replace("\n", " ")[:240]


def to_py(v):
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (tuple, list)):
        return [to_py(x) for x in v]
    return str(v)


def props(obj):
    out = {}
    for p in obj.Properties_:
        if REDACT.search(p.Name):
            out[p.Name] = "<redacted>"
            continue
        try:
            out[p.Name] = to_py(p.Value)
        except Exception as e:  # noqa: BLE001
            out[p.Name] = f"<error: {short(e)}>"
    return out


def quals(obj):
    out = {}
    try:
        for q in obj.Qualifiers_:
            out[q.Name] = to_py(q.Value)
    except Exception:  # noqa: BLE001
        pass
    return out


def param_list(params):
    if params is None:
        return []
    res = []
    for p in params.Properties_:
        res.append({
            "name": p.Name,
            "cim_type": p.CIMType,
            "is_array": bool(p.IsArray),
            "qualifiers": quals(p),
        })
    return res


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return None


def query(svc, wql):
    try:
        return [props(o) for o in svc.ExecQuery(wql)]
    except Exception as e:  # noqa: BLE001
        return [{"error": short(e)}]


# ---------- collectors -------------------------------------------------------

def system_info(cim):
    pick = lambda rows, keys: [{k: r.get(k) for k in keys} for r in rows]  # noqa: E731
    return {
        "product": pick(query(cim, "SELECT * FROM Win32_ComputerSystemProduct"),
                        ["Vendor", "Name", "Version"]),
        "bios": pick(query(cim, "SELECT * FROM Win32_BIOS"),
                     ["Manufacturer", "SMBIOSBIOSVersion", "ReleaseDate"]),
        "cpu": pick(query(cim, "SELECT * FROM Win32_Processor"),
                    ["Name", "NumberOfCores", "NumberOfLogicalProcessors"]),
        "gpu": pick(query(cim, "SELECT * FROM Win32_VideoController"),
                    ["Name", "DriverVersion"]),
        "os": pick(query(cim, "SELECT * FROM Win32_OperatingSystem"),
                   ["Caption", "Version", "BuildNumber"]),
    }


def lenovo_services(cim):
    rows = query(cim, "SELECT Name, DisplayName, State, StartMode FROM Win32_Service "
                      "WHERE Name LIKE '%Lenovo%' OR DisplayName LIKE '%Lenovo%' "
                      "OR DisplayName LIKE '%Legion%' OR Name = 'ImControllerService'")
    return [{k: r.get(k) for k in ("Name", "DisplayName", "State", "StartMode")} for r in rows]


def call_getters(cls_name, inst, methods):
    results = {}
    for m in methods:
        name = m["name"]
        if not GETTER.match(name) or m["in"]:
            continue
        try:
            out = inst.ExecMethod_(name)
            results[name] = props(out) if out is not None else None
        except Exception as e:  # noqa: BLE001
            results[name] = {"error": short(e)}
    return results


def read_feature_values(svc, classes):
    caps = classes.get("LENOVO_CAPABILITY_DATA_01", {}).get("instances", [])
    other = classes.get("LENOVO_OTHER_METHOD")
    if not caps or not other or not other.get("instances"):
        return [], "LENOVO_CAPABILITY_DATA_01 or LENOVO_OTHER_METHOD not available"
    gm = next((m for m in other["methods"] if m["name"] == "GetFeatureValue"), None)
    if gm is None or len(gm["in"]) != 1:
        return [], "GetFeatureValue missing or does not take exactly one input; skipped"
    pname = gm["in"][0]["name"]
    cls = svc.Get("LENOVO_OTHER_METHOD")
    inst = list(svc.InstancesOf("LENOVO_OTHER_METHOD"))[0]
    values = []
    for cap in caps:
        fid = cap.get("IDs")
        if not isinstance(fid, int):
            continue
        entry = {"id": fid, "id_hex": f"0x{fid & 0xFFFFFFFF:08X}", "capability": cap}
        try:
            ip = cls.Methods_("GetFeatureValue").InParameters.SpawnInstance_()
            ip.Properties_(pname).Value = fid
            entry["current"] = props(inst.ExecMethod_("GetFeatureValue", ip))
        except Exception as e:  # noqa: BLE001
            entry["current"] = {"error": short(e)}
        values.append(entry)
    return values, None


def collect_classes(svc, call):
    classes, getter_results = {}, {}
    lenovo = [c for c in svc.SubclassesOf() if c.Path_.Class.lower().startswith("lenovo")]
    for cls in sorted(lenovo, key=lambda c: c.Path_.Class):
        name = cls.Path_.Class
        derivation = [str(d) for d in (cls.Derivation_ or ())]
        is_event = any(d.lower() in EVENT_BASES for d in derivation)
        entry = {
            "derivation": derivation,
            "is_event": is_event,
            "qualifiers": quals(cls),
            "properties": [p.Name for p in cls.Properties_],
            "methods": [],
            "instances": [],
        }
        for m in cls.Methods_:
            entry["methods"].append({
                "name": m.Name,
                "qualifiers": quals(m),
                "in": param_list(m.InParameters),
                "out": param_list(m.OutParameters),
            })
        if not is_event:
            try:
                insts = list(svc.InstancesOf(name))
                entry["instances"] = [props(i) for i in insts]
            except Exception as e:  # noqa: BLE001
                insts = []
                entry["instances_error"] = short(e)
            if call and insts and entry["methods"]:
                getter_results[name] = call_getters(name, insts[0], entry["methods"])
        classes[name] = entry
    return classes, getter_results


# ---------- main ------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Read-only Lenovo WMI capability probe")
    ap.add_argument("--getters", action="store_true",
                    help="also call read-only Get*/IsSupport* methods (run as admin)")
    ap.add_argument("--out", help="output JSON path")
    args = ap.parse_args()

    if platform.system() != "Windows":
        sys.exit("This probe only runs on Windows.")

    pythoncom.CoInitialize()
    loc = win32com.client.Dispatch("WbemScripting.SWbemLocator")
    try:
        wmi = loc.ConnectServer(".", "root\\WMI")
        cim = loc.ConnectServer(".", "root\\cimv2")
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Could not open WMI: {short(e)}")

    report = {
        "probe_version": PROBE_VERSION,
        "time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "writes_performed": False,
        "getters_called": args.getters,
        "is_admin": is_admin(),
        "system": system_info(cim),
        "lenovo_services": lenovo_services(cim),
    }
    classes, getter_results = collect_classes(wmi, args.getters)
    report["classes"] = classes
    report["getter_results"] = getter_results
    if args.getters:
        report["feature_values"], note = read_feature_values(wmi, classes)
        if note:
            report["feature_values_note"] = note

    prod = (report["system"]["product"] or [{}])[0]
    bios = (report["system"]["bios"] or [{}])[0]
    tag = re.sub(r"[^A-Za-z0-9]+", "_", f"{prod.get('Name')}_{bios.get('SMBIOSBIOSVersion')}")
    mode = "full" if args.getters else "basic"
    out = args.out or f"loq_probe_{tag}_{mode}.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, default=str)

    # ---- console summary ----
    methods = {n: len(c["methods"]) for n, c in classes.items() if c["methods"]}
    data = {n: len(c["instances"]) for n, c in classes.items()
            if not c["methods"] and c["instances"]}
    print(f"Model      : {prod.get('Version')} ({prod.get('Name')})")
    print(f"BIOS       : {bios.get('SMBIOSBIOSVersion')}")
    print(f"Admin      : {report['is_admin']}")
    print(f"Classes    : {len(classes)} LENOVO_* "
          f"({sum(c['is_event'] for c in classes.values())} event classes)")
    print("Method classes (method count):")
    for n, k in methods.items():
        err = classes[n].get("instances_error")
        print(f"  {n:<40} {k:>3}" + (f"   [no instance: {err[:60]}]" if err else ""))
    print("Data classes (instance count):")
    for n, k in data.items():
        print(f"  {n:<40} {k:>3}")
    running = [s for s in report["lenovo_services"] if s.get("State") == "Running"]
    print(f"Lenovo services running: {len(running)}")
    for s in running:
        print(f"  - {s.get('DisplayName')} ({s.get('Name')})")
    if args.getters:
        ok = sum(1 for r in getter_results.values() for v in r.values()
                 if isinstance(v, dict) and "error" not in v)
        bad = sum(1 for r in getter_results.values() for v in r.values()
                  if isinstance(v, dict) and "error" in v)
        print(f"Getters    : {ok} ok, {bad} failed")
        fan = getter_results.get("LENOVO_GAMEZONE_DATA", {}).get("GetSmartFanMode")
        if fan:
            print(f"Power mode : GetSmartFanMode -> {fan}")
        print(f"Features   : {len(report.get('feature_values', []))} values read "
              f"{report.get('feature_values_note', '')}")
    print(f"\nNo hardware settings were changed. Saved: {out}")


if __name__ == "__main__":
    main()
