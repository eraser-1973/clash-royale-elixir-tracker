"""Read-only provenance utilities and explicitly requested exclusive outputs."""
import hashlib
import json
from pathlib import Path


class ByteBudget:
    """Caller-approved output partition; no experiment limit default."""
    def __init__(self, maximum):
        if type(maximum) is not int or maximum <= 0:
            raise ValueError("explicit positive output budget required")
        self.maximum, self.used = maximum, 0

    def consume(self, count):
        if type(count) is not int or count < 0:
            raise ValueError("exact byte count required")
        if self.used + count > self.maximum:
            raise RuntimeError("OUTPUT_LIMIT_REACHED")
        self.used += count


def write_json_exclusive(path, value, budget=None):
    encoded = (json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    if budget is not None:
        budget.consume(len(encoded))
    with Path(path).open("xb") as stream:
        stream.write(encoded)


def file_reference(path):
    path = Path(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return dict(path=str(path.resolve()), sha256=digest.hexdigest(), byte_size=path.stat().st_size)


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate JSON field")
        result[k] = v
    return result


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique,
                      parse_constant=lambda s: (_ for _ in ()).throw(ValueError(s)))


def create_run_directory(path, root):
    path, root = Path(path), Path(root)
    resolved, allowed = path.resolve(), root.resolve()
    if not resolved.is_relative_to(allowed) or resolved == allowed:
        raise ValueError("run must be a child of approved output root")
    if path.is_symlink() or path.exists():
        raise FileExistsError(str(path))
    # Parent must already exist and have been separately approved.
    path.mkdir(exist_ok=False)
    return path
