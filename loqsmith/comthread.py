# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Run every call to an object on one dedicated thread.

Why: COM objects such as the WMI connection belong to the COM apartment of the
thread that created them. pythoncom also initialises the thread that first imports
it as a single-threaded apartment, silently, and a later
CoInitializeEx(COINIT_MULTITHREADED) on that thread becomes a no-op. So a WMI
connection created by the service's watchdog thread and then used by its pipe
thread failed with RPC_E_WRONG_THREAD ("The application called an interface that
was marshalled for a different thread").

Confining all firmware access to a single thread removes apartments from the
picture entirely, and also guarantees firmware calls never overlap.

Context variables (the journal's "who asked for this" attribution) are copied into
the worker for every call, and exceptions are re-raised in the caller unchanged.
"""
import contextvars
from concurrent.futures import ThreadPoolExecutor


def com_thread_init() -> None:
    """Initialise COM on the worker thread. If importing pythoncom here already
    initialised this thread (as an STA), the call below is a no-op; either way only
    this one thread ever touches COM objects, so the apartment type doesn't matter."""
    try:
        import pythoncom
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
    except Exception:  # noqa: BLE001 - not on Windows, or already initialised
        pass


class ThreadConfined:
    """Proxy: every method call on `target` runs on one worker thread."""

    def __init__(self, target, initializer=com_thread_init, name: str = "loqsmith-firmware"):
        self._target = target
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name,
                                        initializer=initializer)

    def __getattr__(self, name):
        attr = getattr(self._target, name)
        if not callable(attr):
            return attr

        def call(*args, **kwargs):
            ctx = contextvars.copy_context()
            return self._pool.submit(ctx.run, attr, *args, **kwargs).result()

        call.__name__ = name
        return call

    def close(self) -> None:
        self._pool.shutdown(wait=True)
