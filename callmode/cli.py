"""callmode: the command."""

from __future__ import annotations

import argparse
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pai

from . import __version__
from .detect import CallSwitch, MicInUse, Steady
from .mode import CallMode, Look
from .privacy import LamposPrivacy, Privacy, RelayedPrivacy, SimulatedPrivacy

COLOURS = ("red", "orange", "yellow", "green", "cyan", "blue", "purple", "pink", "white", "warm")
AGAIN_EVERY = 5.0  # seconds between tries to reach a lamp that went away
SAY_EVERY = 3.0  # the relay says the call's state again this often...
HOLD = 20.0  # ...and the lamp keeps a call on this long without hearing it again
CHECK_AFTER = 6.0  # seconds after telling the lamp of a call, the relay looks for its ON AIR
NAME = "call-mode"  # the program's name on the lamp


def log(line: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {line}", flush=True)


def _toward(text: str) -> float | None:
    if text == "auto":
        return None
    try:
        toward = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("auto, or a number from -1 to 1") from None
    if not -1.0 <= toward <= 1.0:
        raise argparse.ArgumentTypeError("from -1 to 1")
    return toward


def _program_name(text: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]{1,32}", text):
        raise argparse.ArgumentTypeError("1 to 32 of a-z, 0-9 and -")
    return text


def _show_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--toward", type=_toward, default=Look.toward, metavar="auto|-1..1",
                         help="where the lamp turns its face: auto (default) turns away from the side it last saw "
                              "your face on; or a place, -1 the far left of its picture to 1 the far right")
    command.add_argument("--colour", choices=COLOURS, default=Look.colour, help="the ON AIR light's colour (default %(default)s)")
    command.add_argument("--level", type=int, choices=range(1, 6), default=Look.level, help="the ON AIR light's level, 1 to 5 (default %(default)s)")


