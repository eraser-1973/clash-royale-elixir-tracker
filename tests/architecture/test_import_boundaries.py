from pathlib import Path

import pytest

from tools.architecture.check_imports import DEFAULT_IMPORT_RULES, check_import_boundaries


@pytest.mark.architecture
def test_domain_cannot_import_ui_or_infrastructure(tmp_path: Path) -> None:
    """A domain import of framework or infrastructure code is reported."""
    module = tmp_path / "cr_elixir_tracker" / "domain" / "bad.py"
    module.parent.mkdir(parents=True)
    module.write_text(
        "import PySide6\nfrom cr_elixir_tracker.persistence import audit\n",
        encoding="utf-8",
    )

    violations = check_import_boundaries(
        tmp_path,
        {
            "cr_elixir_tracker.domain": {
                "PySide6",
                "cv2",
                "mss",
                "sqlite3",
                "cr_elixir_tracker.persistence",
                "cr_elixir_tracker.application",
            }
        },
    )

    assert [violation.imported_name for violation in violations] == [
        "PySide6",
        "cr_elixir_tracker.persistence.audit",
    ]


@pytest.mark.architecture
def test_current_source_tree_obeys_default_import_boundaries() -> None:
    """The committed source modules obey the project dependency direction."""
    source_root = Path(__file__).parents[2] / "src"

    assert check_import_boundaries(source_root, DEFAULT_IMPORT_RULES) == ()


@pytest.mark.architecture
def test_default_rules_forbid_vision_importing_domain(tmp_path: Path) -> None:
    module = tmp_path / "cr_elixir_tracker" / "vision" / "bad.py"
    module.parent.mkdir(parents=True)
    module.write_text(
        "from cr_elixir_tracker.domain import clock\n",
        encoding="utf-8",
    )

    violations = check_import_boundaries(tmp_path, DEFAULT_IMPORT_RULES)

    assert [violation.imported_name for violation in violations] == [
        "cr_elixir_tracker.domain.clock"
    ]


@pytest.mark.architecture
def test_default_rules_keep_vision_core_free_of_runtime_dependencies(tmp_path: Path) -> None:
    module = tmp_path / "cr_elixir_tracker" / "vision" / "bad.py"
    module.parent.mkdir(parents=True)
    module.write_text(
        "import queue\nimport threading\nimport mss\nimport sqlite3\n"
        "import PySide6\nfrom cr_elixir_tracker import application, evaluation, windows, workers, ui\n",
        encoding="utf-8",
    )

    violations = check_import_boundaries(tmp_path, DEFAULT_IMPORT_RULES)

    assert [violation.imported_name for violation in violations] == [
        "queue", "threading", "mss", "sqlite3", "PySide6",
        "cr_elixir_tracker.application", "cr_elixir_tracker.evaluation",
        "cr_elixir_tracker.windows", "cr_elixir_tracker.workers",
        "cr_elixir_tracker.ui",
    ]


@pytest.mark.architecture
def test_relative_imports_have_deterministic_location_evidence(tmp_path: Path) -> None:
    """Relative imports are resolved and violations are path/line ordered."""
    package = tmp_path / "cr_elixir_tracker"
    first = package / "domain" / "a.py"
    second = package / "domain" / "z.py"
    first.parent.mkdir(parents=True)
    first.write_text(
        "import cv20\nfrom ..application import service\nimport cv2.imgproc\n",
        encoding="utf-8",
    )
    second.write_text(
        "from cr_elixir_tracker.application import service\n",
        encoding="utf-8",
    )

    violations = check_import_boundaries(
        tmp_path,
        {
            "cr_elixir_tracker.domain": {
                "cv2",
                "cr_elixir_tracker.application",
            }
        },
    )

    assert [
        (violation.importing_module, violation.imported_name, violation.line_number)
        for violation in violations
    ] == [
        ("cr_elixir_tracker.domain.a", "cr_elixir_tracker.application.service", 2),
        ("cr_elixir_tracker.domain.a", "cv2.imgproc", 3),
        ("cr_elixir_tracker.domain.z", "cr_elixir_tracker.application.service", 1),
    ]


@pytest.mark.architecture
def test_relative_package_imports_cannot_bypass_boundaries(tmp_path: Path) -> None:
    """A relative package import is compared as its absolute package target."""
    module = tmp_path / "cr_elixir_tracker" / "domain" / "bad.py"
    module.parent.mkdir(parents=True)
    module.write_text("from .. import application\n", encoding="utf-8")

    violations = check_import_boundaries(
        tmp_path,
        {"cr_elixir_tracker.domain": {"cr_elixir_tracker.application"}},
    )

    assert [violation.imported_name for violation in violations] == [
        "cr_elixir_tracker.application"
    ]


@pytest.mark.architecture
def test_relative_imports_in_package_initializers_use_the_package_context(
    tmp_path: Path,
) -> None:
    """Package initializers resolve relative imports from their own package."""
    module = tmp_path / "cr_elixir_tracker" / "domain" / "__init__.py"
    module.parent.mkdir(parents=True)
    module.write_text("from ..application import service\n", encoding="utf-8")

    violations = check_import_boundaries(
        tmp_path,
        {"cr_elixir_tracker.domain": {"cr_elixir_tracker.application"}},
    )

    assert [violation.imported_name for violation in violations] == [
        "cr_elixir_tracker.application.service"
    ]


@pytest.mark.architecture
def test_from_import_children_cannot_bypass_boundaries(tmp_path: Path) -> None:
    """Forbidden children named by ``from`` imports are checked directly."""
    package = tmp_path / "cr_elixir_tracker"
    domain_module = package / "domain" / "bad.py"
    ui_module = package / "ui" / "bad.py"
    domain_module.parent.mkdir(parents=True)
    ui_module.parent.mkdir(parents=True)
    domain_module.write_text(
        "from cr_elixir_tracker import application as app, persistence, config\n"
        "from cr_elixir_tracker.application import runtime\n"
        "from cr_elixir_tracker.application import *\n",
        encoding="utf-8",
    )
    ui_module.write_text(
        "from cr_elixir_tracker.persistence import sqlite_store, assets\n"
        "from ..windows import mss_capture, hotkeys\n"
        "from ..workers import vision, persistence\n",
        encoding="utf-8",
    )

    violations = check_import_boundaries(tmp_path, DEFAULT_IMPORT_RULES)

    assert [
        (violation.importing_module, violation.imported_name, violation.line_number)
        for violation in violations
    ] == [
        ("cr_elixir_tracker.domain.bad", "cr_elixir_tracker.application", 1),
        ("cr_elixir_tracker.domain.bad", "cr_elixir_tracker.persistence", 1),
        ("cr_elixir_tracker.domain.bad", "cr_elixir_tracker.application.runtime", 2),
        ("cr_elixir_tracker.domain.bad", "cr_elixir_tracker.application", 3),
        (
            "cr_elixir_tracker.ui.bad",
            "cr_elixir_tracker.persistence.sqlite_store",
            1,
        ),
        ("cr_elixir_tracker.ui.bad", "cr_elixir_tracker.windows.mss_capture", 2),
        ("cr_elixir_tracker.ui.bad", "cr_elixir_tracker.workers.vision", 3),
    ]
