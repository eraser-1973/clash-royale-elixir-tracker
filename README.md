# CR Tracker

CR Tracker estimates the opponent's elixir in controlled Clash Royale matches on Windows. It detects plays from the game window and displays the estimated balance alongside a timeline that you can review and correct.

## Set up on Windows

Download and extract the repository, or clone it. Keep the `configs/` and `models/` folders beside `Launch-Eight-Card.cmd`. Both detector files are included in `models/`:

- `cr-tracker-detector-1.pt`
- `cr-tracker-detector-2.pt`

Install Python 3.12 or 3.13. Open PowerShell in the project folder and run the following once:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[manual-mvp,model]"
```

## Track a match

1. Open the game in a 675 × 1200 window or centered in a 1920 × 1200 window with dark side bars.
2. Double-click `Launch-Eight-Card.cmd`, select the game window and click **Start** when the match opens. Keep the game visible.
3. Follow the estimated balance and play history in the side panel. Use the card buttons and review controls to correct the timeline.

The tracker uses the first visible deployment cue to estimate play time. It supports Giant, Minions, Baby Dragon, Knight, Musketeer, Inferno Tower, Bomber and Mini P.E.K.K.A. The [deck configuration](configs/cards.eight-card.yaml) lists their costs.

If you store the bundled detectors elsewhere, start the app from the project folder with `.\.venv\Scripts\python.exe -m cr_elixir_tracker --model-dir "D:\models"`. Startup verifies both files against their expected SHA-256 checksums.

## Run the tests

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[manual-mvp,model,dev]"
.\.venv\Scripts\python.exe -m pytest -q
```
