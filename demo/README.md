# The demo

`run_demo.py` plays the demo's cues on a lamp, real or simulated, so every take has the same timing:
the call starts, someone comes to the desk 10 s later, and the call ends at 22 s. They are what a
real lamp would sense by itself: a call on your Mac, and a second face at the desk.

```sh
pai sim                                  # terminal 1; export the ROBOT it prints in the others
pai mirror                               # terminal 2: the lamp in 3D, to record
callmode run --detect manual             # terminal 3
python demo/run_demo.py --auto           # terminal 4: the cues on time; leave out --auto to press Enter for each
```

What to expect, in seconds after the call starts:

| s | The lamp |
|---|---|
| 0 | microphone closed, red ON AIR, head down at the desk |
| 12 | sees the visitor (two faces for 1.5 s): a silent head shake, a brighter ON AIR |
| 22 | the call ends: light and pose let go, microphone open, then a nod |
| 25 | *"Welcome back. Someone came by at 4:15 pm."*, over by 29 |

`docs/demo.gif` and `docs/demo.mp4` are one uncut take of this, recorded from Mirror.
