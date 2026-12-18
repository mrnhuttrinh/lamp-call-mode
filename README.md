# Call Mode for Lamp

[![tests](https://github.com/mrnhuttrinh/lamp-call-mode/actions/workflows/test.yml/badge.svg)](https://github.com/mrnhuttrinh/lamp-call-mode/actions/workflows/test.yml)

**When you take a call, your lamp closes its ears, looks away, and tells the room you're on air.**

An entry for the [#1 Lamp Hackathon](https://www.autonomous.ai/lamp-hackathon) (theme: *Lamp at Work*).

<p align="center"><img src="docs/demo.gif" alt="The lamp in Mirror: warm before a call; red ON AIR with its head down during the call; a silent head shake when someone comes by; warm again after, with a nod and 'Welcome back. Someone came by at 4:15 pm.'" width="560"></p>
<p align="center"><sub>Recorded on the Lamp simulator (<code>pai sim</code> + Mirror), cues from <code>demo/run_demo.py</code>. Uncut, 34 s. <a href="docs/demo.mp4">MP4</a> · <a href="docs/callmode-x.mp4">square video for social</a> (42 s, sound, quiet stretches at 3×)</sub></p>

> **Try it in 60 seconds** (macOS or Linux, [uv](https://docs.astral.sh/uv/), no lamp needed):
> ```sh
> git clone https://github.com/mrnhuttrinh/lamp-call-mode && cd lamp-call-mode
> uv venv --python 3.12 .venv && . .venv/bin/activate && uv pip install -e .
> pai sim --background            # a simulated lamp: run the `export ROBOT=…` line it prints (`pai sim stop` ends it)
> pai mirror                      # watch it in 3D
> callmode run --keys             # Enter starts a call, Enter again ends it
> ```
> Have a lamp? [Install it on your lamp](#install-it-on-your-lamp).

A smart lamp on your desk hears everything, including your calls. Call Mode makes it behave like a
polite colleague instead: the moment a call starts, it stops listening and steps back. When the call
ends, it turns back to you.

| When | The lamp |
|---|---|
| **A call starts** | Closes its microphone, looks down at the desk, and is asked to turn away from the side it last saw your face on (see *Known limits*). It lights a soft red **ON AIR** for the people around you, and says nothing. |
| **Someone comes to your desk** | Shakes its head and brightens the ON AIR light for a few seconds, without making a sound, so nothing reaches your call. It notes the time. |
| **The call ends** | Lets the pose go, opens its microphone, nods, and says one line: *"Welcome back. That call took 23 minutes. Someone came by at 3:10 pm."* |

## How it knows you're on a call

Call Mode runs on your Mac and watches whether **any microphone is in use**. Zoom, Google Meet,
Teams, FaceTime and phone calls taken on the Mac all open one. It reads only that on/off state from
macOS (CoreAudio), never any sound. The microphone has to stay open for 2 seconds before Call Mode
starts, and closed for 5 seconds before it ends, so a notification or a moment of silence doesn't
flip it.

You can also start and end a call by hand: press **Enter** (`--keys`), or publish to the lamp's bus
from anything, such as a phone automation:

```sh
pai pub callmode/call '{"in_call": true}'
pai pub callmode/call '{"in_call": false}'
```

## Try it on the simulator (no lamp needed)

macOS or Linux, Python 3.10+, [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/mrnhuttrinh/lamp-call-mode && cd lamp-call-mode
uv venv --python 3.12 .venv && . .venv/bin/activate
uv pip install -e .
pai sim                         # in a second terminal (venv active); paste the `export ROBOT=…` line it prints here
pai mirror                      # watch the lamp in 3D
callmode run --keys             # press Enter to start a call, Enter again to end it
```

Then play a visitor while a call is on, or let the demo do it all on cue:

```sh
pai pub humans/faces/tracked '{"faces":[{"id":"a","confidence":0.9},{"id":"b","confidence":0.9}]}'  # someone comes by
pai pub humans/faces/tracked '{"faces":[{"id":"a","confidence":0.9}]}'  # ...and leaves: after 10 s a new visit counts
python demo/run_demo.py --auto  # with `callmode run --detect manual` running: call, visitor, end
```

`callmode doctor` shows your microphones, whether the lamp answers, and whether a real mute is possible.
`callmode doctor --watch` then prints each time a microphone opens or closes: plug in a headset, join
a call, and you see what Call Mode would see.

`callmode selftest` plays one short call on the lamp (about 20 s) and checks each step against what
the lamp then reports: the ON AIR light, the head looking down and back up, the visit noted, the line
said, and with `--real-mute` the microphone closed and open again. It prints PASS, FAIL or NOTE for
each, and exits non-zero on a failure.

## On a real lamp

1. In the Autonomous app, open your lamp, then `</>`, then **Connect SDK**.
2. Point Call Mode at it, with the name on its label:
   ```sh
   export ROBOT=lamp-1a2b.local && pai doctor
   callmode selftest               # stand the lamp up first: one short call, each step checked
   callmode run
   ```
3. **A real mute.** Without it, Call Mode shows everything but only simulates closing the microphone,
   and says so. To close the lamp's own microphone, pair this computer through lamp-control with the
   `hear` grant, using the `lampos` SDK's `set_listening`:
   ```sh
   GIT_LFS_SKIP_SMUDGE=1 uv pip install "git+https://github.com/autonomous-ai/physical-ai@main#subdirectory=os/crates/tasks/script-helper"
   # GIT_LFS_SKIP_SMUDGE=1: the repo keeps large files in Git LFS, and without it the install stops on them
   lamp pair 12345678 --pin <the pin the app shows> --host lamp-1a2b.local   # a pairing code that grants hear
   callmode selftest --real-mute   # also checks the lamp reports its microphone closed, then open
   callmode run --real-mute
   ```
   `lampos` itself warns: on lamp software 11716 or older, a mute held while the lamp was answering
   once crashed its voice, which then stayed muted until a tap on the head. Update the lamp first.

## Install it on your lamp

`callmode run` drives the lamp from your Mac over Wi-Fi. To put Call Mode on the lamp itself,
split it in two: the lamp shows the calls, and your Mac, the only one that knows its microphone is
in use, tells it of each.

```sh
export ROBOT=lamp-1a2b.local    # Connect SDK on, as above
callmode deploy                 # puts Call Mode on the lamp (pai deploy): it starts, and starts again after a restart
callmode relay                  # on your Mac: each call, said to the lamp
callmode relay --real-mute      # ...and the lamp's real microphone closed from here (paired with hear, as above)
pai logs call-mode -f           # what it does on the lamp
callmode undeploy               # take it off
```

- **What runs where.** On the lamp: the ON AIR light, the pose, visitors and the line after, with
  Python's standard library and `pai` only. On the Mac: microphone detection (or `--keys`), and the
  real mute, since no program on the lamp can close its microphone. `deploy` takes `--colour`,
  `--level` and `--toward`; `relay` takes `--detect`, `--keys`, `--real-mute` and the timing options.
- **If the Mac goes quiet.** The relay says the call's state again every 3 seconds. If the lamp hears
  nothing for 20 seconds (the Mac slept, the relay was killed), it takes the call as over. A real mute
  ends with the relay's connection anyway. If the lamp's program restarts mid-call, it catches up from
  the next message.
- **Times said** are your Mac's: the relay sends its time zone along.
- With a relay running, start and end calls by hand with its `--keys`. A `pai pub callmode/call` is
  overwritten by the relay's next message.
- The relay checks, a few seconds into each call, that the lamp shows it, and tells you if no Call
  Mode is there.

Checked end to end on `pai sim`: deploy, then relay with Enter, a visitor, the lamp's program
restarted mid-call, the relay killed, then undeploy. Not yet run on a real lamp.

If you run the *full virtual lamp* in a browser with its microphone on, your Mac's microphone is
always in use, so use `callmode run --detect manual --keys` with it.

## Privacy by design

- **Ears first.** The microphone closes before the light or the pose changes, and opens only after
  the pose has been let go.
- **You win.** A hand on the lamp's head lifts the mute at once, and Call Mode leaves it open for the
  rest of that call.
- **Fails open, never deaf.** Ctrl-C, `kill` or a crash ends the mute: Call Mode opens the microphone
  on its way out, and the lamp lifts a computer's mute by itself when the connection closes. The pose
  and the light also let go by themselves.
- **Nothing kept.** A visit is only a time. No picture, face, name or sound is stored or sent.
- **Silent during calls.** The lamp makes no sound until the call is over.

## How it works

```
Mac microphone in use ─┐                         ┌─ microphone: lampos set_listening(False)
Enter / callmode/call ─┼─▶ Steady ─▶ CallMode ───┼─ light: pai.light("red", 2)  (ON AIR)
humans/faces/tracked ──┘   (2 s on,              ├─ body/mood: reading, toward (said every 0.5 s)
                            5 s off)             └─ after: nod, one line (pai.say)
```

Installed on the lamp, the same `CallMode` runs there (`callmode run --on-lamp`), and `callmode relay`
on the Mac is the left side: it turns the microphone's state into `callmode/call`
(`{"in_call": true, "hold_s": 20, "mute": "real", …}`) and holds the real mute itself.

| File | |
|---|---|
| `callmode/detect.py` | the Mac's microphone state (CoreAudio via ctypes), the steadying filter, the by-hand switch |
| `callmode/mode.py` | what the lamp does as a call starts, while it goes on (visitors), and as it ends |
| `callmode/privacy.py` | the microphone mute: simulated, or real through `lampos` |
| `callmode/cli.py` | the commands; `relay`, and `deploy`, which stages `main.py` with this package for `pai deploy` |
| `callmode/selftest.py` | one short call on the lamp, each step checked against what the lamp reports |
| `demo/run_demo.py` | the demo's cues on the simulator |

The pose uses the body's *reading* mood: the lamp looks down at the desk and its eyes stop lifting
its head to your face. It holds only while asked again within 1.5 s, so when Call Mode stops asking,
the lamp comes back by itself. If the lamp goes away (a restart, the Wi-Fi), Call Mode says so,
keeps watching for calls, and shows a call that is still on again once the lamp is back. Other
programs can read `callmode/state`
(`{"in_call": true, "real_mute": false}`) on the lamp's bus.

## Commands and options

| Command | |
|---|---|
| `callmode run` | watch for calls and put the lamp in Call Mode during each |
| `callmode deploy` / `undeploy` | put Call Mode on the lamp itself, or take it off |
| `callmode relay` | with Call Mode on the lamp: tell it of each call on this Mac |
| `callmode doctor [--watch]` | microphones, the lamp, a real mute; `--watch`: each microphone change, live |
| `callmode selftest [--real-mute]` | one short call on the lamp, each step checked |

`callmode run` takes:

| Option | Default | |
|---|---|---|
| `--detect mic\|manual` | `mic` on macOS | `manual`: only Enter or `callmode/call` |
| `--keys` | off | Enter starts and ends a call |
| `--real-mute` | off | close the real lamp's microphone (needs a pairing) |
| `--toward` | `auto` | where a real lamp turns: away from your face, or a place from -1 (left) to 1 (right) |
| `--colour`, `--level` | `red`, `2` | the ON AIR light |
| `--on-after`, `--off-after` | `2`, `5` | seconds before a call counts as started or over |

## Tests

```sh
uv pip install -e '.[test]' && pytest
```

The tests run without a lamp, on the SDK's fake bridge (and `lampos`' fake lamp when installed): the
order of privacy steps, the held pose, the light, visitors (one as the call ends too), the line after
a call, a line the lamp can't say, a mute lifted by a hand, stopping mid-call or mid-self-test, no lamp
at all, the lamp going away and coming back, turning away from your face, the relay and Call Mode on
the lamp (a call that lapses when the relay goes quiet), and that the program `deploy` stages imports
nothing but Python's standard library and `pai`.

## Known limits

- On `pai sim` the base doesn't turn (the simulated body ignores `toward`) and the mute is simulated.
- The turn aside is the body's reading `toward`, which Autonomous' body notes list as not yet run on a
  lamp, and it needs a body that knows its gaze. The body won't turn toward the side of the picture
  where it last saw a face, so `--toward auto` picks the other side; with no face seen it turns left.
  A real lamp may still only look down.
- Looking down, a real lamp's camera may miss someone standing beside the desk.
- Other skills could still speak during a call; muting the lamp's speaker too is next.

## What's next

- Calls on your **phone**, from the lamp's camera or a phone automation that flips `callmode/call`.
- Mute the lamp's **speaker** during a call too.
- Start Call Mode from your **calendar**, a minute before a meeting.

## License

MIT
