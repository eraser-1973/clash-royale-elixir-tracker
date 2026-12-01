# Third-party notices

The optional pretrained detection mode integrates [KataCR by wty-yy](https://github.com/wty-yy/KataCR), using the upstream predictor from commit `36ceb9fcfbd117c2ce3d97eacee435c1898eb7b8` and the authors' v0.7.13 detector weights. See the [upstream MIT license](https://github.com/wty-yy/KataCR/blob/36ceb9fcfbd117c2ce3d97eacee435c1898eb7b8/LICENSE). The upstream source and weights are obtained separately. The local adapter checks weight integrity before loading.

Prepare a working upstream inference environment, make the upstream source importable, and place `detector1_v0.7.13.pt` and `detector2_v0.7.13.pt` in the same directory. In that environment, run from the repository root.

```powershell
$env:PYTHONPATH = "src;C:\path\to\upstream"
python -B -m cr_elixir_tracker.manual_mvp --config-dir configs --katacr-model-dir "C:\path\to\weights"
```

Included template crops are derived from recorded Clash Royale gameplay. Clash Royale and its visual assets belong to Supercell.