def _watch_options(command: argparse.ArgumentParser) -> None:
    command.add_argument("--detect", choices=("mic", "manual"), default="mic" if sys.platform == "darwin" else "manual",
                         help="mic: any microphone on this Mac in use is a call (default on macOS); manual: only the switch")
    command.add_argument("--keys", action="store_true", help="the Enter key starts and ends a call by hand")
    command.add_argument("--real-mute", action="store_true", help="close the real lamp's microphone (needs `lamp pair` with the hear grant)")
    command.add_argument("--lamp", help="with --real-mute: the paired lamp's id, if more than one is paired")
    command.add_argument("--host", help="with --real-mute: the lamp's address, if it changed since pairing")
    command.add_argument("--on-after", type=float, default=2.0, help="seconds the microphone must stay open to count as a call")
    command.add_argument("--off-after", type=float, default=5.0, help="seconds it must stay closed to count as over")


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="callmode", description="Call Mode for the Autonomous Lamp.")
    parser.add_argument("--version", action="version", version=f"callmode {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="watch for calls and put the lamp in Call Mode during each")
    _watch_options(run)
    _show_options(run)
    run.add_argument("--on-lamp", action="store_true",
                     help="run on the lamp itself, as `callmode deploy` puts it there: calls come from `callmode relay`")

    relay = commands.add_parser("relay", help="with Call Mode on the lamp (`callmode deploy`): tell it of each call on this Mac")
    _watch_options(relay)

    deploy = commands.add_parser("deploy", help="put Call Mode on the lamp itself, then run `callmode relay` here")
    _show_options(deploy)
    deploy.add_argument("--name", type=_program_name, default=NAME, help="its name on the lamp (default %(default)s)")
    deploy.add_argument("--robot", help="the lamp (default: $ROBOT, as for pai)")

    undeploy = commands.add_parser("undeploy", help="stop Call Mode on the lamp and take it off")
    undeploy.add_argument("--name", type=_program_name, default=NAME, help="its name on the lamp (default %(default)s)")
    undeploy.add_argument("--robot", help="the lamp (default: $ROBOT, as for pai)")

    check = commands.add_parser("doctor", help="what this Mac's microphones are doing, and whether the lamp answers")
    check.add_argument("--watch", action="store_true", help="then print each time a microphone opens or closes, until Ctrl-C")

    test = commands.add_parser("selftest", help="one short call on the lamp, each step checked")
    test.add_argument("--real-mute", action="store_true", help="also close and open the real lamp's microphone")
    test.add_argument("--lamp", help="with --real-mute: the paired lamp's id")
    test.add_argument("--host", help="with --real-mute: the lamp's address")
    return parser


def main(argv: list[str] | None = None) -> int:
    command = parser()
    args = command.parse_args(argv)
    if args.command == "doctor":
        return doctor(args.watch)
    if args.command == "selftest":
        return pai.run(lambda: _plainly(_selftest, args))
    if args.command == "deploy":
        return deploy(args)
    if args.command == "undeploy":
        return _pai("rm", args.name, robot=args.robot)
    if args.command == "relay":
        return pai.run(lambda: _plainly(relay, args))
    if args.on_lamp and (args.real_mute or args.keys or args.detect == "mic"):
        command.error("--on-lamp listens for the relay only: no --real-mute, --keys or --detect mic there")
    return pai.run(lambda: _plainly(watch, args))


def _plainly(command: Callable[[argparse.Namespace], int], args: argparse.Namespace) -> int:
    """No lamp, no pairing for --real-mute, no microphone reading here: one line, not a traceback."""
    try:
        return command(args)
    except (pai.LampError, RuntimeError) as error:
        print(f"callmode: {error}", file=sys.stderr, flush=True)
        return 1


def _stop(signum: int, frame: object) -> None:
    raise SystemExit(128 + signum)  # unwinds through watch()'s finally, like Ctrl-C


def watch(args: argparse.Namespace) -> int:
    signal.signal(signal.SIGTERM, _stop)  # `kill`, a closing terminal or launchd: open the ears first
    on_lamp = getattr(args, "on_lamp", False)
    detector = MicInUse() if args.detect == "mic" else None
    if detector is not None and not detector.devices():
        log("note: this Mac has no microphone right now, so no call can be seen; use --keys or plug one in")
    switch = CallSwitch()
    privacy: Privacy
    if on_lamp:
        privacy = RelayedPrivacy(switch)  # the relay on the Mac holds the real mute, if anyone does
    else:
        privacy = LamposPrivacy.paired(args.lamp, args.host) if args.real_mute else SimulatedPrivacy()
    look = Look(args.toward, args.colour, args.level)
    # On the lamp, the clock is the lamp's; the times it says are the Mac's, as the relay gives them.
    mode = CallMode(privacy, look, log=log, wall=(lambda: _relayed_now(switch)) if on_lamp else datetime.now)
    lamp = None
    try:
        lamp = _join(mode, switch)
        mode.shown_again()  # callmode/state from the start: a relay can see Call Mode is here
        if on_lamp:
            log(f"Call Mode {__version__} on the lamp: waiting for `callmode relay` on your Mac "
                f"(or `pai pub {CallSwitch.TOPIC} '{{\"in_call\": true}}'`)")
        if args.keys:
            threading.Thread(target=_keys, args=(switch,), name="keys", daemon=True).start()
        steady = Steady(args.on_after, args.off_after)
        log(f"watching for calls ({'microphone' if detector else 'switch only'}"
            f"{', Enter key' if args.keys else ''}; {'real' if privacy.real else 'simulated'} mute). Ctrl-C ends it.")
        again, gone = 0.0, False
        while True:
            if lamp.closed and time.monotonic() >= again:
                # The lamp went away (it restarted, the Wi-Fi dropped). Calls are still watched
                # and the mute still follows them; the light, the pose and the switch come back
                # with the lamp.
                if not gone:
                    log(f"lamp: gone; trying again every {AGAIN_EVERY:g} s")
                gone, again = True, time.monotonic() + AGAIN_EVERY
                try:
                    lamp = _join(mode, switch, timeout=2.0)
                except pai.LampError:
                    pass
                else:
                    gone = False
                    log("lamp: back")
                    mode.shown_again()
            mic = steady.update(detector(), time.monotonic()) if detector else False
            in_call = mic or switch.on
            if switch.lapsed:
                switch.lapsed = False
                log(f"switch: nothing heard from the relay for {switch.held or HOLD:g} s; the call is taken as over")
            if in_call and not mode.active:
                mode.start()
            elif not in_call and mode.active:
                mode.end()
            if mode.active:
                mode.tick()
            time.sleep(0.25)
    finally:
        if mode.active:
            mode.end(quiet=True)  # never leave the lamp deaf
        privacy.close()
        if lamp is not None:
            lamp.close()


def _join(mode: CallMode, switch: CallSwitch, timeout: float = 5.0) -> pai.Lamp:
    """Connect to the lamp, and listen there for the switch and for faces."""
    lamp = pai.connect(timeout=timeout)
    try:
        switch.attach()
    except BaseException:
        lamp.close()  # half joined is not joined: try it all again later
        raise
    try:
        pai.subscribe("humans/faces/tracked", mode.visitors.heard)
    except pai.LampError as error:
        log(f"note: no visitor count on this lamp ({error})")
    return lamp


def _relayed_now(switch: CallSwitch) -> datetime:
    offset = switch.utc_offset
    if offset is None:
        return datetime.now()
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=offset)


