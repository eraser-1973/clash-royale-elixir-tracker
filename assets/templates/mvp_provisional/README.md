# Phase 2 provisional recognition assets

The manifest records the 24 primary-crop sources, their original video, frame
index, PTS, source and template SHA256, and the transform. The seven cards with
TOP_RED evidence use 20 confirmed red crops. Four Goblins crops come from
BOTTOM_BLUE and carry PROVISIONAL_CROSS_SIDE. UNKNOWN, rejected candidates and
Goblin Gang were excluded. These labels are development inputs. No independent
accuracy, recall, or readiness metric was measured on the source recording.

Start from the worktree root with the existing manual MVP entry point:

~~~powershell
.\.venv\Scripts\python.exe -m cr_elixir_tracker.manual_mvp
~~~

If the existing optional Qt package is absent, the owner can install it separately
using the existing extra:

~~~powershell
.\.venv\Scripts\python.exe -m pip install ".[manual-mvp]"
~~~

Live capture uses Win32 GDI and does not require an MSS install. Select an
uncovered game client and start at match onset. Supported physical client
layouts are the 675 × 1200 portrait viewport and the centered portrait viewport
with dark side bars in a 1920 × 1200 client. A 1080-pixel-tall desktop cannot fit
either configured layout at native scale. Keep the panel beside the game.
Choosing Manual only uses the existing manual flow.

Capture and Vision use one frame slot. A closed, minimized, moved during grab,
occluded or incompatible client stops capture. The live estimate is withheld
until a frame is processed and withdrawn on a fault. End freezes the application
match snapshot. The clock remains manual.

Vision is restricted to the upper battlefield interior. Static tower areas and
the river boundary are excluded. These masks can miss a legitimate overlapping
deployment and can admit other moving units or effects. Grouping conservatively
combines close observations and suppresses nearby short-term rearm. Rapid
distinct plays can be grouped, and a separated or late retrack can still need
manual rejection. Use the suggestion's manual selector for an unknown card at
the detected onset. For a missed distinct play, use the manual card buttons
and edit its time if necessary. A Goblins cross-side match stays unresolved
until a human identifies it. Check the game before confirming any suggestion.

