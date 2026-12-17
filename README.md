# Call Mode for Lamp

**When you take a call, your lamp closes its ears, looks away, and tells the room you're on air.**

An entry for the [#1 Lamp Hackathon](https://www.autonomous.ai/lamp-hackathon) (theme: *Lamp at Work*).

A smart lamp on your desk hears everything, including your calls. Call Mode makes it behave like a
polite colleague instead: the moment a call starts, it stops listening and steps back. When the call
ends, it turns back to you.

| When | The lamp |
|---|---|
| **A call starts** | Closes its microphone, looks down at the desk and turns away, and lights a soft red **ON AIR** for the people around you. It says nothing. |
| **Someone comes to your desk** | Shakes its head and brightens the ON AIR light for a few seconds, without making a sound, so nothing reaches your call. It notes the time. |
| **The call ends** | Lets the pose go, turns back, opens its microphone, nods, and says one line: *"Welcome back. That call took 23 minutes. Someone came by at 3:10 pm."* |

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

```sh
uv venv --python 3.12 .venv && . .venv/bin/activate
uv pip install -e .
pai sim                         # in a second terminal; paste the `export ROBOT=…` line it prints
pai mirror                      # watch the lamp in 3D
callmode run --keys             # press Enter to start a call, Enter again to end it
```

Play a visitor while a call is on:

```sh
pai pub humans/faces/tracked '{"faces":[{"id":"a","confidence":0.9},{"id":"b","confidence":0.9}]}'
```

`callmode doctor` shows your microphones, whether the lamp answers, and whether a real mute is possible.

## On a real lamp: a real mute

On `pai sim` the microphone mute is simulated, and Call Mode says so. On a real lamp, Call Mode
closes the lamp's own microphone through lamp-control, using the `lampos` SDK's `set_listening`:

```sh
uv pip install "git+https://github.com/autonomous-ai/physical-ai@main#subdirectory=os/crates/tasks/script-helper"
lamp pair 12345678 --pin <pin from the app> --host lamp-xxxx.local   # with the hear grant
callmode run --real-mute
```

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

## Options

| Option | Default | |
|---|---|---|
| `--detect mic\|manual` | `mic` on macOS | `manual`: only Enter or `callmode/call` |
| `--keys` | off | Enter starts and ends a call |
| `--real-mute` | off | close the real lamp's microphone (needs a pairing) |
| `--toward` | `-0.8` | where the lamp turns, -1 left to 1 right |
| `--colour`, `--level` | `red`, `2` | the ON AIR light |
| `--on-after`, `--off-after` | `2`, `5` | seconds before a call counts as started or over |

Other programs can read `callmode/state` (`{"in_call": true, "real_mute": false}`) on the lamp's bus.

## Tests

```sh
uv pip install -e '.[test]' && pytest
```

The tests run without a lamp, on the SDK's fake bridge and `lampos`' fake lamp: the order of
privacy steps, the held pose, the light, visitors, the line after a call, a mute lifted by a hand,
and stopping mid-call.

## What's next

- Calls on your **phone**, from the lamp's camera or a phone automation that flips `callmode/call`.
- Mute the lamp's **speaker** during a call too, so no proactive skill can talk over it.
- Start Call Mode from your **calendar**, a minute before a meeting.
