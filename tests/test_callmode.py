import _thread
import logging
import os
import signal
import socket
import sys
import threading
import time
import types
from datetime import datetime

import pai
import pytest
from pai.testing import FakeBody, FakeRing, lamp_bridge

from callmode import __version__, cli
from callmode.cli import main
from callmode.detect import CallSwitch, InputDevice, MicInUse, Steady
from callmode.mode import CallMode, Look, Visit, Visitors, away_from, summary
from callmode.privacy import LamposPrivacy, RelayedPrivacy, SimulatedPrivacy
from callmode.selftest import selftest

TWO_FACES = {"faces": [{"id": "a", "confidence": 0.9}, {"id": "b", "confidence": 0.8}]}
ONE_FACE = {"faces": [{"id": "a", "confidence": 0.9}]}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class RecordingPrivacy(SimulatedPrivacy):
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def close_ears(self) -> str:
        self.events.append("ears closed")
        return "microphone: closed"

    def open_ears(self) -> str:
        self.events.append("ears open")
        return "microphone: open"


def wait_until(ready, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while not ready():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def bridge():
    fake = lamp_bridge(fast=True)
    FakeBody(fake)
    FakeRing(fake)
    fake.add_topic("humans/faces/tracked", "lamp_msgs/Faces", kind="latest")
    try:
        with pai.connect(f"127.0.0.1:{fake.port}"):
            yield fake
    finally:
        fake.close()


def calls(bridge, service: str) -> list:
    return [request for name, request in list(bridge.calls) if name == service]


def reading_asks(bridge) -> list:
    return [r for r in calls(bridge, "body/mood") if r.get("mood") == "reading"]


# The command and the Mac


def test_the_command_says_its_version(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--version"])
    assert stop.value.code == 0
    assert capsys.readouterr().out.strip() == f"callmode {__version__}"


@pytest.fixture
def sigterm():
    """`callmode run` and `selftest` take SIGTERM over; give it back after."""
    before = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, before)


def test_no_lamp_is_said_in_one_line_not_a_traceback(monkeypatch, capsys, sigterm):
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        port = spare.getsockname()[1]
    monkeypatch.setenv("ROBOT", f"127.0.0.1:{port}")  # nothing listens there now
    for command in (["run", "--detect", "manual"], ["selftest"]):
        with pytest.raises(SystemExit) as stop:
            main(command)
        assert stop.value.code == 1
        said = capsys.readouterr().err.strip().splitlines()
        assert len(said) == 1 and said[0].startswith("callmode: could not connect to the robot's bridge"), said


def test_a_real_mute_that_cannot_be_held_is_said_in_one_line(monkeypatch, capsys, sigterm):
    class Lamp:  # lampos, on a computer not paired with any lamp
        @staticmethod
        async def connect(lamp=None, *, host=None):
            raise RuntimeError("no pairing here for that lamp: run `lamp pair` first")

    monkeypatch.setitem(sys.modules, "lampos", types.SimpleNamespace(Lamp=Lamp))
    with pytest.raises(SystemExit) as stop:
        main(["run", "--detect", "manual", "--real-mute"])
    assert stop.value.code == 1
    said = capsys.readouterr().err.strip().splitlines()
    assert len(said) == 1 and said[0].startswith("callmode: --real-mute:") and "lamp pair" in said[0], said


@pytest.mark.skipif(sys.platform != "darwin", reason="CoreAudio is macOS's")
def test_the_macs_microphones_can_be_read():
    microphones = MicInUse()
    devices = microphones.devices()  # a Mac with none gives an empty list, not an error
    assert all(isinstance(device.name, str) and isinstance(device.in_use, bool) for device in devices)
    assert microphones() == any(device.in_use for device in devices)


# The steady reading


def test_a_reading_counts_only_once_it_has_held():
    steady = Steady(on_after=2, off_after=5)
    assert steady.update(True, 0) is False
    assert steady.update(True, 1.9) is False
    assert steady.update(True, 2.0) is True
    assert steady.update(False, 3) is True  # a moment's silence
    assert steady.update(True, 4) is True  # ...and it's back: the clock starts again
    assert steady.update(False, 5) is True
    assert steady.update(False, 9.9) is True
    assert steady.update(False, 10) is False


def test_the_switch_hears_only_its_own_messages():
    switch = CallSwitch()
    switch.heard({"hello": "callmode"})
    assert switch.on is False
    switch.heard({"in_call": True})
    assert switch.on is True
    switch.heard({"in_call": "yes"})
    assert switch.on is True
    assert switch.toggle() is False


def test_the_switch_listens_without_a_false_alarm(bridge, caplog):
    pai.publish("callmode/state", {"in_call": False, "real_mute": False}, latest=True)  # kept from a run before
    pai.flush()
    wait_until(lambda: "callmode/state" in {t["topic"] for t in pai.topics()})
    switch = CallSwitch()
    with caplog.at_level(logging.WARNING):
        switch.attach()
    assert [r.getMessage() for r in caplog.records if "did you mean" in r.getMessage()] == []
    other = pai.connect(f"127.0.0.1:{bridge.port}")  # another program, such as `pai pub`
    try:
        other.publish(CallSwitch.TOPIC, {"in_call": True})
        other.flush()
        wait_until(lambda: switch.on)
    finally:
        other.close()


def test_a_call_the_relay_said_lapses_when_it_goes_quiet():
    clock = Clock()
    switch = CallSwitch(clock=clock)
    switch.heard({"in_call": True, "hold_s": 20, "mute": "real", "utc_offset_min": 420, "from": "relay"})
    assert switch.on and switch.mute == "real" and switch.utc_offset == 420
    clock.now += 19
    switch.heard({"in_call": True, "hold_s": 20, "mute": "real"})  # said again: held 20 s more
    clock.now += 19
    assert switch.on and not switch.lapsed
    clock.now += 1
    assert switch.on is False and switch.lapsed  # the Mac slept, or the relay was killed
    switch.heard({"in_call": True})  # by hand, with no hold: on until said off
    clock.now += 3600
    assert switch.on
    switch.heard({"in_call": True, "hold_s": -5})  # a hold that makes no sense is no hold
    clock.now += 3600
    assert switch.on


def test_on_the_lamp_the_mute_is_said_as_the_relay_holds_it():
    switch = CallSwitch()
    privacy = RelayedPrivacy(switch)
    assert privacy.real is False and "simulated" in privacy.close_ears()
    switch.heard({"in_call": True, "mute": "real"})
    assert privacy.real is True
    assert privacy.close_ears() == "microphone: closed by the relay on the Mac"
    assert privacy.open_ears() == "microphone: opened by the relay on the Mac"
    switch.heard({"in_call": True, "mute": "simulated"})
    assert privacy.close_ears().startswith("microphone: simulated close (run the relay with --real-mute")


# Where it turns


def face(left: float, right: float, confidence: float = 0.9) -> dict:
    return {"id": "you", "xmin": left, "xmax": right, "ymin": 0.2, "ymax": 0.6, "confidence": confidence}


def test_it_turns_away_from_the_side_your_face_is_on(bridge):
    assert away_from(0.5) == -0.8 and away_from(-0.5) == 0.8
    assert away_from(None) == -0.8 and away_from(0.05) == -0.8  # none, or in the middle: either side
    for faces, toward, why in (
        ([face(0.6, 0.9)], -0.8, "away from your face on the right"),
        ([face(0.1, 0.4)], 0.8, "away from your face on the left"),
        ([face(0.1, 0.2), face(0.55, 0.95)], -0.8, "away from your face on the right"),  # the nearest is you
        ([], -0.8, "no face to turn from"),
    ):
        events: list[str] = []
        clock = Clock()
        mode = CallMode(RecordingPrivacy([]), Look(), log=events.append, clock=clock)
        mode.visitors.heard({"faces": faces}, now=clock())
        clock.now += 5
        mode.start()
        try:
            wait_until(lambda: len(reading_asks(bridge)) >= 1)
            assert reading_asks(bridge)[-1]["toward"] == toward
            assert any(event.startswith("pose: head down") and event.endswith(why) for event in events), events
        finally:
            mode.end(quiet=True)
        time.sleep(0.05)
        bridge.calls.clear()


def test_a_face_seen_long_ago_or_a_place_given_wins_no_turn(bridge):
    clock = Clock()
    mode = CallMode(RecordingPrivacy([]), Look(), log=[].append, clock=clock)
    mode.visitors.heard({"faces": [face(0.1, 0.4)]}, now=clock())
    clock.now += 60  # long gone: where you sat then says nothing now
    mode.start()
    wait_until(lambda: len(reading_asks(bridge)) >= 1)
    assert reading_asks(bridge)[-1]["toward"] == -0.8
    mode.end(quiet=True)
    bridge.calls.clear()
    fixed = CallMode(RecordingPrivacy([]), Look(toward=0.3), log=[].append, clock=clock)
    fixed.visitors.heard({"faces": [face(0.6, 0.9)]}, now=clock())
    fixed.start()
    wait_until(lambda: len(reading_asks(bridge)) >= 1)
    assert reading_asks(bridge)[-1]["toward"] == 0.3
    fixed.end(quiet=True)


# What the lamp says after


def test_a_short_quiet_call_needs_no_words():
    assert summary(20, []) is None


def test_the_line_after_a_call():
    assert summary(65, []) == "Welcome back. That call took 1 minute."
    assert summary(30, [Visit(datetime(2026, 12, 17, 15, 10))]) == "Welcome back. Someone came by at 3:10 pm."
    two = [Visit(datetime(2026, 12, 17, 9, 5)), Visit(datetime(2026, 12, 17, 12, 30))]
    assert summary(23 * 60, two) == "Welcome back. That call took 23 minutes. Someone came by 2 times, at 9:05 am and 12:30 pm."


def test_visits_in_the_same_minute_are_one_time_said():
    same = [Visit(datetime(2026, 12, 17, 11, 19, 5)), Visit(datetime(2026, 12, 17, 11, 19, 50))]
    assert summary(30, same) == "Welcome back. Someone came by 2 times, at 11:19 am."
    three = [*same, Visit(datetime(2026, 12, 17, 11, 30))]
    assert summary(30, three) == "Welcome back. Someone came by 3 times, at 11:19 am and 11:30 am."


# Visitors


def test_one_visit_per_arrival():
    visitors = Visitors(arrive=1.5, leave=10)
    visitors.heard(ONE_FACE, now=0)
    assert visitors.arrived(1) is False
    visitors.heard(TWO_FACES, now=2)
    assert visitors.arrived(3.4) is False
    assert visitors.arrived(3.5) is True
    assert visitors.arrived(4) is False  # the same visit
    visitors.heard(ONE_FACE, now=5)
    assert visitors.arrived(14) is False
    assert visitors.arrived(15) is False  # gone ten seconds: the visit is over
    visitors.heard(TWO_FACES, now=20)
    assert visitors.arrived(21.5) is True  # a second visit


def test_an_unsure_face_is_not_a_visitor():
    visitors = Visitors(arrive=0)
    visitors.heard({"faces": [{"id": "a", "confidence": 0.9}, {"id": "b", "confidence": 0.2}]}, now=0)
    assert visitors.arrived(1) is False


# A whole call, on a fake lamp


def test_a_call_closes_the_ears_before_anything_shows(bridge):
    events: list[str] = []
    clock = Clock()
    mode = CallMode(RecordingPrivacy(events), Look(toward=-0.8, colour="red", level=2), log=events.append, clock=clock)
    mode.start()
    try:
        assert events.index("ears closed") < events.index("light: ON AIR, red at 2")
        wait_until(lambda: len(reading_asks(bridge)) >= 2)  # said again, so the body keeps it
        assert reading_asks(bridge)[0] == {"mood": "reading", "level": 0, "toward": -0.8}
        wait_until(lambda: pai.latest("light/drawn") == {"on": True, "colour": "red", "level": 2})
        assert pai.latest("callmode/state") == {"in_call": True, "real_mute": False}
    finally:
        clock.now += 65
        line = mode.end()
    assert line == "Welcome back. That call took 1 minute."
    assert events.index("ears open") < events.index(f"said: {line!r} (spoken)")
    assert {"gesture": "nod", "priority": "skill", "source": "skill:call-mode"} in calls(bridge, "body/mood")
    assert calls(bridge, "voice/say")[-1]["text"] == line
    asked = len(reading_asks(bridge))
    time.sleep(0.7)
    assert len(reading_asks(bridge)) == asked  # the pose is let go
    wait_until(lambda: pai.latest("callmode/state") == {"in_call": False, "real_mute": False})


def test_a_visitor_is_shushed_silently_and_told_after(bridge):
    events: list[str] = []
    clock = Clock()
    mode = CallMode(RecordingPrivacy(events), log=events.append, clock=clock,
                    wall=lambda: datetime(2026, 12, 17, 15, 10))
    mode.start()
    mode.visitors.heard(TWO_FACES, now=clock())
    clock.now += 2
    mode.tick()
    assert [visit.at for visit in mode.visits] == [datetime(2026, 12, 17, 15, 10)]
    wait_until(lambda: any(r.get("gesture") == "headshake" for r in calls(bridge, "body/mood")))
    assert calls(bridge, "voice/say") == []  # nothing said during the call
    clock.now += 10
    assert mode.end() == "Welcome back. Someone came by at 3:10 pm."


def red(light) -> bool:
    return isinstance(light, dict) and light.get("colour") == "red"


def test_a_visitor_as_the_call_ends_leaves_no_on_air_after_it(bridge):
    events: list[str] = []
    clock = Clock()
    mode = CallMode(RecordingPrivacy(events), log=events.append, clock=clock)
    mode.start()
    mode.visitors.heard(TWO_FACES, now=clock())
    clock.now += 2
    mode.tick()  # the brighter ON AIR, for 4 s
    wait_until(lambda: any(r.get("gesture") == "headshake" for r in calls(bridge, "body/mood")))
    mode.end()  # ...but the call ends now
    wait_until(lambda: not red(pai.latest("light/drawn")))


def test_a_head_shake_on_its_way_as_the_call_ends_is_not_shown(bridge):
    mode = CallMode(RecordingPrivacy([]), log=[].append, clock=Clock())
    mode.start()
    mode.end(quiet=True)
    mode._shush()  # its thread, a moment late
    time.sleep(0.2)
    assert not red(pai.latest("light/drawn"))
    assert not any(r.get("gesture") == "headshake" for r in calls(bridge, "body/mood"))


def test_a_line_the_lamp_cannot_say_does_not_stop_call_mode(bridge):
    events: list[str] = []
    clock = Clock()
    mode = CallMode(RecordingPrivacy(events), log=events.append, clock=clock)
    mode.start()
    bridge.remove_service("voice/say")
    clock.now += 120
    assert mode.end() == "Welcome back. That call took 2 minutes."
    assert any(event.startswith("said: nothing") for event in events)
    assert mode.active is False


def test_a_self_test_stopped_part_way_opens_the_ears_and_lets_go(bridge):
    events: list[str] = []

    def ctrl_c(seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        selftest(RecordingPrivacy(events), out=[].append, pause=ctrl_c)
    assert events == ["ears closed", "ears open"]
    wait_until(lambda: pai.latest("callmode/state") == {"in_call": False, "real_mute": False})
    wait_until(lambda: not red(pai.latest("light/drawn")))


def test_stopping_mid_call_opens_the_ears_and_says_nothing(bridge):
    events: list[str] = []
    mode = CallMode(RecordingPrivacy(events), log=events.append, clock=Clock())
    mode.start()
    assert mode.end(quiet=True) is None
    assert events.count("ears open") == 1
    assert calls(bridge, "voice/say") == []
    assert mode.active is False


def test_call_mode_comes_back_when_the_lamp_does(monkeypatch, sigterm):
    """The lamp's bridge goes away mid-call (a restart, Wi-Fi) and comes back: Call Mode
    connects again, shows the call again and hears the switch again."""
    fake = lamp_bridge(fast=True)
    FakeBody(fake)
    FakeRing(fake)
    fake.add_topic("humans/faces/tracked", "lamp_msgs/Faces", kind="latest")
    lines: list[str] = []
    monkeypatch.setattr(cli, "log", lines.append)
    monkeypatch.setattr(cli, "AGAIN_EVERY", 0.2)
    monkeypatch.setenv("ROBOT", f"127.0.0.1:{fake.port}")
    args = cli.argparse.Namespace(detect="manual", keys=False, real_mute=False, lamp=None, host=None,
                                  toward=-0.8, colour="red", level=2, on_after=2.0, off_after=5.0)
    went_wrong: list[str] = []

    def flip(on: bool) -> None:  # another program, such as `pai pub callmode/call`
        other = pai.client.connect("127.0.0.1", fake.port)
        try:
            other.publish(CallSwitch.TOPIC, {"in_call": on})
            other.flush()
        finally:
            other.close()

    def room() -> None:
        try:
            wait_until(lambda: any(line.startswith("watching for calls") for line in lines))
            flip(True)
            wait_until(lambda: "call started" in lines)
            fake.drop_clients()
            wait_until(lambda: "lamp: back" in lines, timeout=5)
            flip(False)
            wait_until(lambda: any(line.startswith("call ended") for line in lines))
        except Exception as error:
            went_wrong.append(repr(error))
        finally:
            _thread.interrupt_main()  # Ctrl-C

    threading.Thread(target=room, daemon=True).start()
    try:
        with pytest.raises(KeyboardInterrupt):
            cli.watch(args)
    finally:
        fake.close()
    assert went_wrong == [], lines
    assert lines.count("light: ON AIR, red at 2") == 2  # shown again once the lamp was back
    assert lines.index("lamp: back") < next(i for i, line in enumerate(lines) if line.startswith("call ended"))


# The real mute, on lampos' fake lamp


def test_the_real_mute_holds_lifts_and_hears_a_hand():
    lampos_testing = pytest.importorskip("lampos.testing")
    fakes = []

    async def connect():
        fake = lampos_testing.FakeLamp(grants=("hear",))
        await fake.__aenter__()
        fakes.append(fake)
        return await fake.connect()

    privacy = LamposPrivacy(connect)
    try:
        assert privacy.close_ears() == "microphone: closed (held)"
        assert fakes[0].asked("listen.set") == [{"on": False}]
        assert privacy.hand_lifted() is False
        privacy.run(fakes[0].hand_on_head())
        wait_until(privacy.hand_lifted)
        assert privacy.open_ears() == "microphone: open (nothing_held)"
    finally:
        privacy.run(fakes[0].__aexit__(None, None, None))
        privacy.close()


# Call Mode on the lamp itself, and the relay on the Mac


def run_until_stopped(command, args, room) -> list[str]:
    """Run a watching command (it loops until Ctrl-C) with ``room`` acting in a thread."""
    went_wrong: list[str] = []

    def act() -> None:
        try:
            room()
        except Exception as error:
            went_wrong.append(repr(error))
        finally:
            _thread.interrupt_main()  # Ctrl-C

    threading.Thread(target=act, daemon=True).start()
    with pytest.raises(KeyboardInterrupt):
        command(args)
    return went_wrong


class Microphone:
    """This Mac's microphones, as the test says they are."""

    open = False

    def __init__(self) -> None:
        pass

    def devices(self) -> list:
        return [InputDevice(1, "Test mic", Microphone.open)]

    def __call__(self) -> bool:
        return Microphone.open


def test_the_relay_tells_the_lamp_of_each_call_and_lets_go(monkeypatch, sigterm):
    fake = lamp_bridge(fast=True)
    lines: list[str] = []
    monkeypatch.setattr(cli, "log", lines.append)
    monkeypatch.setattr(cli, "MicInUse", Microphone)
    monkeypatch.setattr(cli, "SAY_EVERY", 0.2)
    monkeypatch.setattr(cli, "CHECK_AFTER", 0.3)
    monkeypatch.setenv("ROBOT", f"127.0.0.1:{fake.port}")
    Microphone.open = False
    args = cli.parser().parse_args(["relay", "--detect", "mic", "--on-after", "0", "--off-after", "0"])

    def said() -> list[dict]:
        return [payload for topic, payload in list(fake.published) if topic == CallSwitch.TOPIC]

    def room() -> None:
        wait_until(lambda: any(line.startswith("relaying calls") for line in lines))
        Microphone.open = True
        wait_until(lambda: "call started" in lines)
        wait_until(lambda: sum(1 for m in said() if m["in_call"]) >= 3)  # said, and said again
        wait_until(lambda: any(line.startswith("lamp: no Call Mode there") for line in lines))
        Microphone.open = False
        wait_until(lambda: "call ended" in lines)
        wait_until(lambda: said()[-1]["in_call"] is False)

    try:
        went_wrong = run_until_stopped(cli.relay, args, room)
    finally:
        fake.close()
    assert went_wrong == [], lines
    on = next(m for m in said() if m["in_call"])
    assert on["hold_s"] == cli.HOLD and on["mute"] == "simulated" and on["from"] == "relay"
    assert isinstance(on["utc_offset_min"], int)
    assert lines.index("microphone: simulated close (pair a real lamp and add --real-mute to close it)") > lines.index("call started")
    assert said()[-1]["in_call"] is False  # and at the end, it lets go


def test_call_mode_on_the_lamp_follows_the_relay_and_ends_a_call_it_stops_hearing(monkeypatch, sigterm):
    fake = lamp_bridge(fast=True)
    FakeBody(fake)
    FakeRing(fake)
    fake.add_topic("humans/faces/tracked", "lamp_msgs/Faces", kind="latest")
    lines: list[str] = []
    monkeypatch.setattr(cli, "log", lines.append)
    monkeypatch.setenv("ROBOT", f"127.0.0.1:{fake.port}")
    args = cli.parser().parse_args(["run", "--on-lamp", "--detect", "manual"])

    def relay_says(message: dict) -> None:
        other = pai.client.connect("127.0.0.1", fake.port)
        try:
            other.publish(CallSwitch.TOPIC, message)
            other.flush()
        finally:
            other.close()

    def room() -> None:
        wait_until(lambda: any(line.startswith("Call Mode") and "on the lamp" in line for line in lines))
        relay_says({"in_call": True, "hold_s": 0.6, "mute": "real", "utc_offset_min": 0, "from": "relay"})
        wait_until(lambda: "call started" in lines)
        wait_until(lambda: any(line.startswith("call ended") for line in lines), timeout=4)  # nothing more said

    try:
        went_wrong = run_until_stopped(cli.watch, args, room)
    finally:
        fake.close()
    assert went_wrong == [], lines
    assert "microphone: closed by the relay on the Mac" in lines
    assert "switch: nothing heard from the relay for 0.6 s; the call is taken as over" in lines


def test_the_program_put_on_the_lamp_needs_only_python_and_pai(tmp_path):
    argv = ["run", "--on-lamp", "--detect", "manual", "--colour", "red", "--level", "2", "--toward", "auto"]
    folder = cli.stage(tmp_path / "call-mode", argv)
    assert sorted(path.name for path in folder.iterdir()) == ["callmode", "main.py", "pai", "websockets"]
    assert (folder / "pai" / "__init__.py").is_file() and (folder / "websockets" / "__init__.py").is_file()
    assert not list(folder.rglob("__pycache__")) and not list(folder.rglob("*.so"))
    assert sum(file.stat().st_size for file in folder.rglob("*") if file.is_file()) < 5 * 1024 * 1024
    check = f"""
import importlib.abc, sys
import pai  # pai goes with the program: a real lamp may have none for it
assert pai.__file__.startswith({str(folder)!r}), pai.__file__
allowed = set(sys.stdlib_module_names) | {{name.split(".")[0] for name in sys.modules}} | {{"callmode", "websockets"}}

class NotOnTheLamp(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] not in allowed:
            raise ImportError("not on the lamp: " + name)

sys.meta_path.insert(0, NotOnTheLamp())
sys.platform = "linux"
import callmode, callmode.cli, callmode.detect, callmode.mode, callmode.privacy, callmode.selftest
assert callmode.__file__.startswith({str(folder)!r}), callmode.__file__
args = callmode.cli.parser().parse_args({argv!r})
assert args.on_lamp and args.toward is None, args
compile(open("main.py").read(), "main.py", "exec")
print("ok")
"""
    import subprocess

    done = subprocess.run([sys.executable, "-c", check], cwd=folder, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr
    assert f"sys.exit(main({argv!r}))" in (folder / "main.py").read_text()


def test_the_program_on_the_lamp_finds_the_bridge_from_LAMP(tmp_path, monkeypatch):
    """A real lamp's bridge says where it is in LAMP, not ROBOT (lamp-0c89: LAMP=127.0.0.1:8765)."""
    folder = cli.stage(tmp_path / "call-mode", ["run", "--on-lamp", "--detect", "manual"])
    main = (folder / "main.py").read_text()
    setup = main[: main.index("from callmode.cli import main")]
    for env, want in (({"LAMP": "127.0.0.1:8765"}, "127.0.0.1:8765"), ({"LAMP": "x:1", "ROBOT": "y:2"}, "y:2"), ({}, "127.0.0.1:8765")):
        monkeypatch.delenv("ROBOT", raising=False)
        monkeypatch.delenv("LAMP", raising=False)
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        exec(compile(setup, "main.py", "exec"), {})
        assert os.environ["ROBOT"] == want, env


def test_the_lamp_mode_takes_no_mac_options(capsys):
    for extra in (["--real-mute"], ["--keys"], ["--detect", "mic"]):
        with pytest.raises(SystemExit) as stop:
            main(["run", "--on-lamp", *(["--detect", "manual"] if extra[0] != "--detect" else []), *extra])
        assert stop.value.code == 2
    assert "--on-lamp listens for the relay only" in capsys.readouterr().err
    for bad in ("left", "1.5"):
        with pytest.raises(SystemExit):
            main(["run", "--toward", bad])
