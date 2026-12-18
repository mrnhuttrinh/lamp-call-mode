"""Call Mode itself: what the lamp does as a call starts, while it goes on, and as it ends."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pai

from .privacy import Privacy

SOURCE = "skill:call-mode"
STATE_TOPIC = "callmode/state"


@dataclass(frozen=True)
class Look:
    """How the lamp shows a call: where it turns its face (-1 the far left of what its
    camera sees, 1 the far right) and the ON AIR light the people around you see."""

    toward: float = -0.8
    colour: str = "red"
    level: int = 2


@dataclass(frozen=True)
class Visit:
    at: datetime


def summary(seconds: float, visits: list[Visit]) -> str | None:
    """The one line the lamp says after a call, or None when there is nothing worth saying."""
    parts = []
    minutes = round(seconds / 60)
    if minutes >= 1:
        parts.append(f"That call took {minutes} minute{'s' if minutes != 1 else ''}.")
    if visits:
        times = list(dict.fromkeys(_clock(visit.at) for visit in visits))  # each minute said once
        at = times[0] if len(times) == 1 else f"{', '.join(times[:-1])} and {times[-1]}"
        if len(visits) == 1:
            parts.append(f"Someone came by at {at}.")
        else:
            parts.append(f"Someone came by {len(visits)} times, at {at}.")
    if not parts:
        return None
    return " ".join(["Welcome back.", *parts])


def _clock(at: datetime) -> str:
    return f"{at.hour % 12 or 12}:{at.minute:02d} {'pm' if at.hour >= 12 else 'am'}"


class Pose:
    """Keeps the lamp looking down at the desk and turned away. The body holds its
    reading pose only while it is asked again within 1.5 s, so a thread asks every
    half second; when the asking stops, the body comes back by itself. While it reads,
    the lamp's eyes don't lift its head to your face."""

    def __init__(self, toward: float, every: float = 0.5, log: Callable[[str], None] = print) -> None:
        self.request = {"mood": "reading", "level": 0, "toward": toward}
        self.every, self.log = every, log
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._hold, name="call-mode pose", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def _hold(self) -> None:
        complained = False
        while not self._stop.is_set():
            try:
                pai.call("body/mood", self.request, timeout=2)
                complained = False
            except pai.LampError as error:
                if not complained:  # once, not twice a second
                    self.log(f"pose: the body didn't take it ({error}); trying again")
                    complained = True
            self._stop.wait(self.every)


class Visitors:
    """Someone at your desk while you're on a call: two or more faces in the lamp's view
    for ``arrive`` seconds is one visit, over once fewer than two have been seen for
    ``leave`` seconds. Only the time is kept: no picture, no face, no name."""

    def __init__(self, arrive: float = 1.5, leave: float = 10.0, confidence: float = 0.5) -> None:
        self.arrive, self.leave, self.confidence = arrive, leave, confidence
        self._lock = threading.Lock()
        self._faces = 0
        self._crowd_since: float | None = None
        self._alone_since: float | None = None
        self._visiting = False

    def heard(self, message: Any, now: float | None = None) -> None:
        """``humans/faces/tracked``, as the lamp's eyes say it."""
        faces = message.get("faces") if isinstance(message, dict) else None
        count = sum(1 for face in faces or [] if isinstance(face, dict) and face.get("confidence", 1) >= self.confidence)
        now = time.monotonic() if now is None else now
        with self._lock:
            self._faces = count
            if count >= 2:
                self._alone_since = None
                if self._crowd_since is None:
                    self._crowd_since = now
            else:
                self._crowd_since = None
                if self._alone_since is None:
                    self._alone_since = now

    def reset(self) -> None:
        with self._lock:
            self._faces, self._crowd_since, self._alone_since, self._visiting = 0, None, None, False

    def arrived(self, now: float) -> bool:
        """True once, as a visit begins."""
        with self._lock:
            if self._visiting:
                if self._alone_since is not None and now - self._alone_since >= self.leave:
                    self._visiting = False
                return False
            if self._crowd_since is not None and now - self._crowd_since >= self.arrive:
                self._visiting = True
                return True
            return False


