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
  * Every wait on a client has a time limit. There is one pipe instance, so without it a
    program that connected and then sent nothing, or never read its answer, would keep
    every other program (and the tray app) waiting for as long as it liked.
  * Memory that Windows writes into is kept until the read has ended (see _read), so what a
    program sends can never land anywhere else in the service.
"""
import contextlib
import json
import time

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
ERROR_SEM_TIMEOUT = 121
ERROR_PIPE_BUSY = 231
ERROR_NO_DATA = 232             # connected and gone again before the server looked
ERROR_MORE_DATA = 234
ERROR_PIPE_CONNECTED = 535
ERROR_IO_PENDING = 997
BUFFER = 64 * 1024
# How long the service waits for one client. The app sends its request right after
# connecting and reads the answer at once, so both take milliseconds.
REQUEST_TIMEOUT_MS = 2000
REPLY_TIMEOUT_MS = 2000


class ServiceUnavailable(RuntimeError):
    pass


class ServiceBusy(ServiceUnavailable):
    """The service runs, but did not get to this request in time."""


class ClientTooSlow(RuntimeError):
    """A client did not send its request, or read its answer, in time."""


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
        """Connect, waiting up to timeout_ms while the service answers other programs."""
        import pywintypes
        import win32file
        import win32pipe
        deadline = time.monotonic() + self.timeout_ms / 1000
        while True:
            try:
                h = win32file.CreateFile(
                    self.name, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None,
                    win32file.OPEN_EXISTING, SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION,
                    None)
                break
            except pywintypes.error as e:
                if e.winerror == ERROR_FILE_NOT_FOUND:
                    raise ServiceUnavailable("the LOQsmith service is not running") from e
                if e.winerror != ERROR_PIPE_BUSY:
                    raise
            left = int((deadline - time.monotonic()) * 1000)
            try:
                if left <= 0:
                    raise ServiceBusy("the LOQsmith service is busy; try again")
                # Free again is not enough: another program may connect first, so try again.
                win32pipe.WaitNamedPipe(self.name, left)
            except pywintypes.error as e:
                if e.winerror != ERROR_SEM_TIMEOUT:
                    raise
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
    """Is it there? A busy service is: calling it missing would send people to install it."""
    try:
        (client or PipeClient()).call("ping")
        return True
    except ServiceBusy:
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
        self.request_timeout_ms = REQUEST_TIMEOUT_MS
        self.reply_timeout_ms = REPLY_TIMEOUT_MS

    def _create(self):
        import win32file
        import win32pipe
        import win32security
        sa = win32security.SECURITY_ATTRIBUTES()
        sa.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            PIPE_SDDL, win32security.SDDL_REVISION_1)
        return win32pipe.CreateNamedPipe(
            self.name,
            win32pipe.PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE
            | win32file.FILE_FLAG_OVERLAPPED,
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT
            | PIPE_REJECT_REMOTE_CLIENTS,
            1, BUFFER, BUFFER, 0, sa)

    # ---- I/O with a time limit ---------------------------------------------------------

    @staticmethod
    def _finish(handle, ov, timeout_ms: int) -> int:
        """Wait for one overlapped operation; bytes moved. Past the limit it is cancelled,
        and has really ended (its buffer is free again) before ClientTooSlow is raised."""
        import pywintypes
        import win32event
        import win32file
        if win32event.WaitForSingleObject(ov.hEvent, timeout_ms) != win32event.WAIT_OBJECT_0:
            win32file.CancelIo(handle)
            try:
                win32file.GetOverlappedResult(handle, ov, True)
            except pywintypes.error:
                pass                                       # normally "operation aborted"
            raise ClientTooSlow()
        return win32file.GetOverlappedResult(handle, ov, False)

    @staticmethod
    def _overlapped():
        import pywintypes
        import win32event
        ov = pywintypes.OVERLAPPED()
        ov.hEvent = win32event.CreateEvent(None, True, False, None)
        return ov

    def _connect(self, h) -> bool:
        """Wait (without limit) for a client. False if it had already left again."""
        import pywintypes
        import win32event
        import win32pipe
        ov = self._overlapped()
        try:
            if win32pipe.ConnectNamedPipe(h, ov) == ERROR_IO_PENDING:
                self._finish(h, ov, win32event.INFINITE)
        except pywintypes.error as e:
            if e.winerror == ERROR_PIPE_CONNECTED:
                return True
            # The pipe must be disconnected before the next try: without that, a client
            # gone before this call made every later call fail too, forever.
            if e.winerror != ERROR_NO_DATA:
                self.log(f"connect failed: {e}")
                time.sleep(1)                              # never spin on an unknown error
            return False
        return True

    def _read(self, h, deadline: float) -> tuple[bytes, bool]:
        """The next piece of a message, and whether more of it follows. The only place that
        reads: until the read has ended, Windows writes into the buffer, so it must not be
        given back earlier. A program could otherwise change this service's memory."""
        import pywintypes
        import win32file
        ov, buf = self._overlapped(), win32file.AllocateReadBuffer(BUFFER)
        win32file.ReadFile(h, buf, ov)
        try:
            n = self._finish(h, ov, max(0, int((deadline - time.monotonic()) * 1000)))
        except pywintypes.error as e:
            if e.winerror != ERROR_MORE_DATA:
                raise
            return bytes(buf), True                        # a full buffer, message goes on
        return bytes(buf[:n]), False

    def _read_request(self, h) -> bytes:
        deadline = time.monotonic() + self.request_timeout_ms / 1000
        chunks, total, more = [], 0, True
        while more:
            chunk, more = self._read(h, deadline)
            chunks.append(chunk)
            total += len(chunk)
            if total > protocol.MAX_MESSAGE:
                raise protocol.ProtocolError("invalid", "message too large")
        return b"".join(chunks)

    def _send_reply(self, h, reply: bytes) -> None:
        """Send the answer and wait until the client has it: disconnecting throws away
        whatever it has not read. FlushFileBuffers would wait too, but without a limit, so
        wait for the client to close its end instead, which it does right after reading.
        Anything else it sends, like the rest of a request that was too large, is dropped."""
        import pywintypes
        import win32file
        ov = self._overlapped()
        win32file.WriteFile(h, reply, ov)
        self._finish(h, ov, self.reply_timeout_ms)
        deadline = time.monotonic() + self.reply_timeout_ms / 1000
        with contextlib.suppress(pywintypes.error):        # closed: it has the answer
            while time.monotonic() < deadline:
                self._read(h, deadline)
            raise ClientTooSlow()

    # ---- serving -----------------------------------------------------------------------

    def _serve_client(self, h) -> None:
        import pywintypes
        caller = describe_client(h)
        try:
            try:
                reply = self.handler(self._read_request(h), caller)
            except protocol.ProtocolError as e:
                reply = protocol.encode(protocol.error_response(e.kind, str(e)))
        except ClientTooSlow:
            self.log(f"disconnected {caller}: it sent no complete request in time")
            return
        except pywintypes.error as e:
            self.log(f"client error: {caller}: {e}")
            return
        try:
            self._send_reply(h, reply)
        except ClientTooSlow:
            self.log(f"disconnected {caller}: it did not take its answer in time")
        except pywintypes.error as e:
            self.log(f"write failed: {caller}: {e}")

    def serve_forever(self) -> None:
        import win32pipe
        # Raises if another process already owns the name: refuse to run rather than
        # share a pipe name with an unknown server.
        self.handle = h = self._create()
        self.log(f"listening on {self.name}")
        while True:
            try:
                if self._connect(h):
                    self._serve_client(h)
            finally:
                win32pipe.DisconnectNamedPipe(h)
