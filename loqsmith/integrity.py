# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Check that only administrators can change the code the service runs.

The service runs as SYSTEM. If a normal program could modify the Python interpreter,
the standard library, pywin32 or LOQsmith's own code, it could get its code run as
SYSTEM the next time the service starts. scripts/install_service.ps1 therefore puts all
of it under C:\\Program Files\\LOQsmith, where only administrators can write.

At startup the service checks the permissions (owner and ACL) of everything it loads
code from: LOQsmith's folder, the interpreter and its DLL, every folder on the import
path and pywin32's cache, plus its state folder (journal, saved originals, fan-format
record). The
result goes into the service log and the `ping` answer, so a weak setup (for example,
the service started from a per-user Python by hand) is visible instead of silent.

Programs of Windows and its drivers are started from system32() by their full path. They are
never looked for by name: a folder on the PC's PATH may be open to any program.
"""
import platform
import sys
from pathlib import Path

# ACE types that grant access: allowed, allowed-object, allowed-callback, allowed-
# callback-object. Deny entries are ignored, which can only over-report weakness.
ALLOW_TYPES = {0, 5, 9, 11}

# Rights that let someone change or replace files: write data / add file, append data /
# add subfolder, delete child, delete, change permissions, take ownership, generic write,
# generic all. Read and execute rights are fine.
WRITE_RIGHTS = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x40000000 | 0x10000000

TRUSTED = {
    "S-1-5-18": "SYSTEM",
    "S-1-5-32-544": "Administrators",
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464": "TrustedInstaller",
    # Applies only to files someone was already allowed to create; that right is
    # checked separately, for the actual group or user.
    "S-1-3-0": "CREATOR OWNER",
}
KNOWN = {
    "S-1-1-0": "Everyone",
    "S-1-5-4": "INTERACTIVE",
    "S-1-5-11": "Authenticated Users",
    "S-1-5-32-545": "Users",
    "S-1-5-32-547": "Power Users",
}


def system32() -> Path:  # pragma: no cover - Windows only
    """Windows' own program folder. Asked from Windows: environment variables can be changed."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    k32.GetSystemDirectoryW.restype = wintypes.UINT
    buf = ctypes.create_unicode_buffer(260)
    if not k32.GetSystemDirectoryW(buf, len(buf)):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(buf.value)


def weak_principals(aces, owner: str | None = None) -> list[str]:
    """SIDs, other than the trusted ones, that can change an object.

    aces: (ace_type, ace_flags, access_mask, sid) for each entry of its DACL.
    owner: the object's owner, which can always rewrite its permissions.
    Inherit-only entries count too: they decide who can change the files inside.
    """
    weak = []
    if owner and owner not in TRUSTED:
        weak.append(owner)
    for ace_type, _flags, mask, sid in aces:
        if ace_type in ALLOW_TYPES and mask & WRITE_RIGHTS and sid not in TRUSTED \
                and sid not in weak:
            weak.append(sid)
    return weak


def read_acl(path):  # pragma: no cover - Windows only
    """(owner SID, [(type, flags, mask, SID), ...]); the list is None for a NULL DACL,
    which gives everyone full control."""
    import win32security
    info = win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION
    sd = win32security.GetNamedSecurityInfo(str(path), win32security.SE_FILE_OBJECT, info)
    owner = sd.GetSecurityDescriptorOwner()
    owner = win32security.ConvertSidToStringSid(owner) if owner else None
    dacl = sd.GetSecurityDescriptorDacl()
    if dacl is None:
        return owner, None
    aces = []
    for i in range(dacl.GetAceCount()):
        ace = dacl.GetAce(i)
        (ace_type, flags), mask, sid = ace[0], ace[1], ace[-1]
        aces.append((ace_type, flags, mask, win32security.ConvertSidToStringSid(sid)))
    return owner, aces


def audit(paths, reader=read_acl) -> dict:
    """{"protected": True/False, "weak": {path: [SID, ...]}, "error": None}, or
    protected None with an error message if a check could not be made."""
    weak = {}
    for p in paths:
        try:
            owner, aces = reader(p)
        except Exception as e:  # noqa: BLE001 - report it; never stop the service
            return {"protected": None, "weak": weak, "error": f"{p}: {e}"}
        bad = ["S-1-1-0"] if aces is None else weak_principals(aces, owner)
        if bad:
            weak[str(p)] = bad
    return {"protected": not weak, "weak": weak, "error": None}


def runtime_paths() -> list[Path]:
    """Everything the service loads code from: LOQsmith's folder, the interpreter, its
    DLL, and every existing folder on the import path. Folders are enough: the
    installer resets every file inside to inherit its folder's permissions."""
    code_dir = Path(__file__).resolve().parent.parent
    prefix = Path(sys.prefix)
    candidates = [code_dir, Path(sys.executable),
                  prefix / f"python{sys.version_info[0]}{sys.version_info[1]}.dll",
                  # pywin32's own DLLs load from here, not from the import path
                  prefix / "Lib" / "site-packages" / "pywin32_system32"]
    # its cache of COM classes too, which can run code when it is read. Unless it has a folder
    # of its own (scripts/build_runtime.py makes one) pywin32 keeps it in the temp folder.
    cache = getattr(sys.modules.get("win32com"), "__gen_path__", None)
    candidates += [Path(p) for p in (*sys.path, cache) if p]
    out, seen = [], set()
    for p in candidates:
        try:
            p = p.resolve()
        except OSError:
            continue
        if p not in seen and p.exists():
            seen.add(p)
            out.append(p)
    return out


def account_name(sid: str) -> str:
    if sid in TRUSTED:
        return TRUSTED[sid]
    if sid in KNOWN:
        return KNOWN[sid]
    try:  # pragma: no cover - Windows only
        import win32security
        name, domain, _ = win32security.LookupAccountSid(
            None, win32security.ConvertStringSidToSid(sid))
        return f"{domain}\\{name}" if domain else name
    except Exception:  # noqa: BLE001 - unknown or deleted account
        return sid


def check_runtime(paths=None, reader=read_acl, extra=()) -> dict:
    """What the service reports about itself: Python version, where it runs from, and
    whether only administrators can change any of it. `extra`: more folders to check,
    such as the service's state folder."""
    base = {"python": platform.python_version(), "path": sys.prefix}
    try:
        result = audit([*(runtime_paths() if paths is None else paths), *extra], reader)
    except Exception as e:  # noqa: BLE001 - the check must never stop the service
        return {**base, "protected": None, "weak": {}, "error": str(e)}
    result["weak"] = {p: [account_name(s) for s in sids] for p, sids in result["weak"].items()}
    return {**base, **result}
