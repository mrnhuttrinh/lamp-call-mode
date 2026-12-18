"""callmode selftest: one short call on the lamp, each step checked against what the lamp
then says it is doing. For trying Call Mode on a real lamp and sending back the result."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any

import pai

from .mode import CallMode, Look
from .privacy import Privacy

TWO_FACES = {"faces": [{"id": "you", "confidence": 0.95}, {"id": "visitor", "confidence": 0.9}]}


class Report:
    def __init__(self, out: Callable[[str], None] = print) -> None:
        self.out = out
        self.failed = 0

    def check(self, ok: bool | None, what: str, detail: str = "") -> None:
        mark = {True: "PASS", False: "FAIL", None: "NOTE"}[ok]
        if ok is False:
            self.failed += 1
        self.out(f"  {mark}  {what}{f': {detail}' if detail else ''}")


def _joints() -> dict[str, float]:
    state = pai.latest("body/joint_states") or {}
    return {name: position for name, position in zip(state.get("name") or [], state.get("position") or [])}


def _moved(before: dict[str, float], after: dict[str, float], joint: str) -> float | None:
    if joint not in before or joint not in after:
        return None
    return math.degrees(after[joint] - before[joint])


def _mute() -> dict[str, Any] | None:
    try:
        return pai.latest("voice/mute")
    except pai.LampError:
        return None


def selftest(privacy: Privacy, look: Look = Look(), out: Callable[[str], None] = print,
             pause: Callable[[float], None] = time.sleep) -> int:
    """Returns the number of failed checks. Stopped part way, the call ends quietly first."""
    report = Report(out)
    steps: list[str] = []
    mode = CallMode(privacy, look, log=steps.append)
    out(f"Call Mode self-test ({'real' if privacy.real else 'simulated'} mute). Stand the lamp up and keep clear of it.")

    try:
        before = _joints()
        out("1. A call starts")
        mode.start()
        pause(3.5)
        for step in steps:
            if step.startswith(("microphone", "light")):
                report.check(None if "simulated" in step else "failed" not in step and "not shown" not in step, step)
        drawn = pai.latest("light/drawn")
        report.check(drawn == {"on": True, "colour": look.colour, "level": look.level}, "the ring shows ON AIR", f"light/drawn is {drawn}")
        during = _joints()
        pitch, yaw = _moved(before, during, "head_pitch"), _moved(before, during, "base_yaw")
        if pitch is None:
            report.check(None, "head", "no body/joint_states to read")
        else:
            report.check(abs(pitch) >= 3, "the head looks down", f"head pitch moved {pitch:+.1f} degrees")
            report.check(None, "the base turns aside", f"base yaw moved {yaw:+.1f} degrees (pai sim doesn't turn it)")
        if privacy.real:
            mute = _mute()
            report.check(bool(mute and mute.get("muted")), "the lamp says its microphone is closed", f"voice/mute is {mute}")

        out("2. Someone comes by")
        mode.visitors.heard(TWO_FACES)
        pause(mode.visitors.arrive + 0.3)
        mode.tick()
        report.check(len(mode.visits) == 1, "the visit is noted", f"{len(mode.visits)} visit(s)")
        pause(6)  # the head shake plays

        out("3. The call ends")
        line = mode.end()
    finally:
        if mode.active:  # stopped part way (Ctrl-C, kill): never leave the lamp deaf or on air
            mode.end(quiet=True)
            out("Stopped part way: the microphone is open again and the lamp lets go.")
    for step in steps:
        if step.startswith(("said", "nod")):
            report.check("spoken" in step if step.startswith("said") else False, step)
    report.check(bool(line and "came by" in line), "the line after the call", repr(line))
    pause(1)
    drawn = pai.latest("light/drawn") or {}
    on_air = bool(drawn.get("on")) and drawn.get("colour") == look.colour and drawn.get("level") == look.level
    report.check(not on_air, "the ON AIR light is gone", f"light/drawn is {drawn}")
    after = _joints()
    back = _moved(during, after, "head_pitch")
    if back is not None:
        report.check(abs(back) >= 3, "the head comes back up", f"head pitch moved {back:+.1f} degrees")
    if privacy.real:
        mute = _mute()
        report.check(not (mute or {}).get("muted"), "the microphone is open again", f"voice/mute is {mute}")

    out(f"{'All checks passed.' if not report.failed else f'{report.failed} check(s) failed.'} Send this whole output back.")
    return report.failed
