"""Closing the lamp's ears for a call, and opening them after.

Two ways, one shape:

- ``SimulatedPrivacy``: for ``pai sim`` or a lamp this computer isn't paired with.
  It says what it would do, plainly marked as simulated.
- ``LamposPrivacy``: the lamp's real microphone mute, held from this computer
  through lamp-control (the ``lampos`` SDK's ``set_listening``). It needs
  ``lamp pair`` with the ``hear`` grant. The person always wins: a hand on the
  lamp's head lifts the mute, and the mute lifts by itself if this program stops.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from typing import Any, Protocol


class Privacy(Protocol):
    real: bool

    def close_ears(self) -> str: ...
    def open_ears(self) -> str: ...
    def hand_lifted(self) -> bool: ...
    def close(self) -> None: ...


class SimulatedPrivacy:
    real = False

    def close_ears(self) -> str:
        return "microphone: simulated close (pair a real lamp and add --real-mute to close it)"

    def open_ears(self) -> str:
        return "microphone: simulated open"

    def hand_lifted(self) -> bool:
        return False

    def close(self) -> None:
        pass


class RelayedPrivacy:
    """On the lamp itself (``callmode deploy``): no program on the lamp can close its
    microphone, so the relay on the Mac holds it, through ``lampos``, when it runs with
    ``--real-mute``. This only says which, from what the relay put in ``callmode/call``."""

    def __init__(self, switch: Any) -> None:
        self.switch = switch

    @property
    def real(self) -> bool:
        return self.switch.mute == "real"

    def close_ears(self) -> str:
        if self.real:
            return "microphone: closed by the relay on the Mac"
        if self.switch.mute == "simulated":
            return "microphone: simulated close (run the relay with --real-mute to close it)"
        return "microphone: simulated close (start the call with `callmode relay --real-mute` to close it)"

    def open_ears(self) -> str:
        return "microphone: opened by the relay on the Mac" if self.real else "microphone: simulated open"

    def hand_lifted(self) -> bool:
        return False  # the relay hears the lamp say so, and logs it there

    def close(self) -> None:
        pass


class LamposPrivacy:
    real = True

    def __init__(self, connect: Callable[[], Awaitable[Any]], timeout: float = 10.0) -> None:
        """``connect``: a coroutine function giving a connected ``lampos.Lamp``, such as
        ``lambda: Lamp.connect(lamp_id, host=host)``. It runs on this object's own event
        loop, in a thread of its own, so the rest of the program stays synchronous."""
        self._timeout = timeout
        self._lifted = threading.Event()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="lampos", daemon=True)
        self._thread.start()
        try:
            self._lamp = self.run(self._connect(connect))
        except BaseException:
            self._stop_loop()
            raise

    @classmethod
    def paired(cls, lamp: str | None = None, host: str | None = None) -> LamposPrivacy:
        try:
            from lampos import Lamp
        except ImportError as missing:
            raise RuntimeError("--real-mute needs the lampos SDK: see 'On a real lamp' in the README") from missing
        try:
            return cls(lambda: Lamp.connect(lamp, host=host))
        except Exception as error:  # not paired, not reachable, no answer in time
            why = str(error) or type(error).__name__
            raise RuntimeError(f"--real-mute: the paired lamp can't be reached ({why}); "
                               "see 'On a real lamp' in the README (`lamp pair`)") from error

    async def _connect(self, connect: Callable[[], Awaitable[Any]]) -> Any:
        lamp = await connect()
        lamp.on("done", self._done)
        return lamp

    def run(self, coroutine: Awaitable[Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(self._timeout)

    def _done(self, event: dict[str, Any]) -> None:
        # The lamp tells this computer, with a cut-short done, that the person lifted its mute.
        if isinstance(event, dict) and event.get("how") == "cut_short" and "hand" in str(event.get("why", "")):
            self._lifted.set()

    def close_ears(self) -> str:
        self._lifted.clear()
        answer = self.run(self._lamp.set_listening(False))
        return f"microphone: closed ({answer.get('mute', answer)})"

    def open_ears(self) -> str:
        answer = self.run(self._lamp.set_listening(True))
        return f"microphone: open ({answer.get('mute', answer)})"

    def hand_lifted(self) -> bool:
        return self._lifted.is_set()

    def close(self) -> None:
        try:
            self.run(self._lamp.close())
        finally:
            self._stop_loop()

    def _stop_loop(self) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=2)
