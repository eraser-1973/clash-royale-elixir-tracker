# Clash Royale Elixir Tracker

Windows computer vision project for estimating an opponent's elixir from the game window in controlled matches. The app detects red-side deployments, groups observations across frames, and updates a local side panel and match timeline.

The current eight-card configuration covers Giant, Minions, Baby Dragon, Knight, Musketeer, Inferno Tower, Bomber, and Mini P.E.K.K.A.

The application associates deployment markers with nearby tracks, groups repeated observations into a single play, and updates estimated elixir from the resulting timeline. The repository includes the inference code needed for the pretrained detector. See the [eight-card setup and attribution](README-eight-card.md) for the checkpoint files and launch instructions.

## Windows development

Run from the repository root with Python 3.12 or later.

```powershell
python -m pip install -e ".[manual-mvp,dev]"
python -m cr_elixir_tracker.manual_mvp --config-dir configs
python -m pytest -q
```

These commands use the template-based MVP. The eight-card detector has its own runtime requirements.

## Project layout

- `src/cr_elixir_tracker/` contains capture, vision, deployment association, elixir calculation, audit storage, and UI code.
- `configs/` contains the card catalogs, rules, and example vision profiles.
- `tests/` contains automated unit and integration checks.
- The `diagnostics` branch preserves the earlier diagnostic tools, annotation utilities, and measurement preparation code with their corresponding tests.

Visual deployment cues provide an estimated play time. Evaluation of actual elixir deduction timing requires a recording with independently observable deduction times.