class CallMode:
    def __init__(
        self,
        privacy: Privacy,
        look: Look = Look(),
        *,
        log: Callable[[str], None] = print,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.privacy, self.look, self.log = privacy, look, log
        self.clock, self.wall = clock, wall
        self.pose = Pose(look.toward, log=log)
        self.visitors = Visitors()
        self.visits: list[Visit] = []
        self.active = False
        self._began = 0.0
        self._glow: Any = None
        self._told_lift = False
        self._lock = threading.Lock()  # the show, between this and a head shake's thread
        self._showing = False
        self._flash: Any = None

    def start(self) -> None:
        """A call began: ears first, then the show."""
        self.active, self._began, self.visits, self._told_lift = True, self.clock(), [], False
        with self._lock:
            self._showing, self._flash = True, None
        self.visitors.reset()
        self.log("call started")
        self.log(self._safely(self.privacy.close_ears, "microphone"))
        self._on_air()
        self.pose.start()
        self.log("pose: looking down and away")
        self._say_state()

    def shown_again(self) -> None:
        """The lamp is back after its connection was lost: a call still on shows ON AIR
        again (the old light went with the connection). The pose comes back by itself: it
        is asked for every half second."""
        if self.active:
            self._on_air()
        self._say_state()

    def tick(self) -> None:
        """While the call goes on, a few times a second."""
        now = self.clock()
        if self.visitors.arrived(now):
            visit = Visit(self.wall())
            self.visits.append(visit)
            self.log(f"visitor: someone came by at {_clock(visit.at)}")
            threading.Thread(target=self._shush, name="call-mode shush", daemon=True).start()
        if not self._told_lift and self.privacy.hand_lifted():
            self._told_lift = True
            self.log("microphone: you lifted the mute with a hand on the lamp's head; it stays open for this call")

    def end(self, *, quiet: bool = False) -> str | None:
        """The call is over: the show ends, the ears open, and, unless ``quiet``, the lamp
        turns back with a nod and one line. Returns that line."""
        seconds = self.clock() - self._began
        with self._lock:  # a head shake still on its way now sees the call is over
            self._showing, flash, self._flash = False, self._flash, None
        self.pose.stop()
        for glow in (self._glow, flash):  # the ON AIR, and a brighter one for a visitor
            if glow is not None:
                try:
                    glow.release()
                except pai.LampError:
                    pass  # the ring lets a light go by itself soon after
        self._glow = None
        self.log(self._safely(self.privacy.open_ears, "microphone"))
        self.active = False
        self._say_state()
        self.log(f"call ended after {seconds:.0f} s")
        if quiet:
            return None
        try:
            pai.gesture("nod", priority="skill", source=SOURCE)
        except pai.LampError as error:
            self.log(f"nod: dropped ({error})")
        line = summary(seconds, self.visits)
        if line:
            try:
                said = pai.say(line)
                self.log(f"said: {line!r} ({said.get('outcome')})")
            except pai.LampError as error:  # a line not said mustn't end the watching
                self.log(f"said: nothing ({error}); it was {line!r}")
        return line

    def _shush(self) -> None:
        """Silent, so nothing reaches the call: a small shake of the head and a brighter
        ON AIR for a few seconds, then back as it was. Nothing once the call is over: the
        brighter light is given back with the ON AIR, or at once if it comes after."""
        try:
            flash = pai.light(self.look.colour, min(5, self.look.level + 2), seconds=4, priority="skill", wait=False)
            with self._lock:
                late = not self._showing
                if not late:
                    self._flash = flash
            if late:
                flash.release()
                return
            pai.gesture("headshake", wait=False, priority="skill", source=SOURCE)
        except pai.LampError as error:
            self.log(f"visitor: the lamp couldn't show it ({error})")

    def _on_air(self) -> None:
        try:
            self._glow = pai.light(self.look.colour, self.look.level, priority="skill", wait=False)
            self.log(f"light: ON AIR, {self.look.colour} at {self.look.level}")
        except pai.LampError as error:
            self.log(f"light: not shown ({error})")

    def _say_state(self) -> None:
        try:
            pai.publish(STATE_TOPIC, {"in_call": self.active, "real_mute": self.privacy.real}, latest=True)
        except pai.LampError:
            pass

    def _safely(self, step: Callable[[], str], what: str) -> str:
        try:
            return step()
        except Exception as error:  # a lamp that can't be reached mustn't stop the rest
            return f"{what}: failed ({error})"
