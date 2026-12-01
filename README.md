# cr-tracker

Automatically estimate the opponent's Elixir from a Clash Royale game window on Windows. Select the game window and start at the beginning of a controlled match. cr-tracker detects opponent deployments, charges the card cost once per recognized play, and shows the running estimate and play history.

| Supported cards | Elixir cost |
| --- | ---: |
| Giant | 5 |
| Minions | 3 |
| Baby Dragon | 4 |
| Knight | 3 |
| Musketeer | 4 |
| Inferno Tower | 5 |
| Bomber | 2 |
| Mini P.E.K.K.A | 4 |

## Start automatic tracking

1. Install Python 3.12 or 3.13 on Windows. From the repository root, install the desktop and model dependencies.

   ```powershell
   python -m pip install -e ".[manual-mvp,model]"
   New-Item -ItemType Directory -Force models
   ```

2. Download [detector1_v0.7.13.pt](https://drive.google.com/file/d/1DMD-EYXa1qn8lN4JjPQ7UIuOMwaqS5w_/view?usp=drive_link) and [detector2_v0.7.13.pt](https://drive.google.com/file/d/1yEq-6liLhs_pUfipJM1E-tMj6l4FSbxD/view?usp=drive_link) and place both files under `models/`. Keep the filenames shown above. The detectors are published by [wty-yy](https://github.com/wty-yy), and the vendored inference code includes its [MIT license](src/cr_tracker/LICENSE).

3. Open the game client in a supported window size, **675 × 1200** or **1920 × 1200** with the game centered in the letterbox. Start cr-tracker from the repository root.

   ```powershell
   python -m cr_elixir_tracker
   ```

4. Select the game window, click **Start** at match opening, and keep the game visible. Recognized plays appear in the timeline and update the estimate automatically. The card buttons and review controls let you correct missed or uncertain detections.

The default startup loads both weight files and checks their SHA-256 checksums and class coverage. Pass `--model-dir "D:\path\to\weights"` if you keep them outside `models/`. Deployment timing is estimated from visible cues, and match time starts when you click **Start**.

## Development

```powershell
python -m pip install -e ".[manual-mvp,model,dev]"
python -m pytest -q
```

- [Eight-card configuration](configs/cards.eight-card.yaml)
- [Model loading and inference](src/cr_elixir_tracker/application/cr_tracker_detector.py)
- [Deployment association](src/cr_elixir_tracker/application/cr_tracker_vision.py)
