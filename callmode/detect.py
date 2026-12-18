"""Is the person on a call? A reading from the Mac, a switch anyone can flip, and a
filter that turns a noisy reading into a steady one."""

from __future__ import annotations

import ctypes
import struct
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pai


def _fourcc(code: str) -> int:
    return struct.unpack(">I", code.encode("ascii"))[0]


class _Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


_SYSTEM_OBJECT = 1
_GLOBAL, _INPUT = _fourcc("glob"), _fourcc("inpt")
_DEVICES, _STREAMS, _RUNNING_SOMEWHERE, _NAME = _fourcc("dev#"), _fourcc("stm#"), _fourcc("gone"), _fourcc("lnam")
_UTF8 = 0x08000100


@dataclass(frozen=True)
class InputDevice:
    id: int
    name: str
    in_use: bool


class MicInUse:
    """Whether any microphone on this Mac is open in any app, from CoreAudio's
    "device is running somewhere". Zoom, Meet, Teams, FaceTime and a phone call
    taken on the Mac all open one. It reads only that on/off state, never sound."""

    def __init__(self) -> None:
        if sys.platform != "darwin":
            raise RuntimeError("microphone detection needs macOS: use --detect manual")
        self._audio = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        self._cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        address = ctypes.POINTER(_Address)
        size = ctypes.POINTER(ctypes.c_uint32)
        self._audio.AudioObjectGetPropertyDataSize.argtypes = [ctypes.c_uint32, address, ctypes.c_uint32, ctypes.c_void_p, size]
        self._audio.AudioObjectGetPropertyData.argtypes = [ctypes.c_uint32, address, ctypes.c_uint32, ctypes.c_void_p, size, ctypes.c_void_p]
        self._cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        self._cf.CFRelease.argtypes = [ctypes.c_void_p]

    def __call__(self) -> bool:
        return any(device.in_use for device in self.devices())

    def devices(self) -> list[InputDevice]:
        """Every device that can record, and whether an app has it open now."""
        count = self._size(_SYSTEM_OBJECT, _DEVICES, _GLOBAL) // 4
        ids = (ctypes.c_uint32 * count)()
        self._get(_SYSTEM_OBJECT, _DEVICES, _GLOBAL, ids, count * 4)
        found = []
        for device in ids:
            if self._size(device, _STREAMS, _INPUT) == 0:
                continue  # speakers only
            running = ctypes.c_uint32(0)
            self._get(device, _RUNNING_SOMEWHERE, _GLOBAL, ctypes.byref(running), 4)
            found.append(InputDevice(int(device), self._name(device), bool(running.value)))
        return found

    def _size(self, obj: int, selector: int, scope: int) -> int:
        size = ctypes.c_uint32(0)
        status = self._audio.AudioObjectGetPropertyDataSize(obj, ctypes.byref(_Address(selector, scope, 0)), 0, None, ctypes.byref(size))
        return size.value if status == 0 else 0

    def _get(self, obj: int, selector: int, scope: int, out: Any, size: int) -> bool:
        have = ctypes.c_uint32(size)
        return self._audio.AudioObjectGetPropertyData(obj, ctypes.byref(_Address(selector, scope, 0)), 0, None, ctypes.byref(have), out) == 0

    def _name(self, device: int) -> str:
        ref = ctypes.c_void_p()
        if not self._get(device, _NAME, _GLOBAL, ctypes.byref(ref), ctypes.sizeof(ctypes.c_void_p)) or not ref.value:
            return f"device {device}"
        buffer = ctypes.create_string_buffer(256)
        self._cf.CFStringGetCString(ref, buffer, len(buffer), _UTF8)
        self._cf.CFRelease(ref)
        return buffer.value.decode("utf-8", "replace")


class Steady:
    """A reading must hold ``on_after`` seconds to count as a call and ``off_after``
    seconds to count as over, so a notification sound or a dictation blip doesn't
    start Call Mode, and a moment's silence doesn't end it."""

    def __init__(self, on_after: float = 2.0, off_after: float = 5.0) -> None:
        self.on_after, self.off_after = on_after, off_after
        self.state = False
        self._since: float | None = None  # when the reading first disagreed with the state

    def update(self, reading: bool, now: float) -> bool:
        if reading == self.state:
            self._since = None
        else:
            if self._since is None:
                self._since = now
            if now - self._since >= (self.on_after if reading else self.off_after):
                self.state, self._since = reading, None
        return self.state


class CallSwitch:
    """The lamp-bus topic ``callmode/call``: ``{"in_call": true}`` starts a call by hand
    and ``false`` ends it. Flip it with ``pai pub``, the Enter key, or any program,
    such as a phone automation that knows a call began.

    ``callmode relay`` on a Mac says it again every few seconds with ``hold_s``: a call
    it said is on lapses if nothing more is heard for that long (the Mac slept, the relay
    was killed), so the lamp is never left showing ON AIR for a call that ended unseen.
    It also says ``mute``: ``"real"`` when it holds the lamp's microphone closed itself."""

    TOPIC = "callmode/call"

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._on = False
        self._until: float | None = None  # a held call lapses then, unless said again
        self._lock = threading.Lock()
        self.clock = clock
        self.mute: str | None = None  # the relay's word on the microphone, if a relay drives this
        self.utc_offset: int | None = None  # the relay's clock, minutes from UTC: the times said are the Mac's
        self.lapsed = False  # set once as a held call lapses, for the log
        self.held: float | None = None  # how long the last held call was held for

    @property
    def on(self) -> bool:
        with self._lock:
            if self._on and self._until is not None and self.clock() >= self._until:
                self._on, self._until, self.lapsed = False, None, True
            return self._on

    def set(self, on: bool, hold: float | None = None) -> None:
        with self._lock:
            self._on = on
            self._until = self.clock() + hold if on and hold else None
            if on and hold:
                self.held = hold

    def toggle(self) -> bool:
        with self._lock:
            self._on, self._until = not self._on, None
            return self._on

    def attach(self) -> None:
        """Listen on the open lamp. The topic is put on the bus first: a listener to a
        topic nobody has published yet is not told of later messages. Then its listener
        waits, a few seconds at most, for the bridge to list it, instead of warning that
        it isn't there yet and guessing at ``callmode/state``."""
        pai.publish(self.TOPIC, {"hello": "callmode"})
        pai.flush()
        pai.subscribe(self.TOPIC, self.heard, timeout=5)

    def heard(self, message: Any) -> None:
        if not isinstance(message, dict) or not isinstance(message.get("in_call"), bool):
            return
        hold = message.get("hold_s")
        hold = float(hold) if isinstance(hold, (int, float)) and not isinstance(hold, bool) and 0 < hold <= 3600 else None
        mute = message.get("mute")
        self.mute = mute if mute in ("real", "simulated") else None
        offset = message.get("utc_offset_min")
        if isinstance(offset, int) and not isinstance(offset, bool) and -24 * 60 < offset < 24 * 60:
            self.utc_offset = offset
        self.set(message["in_call"], hold)