def relay(args: argparse.Namespace) -> int:
    """On the Mac, with Call Mode running on the lamp itself: watch this Mac's microphones
    (and Enter, with --keys), say each call's state on ``callmode/call`` again every few
    seconds, and hold the lamp's real microphone mute from here with --real-mute. The
    light, the pose and the line after are the lamp's own."""
    signal.signal(signal.SIGTERM, _stop)
    detector = MicInUse() if args.detect == "mic" else None
    if detector is not None and not detector.devices():
        log("note: this Mac has no microphone right now, so no call can be seen; use --keys or plug one in")
    privacy: Privacy = LamposPrivacy.paired(args.lamp, args.host) if args.real_mute else SimulatedPrivacy()
    by_hand = CallSwitch()  # the Enter key's, here on the Mac only
    steady = Steady(args.on_after, args.off_after)
    teller = _Teller(privacy)
    in_call, told_lift, check_at, looked = False, False, None, 0
    try:
        teller.join()
        if args.keys:
            threading.Thread(target=_keys, args=(by_hand,), name="keys", daemon=True).start()
        log(f"relaying calls to the lamp ({'microphone' if detector else 'Enter key only'}"
            f"{', Enter key' if args.keys and detector else ''}; {'real' if privacy.real else 'simulated'} mute). Ctrl-C ends it.")
        while True:
            now = time.monotonic()
            mic = steady.update(detector(), now) if detector else False
            want = mic or by_hand.on
            if want != in_call:
                in_call, told_lift = want, False
                if in_call:
                    log("call started")
                    log(_safely(privacy.close_ears, "microphone"))
                    check_at, looked = now + CHECK_AFTER, 0
                else:
                    log(_safely(privacy.open_ears, "microphone"))
                    log("call ended")
                    check_at = None
                teller.tell(in_call)
            else:
                teller.keep(in_call)
            if in_call and not told_lift and privacy.hand_lifted():
                told_lift = True
                log("microphone: you lifted the mute with a hand on the lamp's head; it stays open for this call")
            if check_at is not None and now >= check_at:
                looked += 1
                # Twice before a warning: the lamp's program may be starting again just then.
                check_at = None if teller.check(last=looked >= 2) or looked >= 2 else now + CHECK_AFTER
            time.sleep(0.25)
    finally:
        if in_call:
            log(_safely(privacy.open_ears, "microphone"))  # never leave the lamp deaf
        teller.tell(False, last=True)
        privacy.close()
        teller.close()


