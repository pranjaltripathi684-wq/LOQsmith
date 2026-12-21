# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Named-pipe transport between the app and the service (Windows).

Security properties:
  * DACL: SYSTEM and Administrators full control; interactive users read/write only.
    Network logons get nothing, and remote clients are rejected outright.
  * The pipe is created once with FILE_FLAG_FIRST_PIPE_INSTANCE and never closed
    (Disconnect/Connect per client), so no other process can squat the name between
    clients. If the name is already taken at start-up, the service refuses to run.
  * The client checks that the pipe's owner is SYSTEM or Administrators before
    sending anything, so a fake "service" started by a normal user is rejected.
  * The client connects with SECURITY_IDENTIFICATION, so the server can identify but
    never impersonate it.
  * Each request is attributed to the calling program (exe path, pid, user).
"""
import json

from . import protocol

PIPE_NAME = r"\\.\pipe\LOQsmith"
# SY = LocalSystem, BA = Builtin Administrators, IU = Interactive users
PIPE_SDDL = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)"
TRUSTED_OWNERS = {"S-1-5-18", "S-1-5-32-544"}

PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
SECURITY_SQOS_PRESENT = 0x00100000
SECURITY_IDENTIFICATION = 0x00010000
ERROR_FILE_NOT_FOUND = 2
ERROR_PIPE_BUSY = 231
ERROR_MORE_DATA = 234
ERROR_PIPE_CONNECTED = 535
BUFFER = 64 * 1024


class ServiceUnavailable(RuntimeError):
    pass


def _read_message(handle, limit: int) -> bytes:
    import win32file
    chunks, total = [], 0
    while True:
        rc, data = win32file.ReadFile(handle, BUFFER)
        chunks.append(data)
        total += len(data)
        if total > limit:
            raise protocol.ProtocolError("invalid", "message too large")
        if rc != ERROR_MORE_DATA:
            return b"".join(chunks)


# ---- client ---------------------------------------------------------------------------

class ClientBase:
    """Request/response logic, independent of the transport (tests use a loopback)."""

    why: str | None = None      # label sent with each request while set (see because())

    def call(self, op: str, **args):
        request = {"v": protocol.VERSION, "op": op, "args": args}
        if self.why:
            request["why"] = self.why
        raw = self._roundtrip(protocol.encode(request))
        resp = json.loads(raw.decode("utf-8"))
        if resp.get("ok"):
            return resp.get("result")
        raise protocol.to_exception(resp.get("error") or {})

    def _roundtrip(self, data: bytes) -> bytes:  # pragma: no cover - abstract
        raise NotImplementedError


class PipeClient(ClientBase):
    def __init__(self, name: str = PIPE_NAME, timeout_ms: int = 5000):
        self.name = name
        self.timeout_ms = timeout_ms

    def _open(self):
        import pywintypes
        import win32file
        import win32pipe
        try:
            h = win32file.CreateFile(
                self.name, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None,
                win32file.OPEN_EXISTING, SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, None)
        except pywintypes.error as e:
            if e.winerror == ERROR_FILE_NOT_FOUND:
                raise ServiceUnavailable("the LOQsmith service is not running") from e
            if e.winerror != ERROR_PIPE_BUSY:
                raise
            win32pipe.WaitNamedPipe(self.name, self.timeout_ms)
            h = win32file.CreateFile(
                self.name, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None,
                win32file.OPEN_EXISTING, SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, None)
        win32pipe.SetNamedPipeHandleState(h, win32pipe.PIPE_READMODE_MESSAGE, None, None)
        return h

    @staticmethod
    def _check_owner(handle) -> None:
        import win32security
        sd = win32security.GetSecurityInfo(handle, win32security.SE_KERNEL_OBJECT,
                                           win32security.OWNER_SECURITY_INFORMATION)
        owner = win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())
        if owner not in TRUSTED_OWNERS:
            raise RuntimeError(f"refusing to talk to {PIPE_NAME}: it is owned by {owner}, "
                               "not by SYSTEM or Administrators (possible impostor)")

    def _roundtrip(self, data: bytes) -> bytes:
        import win32file
        h = self._open()
        try:
            self._check_owner(h)
            win32file.WriteFile(h, data)
            return _read_message(h, protocol.MAX_MESSAGE * 16)
        finally:
            win32file.CloseHandle(h)


def service_available(client: ClientBase | None = None) -> bool:
    try:
        (client or PipeClient(timeout_ms=1000)).call("ping")
        return True
    except Exception:  # noqa: BLE001
        return False


# ---- server ---------------------------------------------------------------------------

def describe_client(handle) -> str:
    """'C:\\path\\app.exe [pid 1234, LAPTOP\\user]' for the process on the other end."""
    import ctypes
    import win32api
    import win32con
    import win32pipe
    import win32security
    pid = win32pipe.GetNamedPipeClientProcessId(handle)
    exe, user = "?", None
    try:
        hp = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_uint32(len(buf))
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(int(hp), 0, buf,
                                                                 ctypes.byref(size)):
                exe = buf.value
            tok = win32security.OpenProcessToken(hp, win32con.TOKEN_QUERY)
            sid = win32security.GetTokenInformation(tok, win32security.TokenUser)[0]
            name, domain, _ = win32security.LookupAccountSid(None, sid)
            user = f"{domain}\\{name}"
        finally:
            win32api.CloseHandle(hp)
    except Exception:  # noqa: BLE001 - attribution is best effort, never blocks a request
        pass
    return f"{exe} [pid {pid}" + (f", {user}]" if user else "]")


class PipeServer:
    def __init__(self, handler, name: str = PIPE_NAME, log=print):
        self.handler = handler   # handler(raw_request: bytes, caller: str) -> bytes
        self.name = name
        self.log = log
        self.handle = None

    def _create(self):
        import win32pipe
        import win32security
        sa = win32security.SECURITY_ATTRIBUTES()
        sa.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            PIPE_SDDL, win32security.SDDL_REVISION_1)
        return win32pipe.CreateNamedPipe(
            self.name,
            win32pipe.PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT
            | PIPE_REJECT_REMOTE_CLIENTS,
            1, BUFFER, BUFFER, 0, sa)

    def serve_forever(self) -> None:
        import pywintypes
        import win32file
        import win32pipe
        # Raises if another process already owns the name: refuse to run rather than
        # share a pipe name with an unknown server.
        self.handle = h = self._create()
        self.log(f"listening on {self.name}")
        while True:
            try:
                win32pipe.ConnectNamedPipe(h, None)
            except pywintypes.error as e:
                if e.winerror != ERROR_PIPE_CONNECTED:
                    self.log(f"connect failed: {e}")
                    continue
            try:
                raw = _read_message(h, protocol.MAX_MESSAGE)
                caller = describe_client(h)
                reply = self.handler(raw, caller)
            except protocol.ProtocolError as e:
                reply = protocol.encode(protocol.error_response(e.kind, str(e)))
            except pywintypes.error as e:
                self.log(f"client error: {e}")
                reply = None
            try:
                if reply is not None:
                    win32file.WriteFile(h, reply)
                    win32file.FlushFileBuffers(h)
            except pywintypes.error as e:
                self.log(f"write failed: {e}")
            finally:
                win32pipe.DisconnectNamedPipe(h)
