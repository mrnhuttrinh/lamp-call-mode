"""Cue the Call Mode demo on the lamp while you record.

Start Call Mode first, in a terminal of its own:

    callmode run --detect manual        # or plain `callmode run` with a headset: a real call starts it

Then run this and press Enter at each cue, or pass --auto for the shooting script's timings.
The cues are what a real lamp would sense by itself: a call, and a second face at the desk.
"""

from __future__ import annotations

import argparse
import time

import pai

CALL = "callmode/call"
FACES = "humans/faces/tracked"
TWO_FACES = {"faces": [{"id": "you", "confidence": 0.95}, {"id": "visitor", "confidence": 0.9}]}
ONE_FACE = {"faces": [{"id": "you", "confidence": 0.95}]}

# (what happens, seconds after the call starts, for --auto)
CUES = [("the call starts", 0.0), ("someone comes to the desk", 10.0), ("the call ends", 22.0)]


def call(on: bool) -> None:
    pai.publish(CALL, {"in_call": on})
    pai.flush()


def visitor(stays: float = 3.0) -> None:
    """Two faces for a few seconds, as the lamp's eyes would say them, then you alone again."""
    end = time.monotonic() + stays
    while time.monotonic() < end:
        pai.publish(FACES, TWO_FACES)
        pai.flush()
        time.sleep(0.3)
    pai.publish(FACES, ONE_FACE)
    pai.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--auto", action="store_true", help="play the cues on the shooting script's timings")
    parser.add_argument("--countdown", type=int, default=3, help="with --auto: seconds before the first cue")
    args = parser.parse_args()
    steps = [lambda: call(True), visitor, lambda: call(False)]

    with pai.connect():
        pai.publish(FACES, ONE_FACE)  # you, alone at the desk
        pai.flush()
        if args.auto:
            for left in range(args.countdown, 0, -1):
                print(f"starting in {left}…", flush=True)
                time.sleep(1)
        start = time.monotonic()
        for (what, at), step in zip(CUES, steps):
            if args.auto:
                time.sleep(max(0.0, start + at - time.monotonic()))
            else:
                input(f"Enter: {what} ")
            print(f"[{time.monotonic() - start:5.1f} s] {what}", flush=True)
            step()
        print("done: Call Mode turns the lamp back and says its line in a few seconds", flush=True)


if __name__ == "__main__":
    pai.run(main)