class _Teller:
    """The relay's line to the lamp: ``callmode/call``, said on each change and again every
    ``SAY_EVERY`` seconds, so Call Mode on the lamp catches up after a restart and lets a
    call lapse if the relay goes quiet. A lamp that goes away is tried again."""

    def __init__(self, privacy: Privacy) -> None:
        self.privacy = privacy
        self.lamp: Any = None
        self._said_at = 0.0
        self._again = 0.0
        self._gone = False

    def join(self, timeout: float = 5.0) -> None:
        self.lamp = pai.connect(timeout=timeout)

    def tell(self, in_call: bool, *, last: bool = False) -> None:
        if not self._here():
            return
        offset = datetime.now().astimezone().utcoffset()
        message = {"in_call": in_call, "mute": "real" if self.privacy.real else "simulated", "from": "relay",
                   "utc_offset_min": int(offset.total_seconds() // 60) if offset is not None else 0}
        if in_call:
            message["hold_s"] = HOLD
        try:
            pai.publish(CallSwitch.TOPIC, message)
            pai.flush()
            self._said_at = time.monotonic()
        except pai.LampError as error:
            if not last:
                log(f"lamp: not told ({error})")

    def keep(self, in_call: bool) -> None:
        if time.monotonic() - self._said_at >= SAY_EVERY:
            self.tell(in_call)

    def check(self, *, last: bool) -> bool:
        """Is Call Mode on the lamp showing the call? Said once it is, or if it still isn't
        on the ``last`` look."""
        try:
            state = pai.latest("callmode/state")
        except pai.LampError:
            state = None
        if isinstance(state, dict) and state.get("in_call"):
            log("lamp: shows the call")
            return True
        if last:
            log("lamp: no Call Mode there shows the call: put it there with `callmode deploy`, "
                f"then `pai logs {NAME} -f` (its state: {state})")
        return False

    def _here(self) -> bool:
        if self.lamp is not None and not self.lamp.closed:
            return True
        if time.monotonic() < self._again:
            return False
        if not self._gone:
            log(f"lamp: gone; trying again every {AGAIN_EVERY:g} s (the mute still follows calls)")
            self._gone = True
        self._again = time.monotonic() + AGAIN_EVERY
        try:
            self.join(timeout=2.0)
        except pai.LampError:
            return False
        self._gone = False
        log("lamp: back")
        return True

    def close(self) -> None:
        if self.lamp is not None:
            self.lamp.close()


def _safely(step: Callable[[], str], what: str) -> str:
    try:
        return step()
    except Exception as error:  # a lamp that can't be reached mustn't stop the rest
        return f"{what}: failed ({error})"


def stage(folder: Path, argv: list[str]) -> Path:
    """The program ``pai deploy`` takes: ``main.py``, this package, and the pai library with the
    websockets it runs on. On the lamp it runs with Python's standard library and those only.

    pai goes along because a real lamp may not have it for programs: lamp-0c89's bridge carries
    ``lampos-kit`` 0.1.110, which ``pai deploy`` doesn't take for its own library, so it shipped
    nothing and the program stopped at ``import pai``. The program's folder comes first on the
    lamp's sys.path, so this copy is the one imported."""
    package = Path(__file__).resolve().parent
    shutil.copytree(package, folder / package.name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    import websockets

    for library in (Path(pai.__file__).resolve().parent, Path(websockets.__file__).resolve().parent):
        for file in sorted(library.rglob("*")):  # Python files only: the lamp is another machine
            if "__pycache__" in file.parts or not file.is_file() or not (file.suffix == ".py" or file.name == "py.typed"):
                continue
            target = folder / library.name / file.relative_to(library)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
    (folder / "main.py").write_text(
        f'"""Call Mode {__version__} on the lamp, put here by `callmode deploy`. It shows each call\n'
        f'`callmode relay` on your Mac tells it of: `pai logs {NAME} -f` shows what it does."""\n\n'
        "import os\n"
        "import sys\n\n"
        "# A lamp's bridge tells its programs where it is in LAMP (lamp-0c89: LAMP=127.0.0.1:8765),\n"
        "# not in the ROBOT pai reads.\n"
        'os.environ.setdefault("ROBOT", os.environ.get("LAMP", "127.0.0.1:8765"))\n\n'
        "from callmode.cli import main  # noqa: E402\n\n"
        f"sys.exit(main({argv!r}))\n",
        encoding="utf-8",
    )
    return folder


def deploy(args: argparse.Namespace) -> int:
    argv = ["run", "--on-lamp", "--detect", "manual", "--colour", args.colour, "--level", str(args.level),
            "--toward", "auto" if args.toward is None else str(args.toward)]
    with tempfile.TemporaryDirectory(prefix="callmode-deploy-") as scratch:
        folder = stage(Path(scratch) / args.name, argv)
        code = _pai("deploy", str(folder), "--name", args.name, robot=args.robot)
    if code == 0:
        print(f"next, on this Mac: callmode relay              (add --real-mute to close the lamp's microphone)\n"
              f"what it does on the lamp: pai logs {args.name} -f\n"
              f"take it off: callmode undeploy{'' if args.name == NAME else f' --name {args.name}'}")
    return code


def _pai(*argv: str, robot: str | None = None) -> int:
    from pai.cli import main as pai_main

    return pai_main([*argv, *(["--robot", robot] if robot else [])])


def _keys(switch: CallSwitch) -> None:
    log("press Enter to start a call, Enter again to end it")
    for _ in sys.stdin:
        log("Enter: call " + ("started by hand" if switch.toggle() else "ended by hand"))


def _selftest(args: argparse.Namespace) -> int:
    from .selftest import selftest

    signal.signal(signal.SIGTERM, _stop)  # as for `run`: the call ends and the ears open first
    privacy: Privacy = LamposPrivacy.paired(args.lamp, args.host) if args.real_mute else SimulatedPrivacy()
    try:
        with pai.connect():
            return 1 if selftest(privacy) else 0
    finally:
        privacy.close()


def doctor(watch: bool = False) -> int:
    ok = True
    microphones = MicInUse() if sys.platform == "darwin" else None
    if microphones is not None:
        devices = microphones.devices()
        if not devices:
            print("microphones: none on this Mac (plug in a headset or use --keys)")
        for device in devices:
            print(f"microphone: {device.name}: {'in use' if device.in_use else 'idle'}")
    else:
        print("microphones: detection needs macOS; use --detect manual")
    try:
        with pai.connect():
            print("lamp: answers;", "faces" if "humans/faces/tracked" in {t["topic"] for t in pai.topics()} else "no faces topic")
    except pai.LampError as error:
        print(f"lamp: not reached ({error}); run `pai doctor`")
        ok = False
    try:
        import lampos  # noqa: F401

        print("real mute: lampos installed (pair with `lamp pair ... --host lamp-xxxx.local`)")
    except ImportError:
        print("real mute: lampos not installed (only simulated mute)")
    if watch and microphones is not None:
        _watch_microphones(microphones)
    return 0 if ok else 1


def _watch_microphones(microphones: MicInUse) -> None:
    """Each change, as it happens: plug in a headset, join a call, leave it."""
    log("watching the microphones; join a call to see it open. Ctrl-C ends it.")
    seen = {device.name: device.in_use for device in microphones.devices()}  # already printed above
    try:
        while True:
            now = {device.name: device.in_use for device in microphones.devices()}
            for name in now.keys() - seen.keys():
                log(f"{name}: plugged in, {'in use' if now[name] else 'idle'}")
            for name in seen.keys() - now.keys():
                log(f"{name}: unplugged")
            for name in now.keys() & seen.keys():
                if now[name] != seen[name]:
                    log(f"{name}: {'IN USE: a call would start Call Mode' if now[name] else 'idle again'}")
            seen = now
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
