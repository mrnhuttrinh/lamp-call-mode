"""callmode: the command."""

from __future__ import annotations

import argparse
import signal
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime

import pai

from . import __version__
from .detect import CallSwitch, MicInUse, Steady
from .mode import CallMode, Look
from .privacy import LamposPrivacy, Privacy, SimulatedPrivacy

COLOURS = ("red", "orange", "yellow", "green", "cyan", "blue", "purple", "pink", "white", "warm")
AGAIN_EVERY = 5.0  # seconds between tries to reach a lamp that went away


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="callmode", description="Call Mode for the Autonomous Lamp.")
    parser.add_argument("--version", action="version", version=f"callmode {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="watch for calls and put the lamp in Call Mode during each")
    run.add_argument("--detect", choices=("mic", "manual"), default="mic" if sys.platform == "darwin" else "manual",
                     help="mic: any microphone on this Mac in use is a call (default on macOS); manual: only the switch")
    run.add_argument("--keys", action="store_true", help="the Enter key starts and ends a call by hand")
    run.add_argument("--real-mute", action="store_true", help="close the real lamp's microphone (needs `lamp pair` with the hear grant)")
    run.add_argument("--lamp", help="with --real-mute: the paired lamp's id, if more than one is paired")
    run.add_argument("--host", help="with --real-mute: the lamp's address, if it changed since pairing")
    run.add_argument("--toward", type=_toward, default=Look.toward, metavar="auto|-1..1",
                     help="where the lamp turns its face: auto (default) turns away from the side it last saw "
                          "your face on; or a place, -1 the far left of its picture to 1 the far right")
    run.add_argument("--colour", choices=COLOURS, default=Look.colour, help="the ON AIR light's colour (default %(default)s)")
    run.add_argument("--level", type=int, choices=range(1, 6), default=Look.level, help="the ON AIR light's level, 1 to 5 (default %(default)s)")
    run.add_argument("--on-after", type=float, default=2.0, help="seconds the microphone must stay open to count as a call")
    run.add_argument("--off-after", type=float, default=5.0, help="seconds it must stay closed to count as over")

    check = commands.add_parser("doctor", help="what this Mac's microphones are doing, and whether the lamp answers")
    check.add_argument("--watch", action="store_true", help="then print each time a microphone opens or closes, until Ctrl-C")

    test = commands.add_parser("selftest", help="one short call on the lamp, each step checked")
    test.add_argument("--real-mute", action="store_true", help="also close and open the real lamp's microphone")
    test.add_argument("--lamp", help="with --real-mute: the paired lamp's id")
    test.add_argument("--host", help="with --real-mute: the lamp's address")

    args = parser.parse_args(argv)
    if args.command == "doctor":
        return doctor(args.watch)
    if args.command == "selftest":
        return pai.run(lambda: _plainly(_selftest, args))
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
    detector = MicInUse() if args.detect == "mic" else None
    if detector is not None and not detector.devices():
        log("note: this Mac has no microphone right now, so no call can be seen; use --keys or plug one in")
    privacy: Privacy = LamposPrivacy.paired(args.lamp, args.host) if args.real_mute else SimulatedPrivacy()
    look = Look(args.toward, args.colour, args.level)
    mode = CallMode(privacy, look, log=log)
    switch = CallSwitch()
    lamp = None
    try:
        lamp = _join(mode, switch)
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
