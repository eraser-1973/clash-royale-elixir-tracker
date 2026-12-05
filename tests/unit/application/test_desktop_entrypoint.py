from pathlib import Path

import pytest

from cr_elixir_tracker.manual_mvp import main


def test_default_cli_requires_model_weights(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    configs = Path(__file__).resolve().parents[3] / "configs"
    assert main(["--config-dir", str(configs)]) == 2
    error = capsys.readouterr().err
    assert "cr-tracker-detector-1.pt" in error
    assert "--model-dir" in error


def test_cli_rejects_template_mode(tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        main(["--template-dir", str(tmp_path)])
    assert error.value.code == 2
    assert "--template-dir" in capsys.readouterr().err
