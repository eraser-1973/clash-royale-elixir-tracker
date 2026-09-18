"""Static checks for architectural import-direction rules."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


DEFAULT_IMPORT_RULES: dict[str, set[str]] = {
    "cr_elixir_tracker.domain": {
        "PySide6",
        "cv2",
        "numpy",
        "mss",
        "sqlite3",
        "cr_elixir_tracker.application",
        "cr_elixir_tracker.persistence",
        "cr_elixir_tracker.ui",
        "cr_elixir_tracker.vision",
        "cr_elixir_tracker.workers",
        "cr_elixir_tracker.windows",
        "cr_elixir_tracker.evaluation",
    },
    "cr_elixir_tracker.vision": {
        "PySide6",
        "sqlite3",
        "cr_elixir_tracker.application",
        "cr_elixir_tracker.workers",
        "cr_elixir_tracker.persistence",
        "cr_elixir_tracker.ui",
    },
    "cr_elixir_tracker.application": {
        "PySide6",
        "cr_elixir_tracker.workers",
        "cr_elixir_tracker.windows",
        "cr_elixir_tracker.ui",
        "cr_elixir_tracker.persistence",
        "cr_elixir_tracker.evaluation",
    },
    "cr_elixir_tracker.ui": {
        "mss",
        "sqlite3",
        "cr_elixir_tracker.persistence.sqlite_store",
        "cr_elixir_tracker.windows.mss_capture",
        "cr_elixir_tracker.workers.vision",
    },
    "cr_elixir_tracker.application.runtime": {"cr_elixir_tracker.evaluation"},
    "cr_elixir_tracker.evaluation": {"PySide6", "cr_elixir_tracker.ui"},
}

@dataclass(frozen=True)
class ImportViolation:
    """A forbidden import, with source location evidence."""

    source_path: Path
    importing_module: str
    imported_name: str
    line_number: int


def check_import_boundaries(
    source_root: Path, rules: Mapping[str, set[str]]
) -> tuple[ImportViolation, ...]:
    """Return forbidden imports found in Python modules below ``source_root``."""
    violations: list[ImportViolation] = []

    for source_path in sorted(source_root.rglob("*.py")):
        importing_module = _module_name(source_root, source_path)
        importing_package = _package_name(source_root, source_path)
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        forbidden = _forbidden_imports(importing_module, rules)

        for node in sorted(
            ast.walk(tree),
            key=lambda item: (getattr(item, "lineno", -1), getattr(item, "col_offset", -1)),
        ):
            imported_names = _imported_names(node, importing_package)
            for imported_name in imported_names:
                if any(_is_same_or_child(imported_name, name) for name in forbidden):
                    violations.append(
                        ImportViolation(
                            source_path=source_path,
                            importing_module=importing_module,
                            imported_name=imported_name,
                            line_number=node.lineno,
                        )
                    )

    return tuple(violations)


def _module_name(source_root: Path, source_path: Path) -> str:
    parts = list(source_path.relative_to(source_root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _package_name(source_root: Path, source_path: Path) -> str:
    parts = list(source_path.relative_to(source_root).with_suffix("").parts)
    parts.pop()
    return ".".join(parts)


def _forbidden_imports(module_name: str, rules: Mapping[str, set[str]]) -> set[str]:
    return {
        forbidden
        for rule_module, forbidden_names in rules.items()
        if _is_same_or_child(module_name, rule_module)
        for forbidden in forbidden_names
    }


def _imported_names(node: ast.AST, importing_package: str) -> tuple[str, ...]:
    if isinstance(node, ast.Import):
        return tuple(alias.name for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        imported_module = _resolve_from_import(node, importing_package)
        if imported_module and node.module:
            return (imported_module,)
        if imported_module:
            return tuple(f"{imported_module}.{alias.name}" for alias in node.names)
    return ()


def _resolve_from_import(node: ast.ImportFrom, importing_package: str) -> str:
    if node.level == 0:
        return node.module or ""

    package_parts = importing_package.split(".") if importing_package else []
    parent_count = node.level - 1
    if parent_count > len(package_parts):
        return ""
    base = package_parts[: len(package_parts) - parent_count]
    if node.module:
        base.extend(node.module.split("."))
    return ".".join(base)


def _is_same_or_child(name: str, package: str) -> bool:
    return name == package or name.startswith(f"{package}.")
