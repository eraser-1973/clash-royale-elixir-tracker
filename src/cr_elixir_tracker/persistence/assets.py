"""Immutable, content-addressed storage for optional diagnostic bytes."""

from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import tempfile


class AssetIntegrityError(ValueError):
    """Stored bytes disagree with their content-addressed reference."""


@dataclass(frozen=True, slots=True)
class AssetReference:
    relative_path: str
    sha256: str
    byte_length: int
    media_type: str


class AssetStore:
    """Store diagnostic assets outside the authoritative Audit database."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).absolute()

    @staticmethod
    def _relative_path(digest: str) -> str:
        return f"{digest[:2]}/{digest[2:4]}/{digest}"

    def _path(self, reference: AssetReference, *, create_parents: bool) -> Path:
        if type(reference) is not AssetReference:
            raise TypeError("reference must be AssetReference")
        digest = reference.sha256
        if (type(digest) is not str or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)):
            raise ValueError("asset digest must be lowercase SHA-256 hex")
        if (type(reference.byte_length) is not int or reference.byte_length < 0
                or type(reference.media_type) is not str or not reference.media_type):
            raise ValueError("asset length and media type must be valid")
        if reference.relative_path != self._relative_path(digest):
            raise ValueError("asset path must be its canonical relative SHA-256 path")

        if self.root.is_symlink():
            raise ValueError("asset root cannot be a symlink")
        if create_parents:
            self.root.mkdir(parents=True, exist_ok=True)
        directory = self.root
        for part in (digest[:2], digest[2:4]):
            directory = directory / part
            if directory.is_symlink():
                raise ValueError("asset path cannot cross a symlink")
            if create_parents:
                directory.mkdir(exist_ok=True)
            if directory.is_symlink():
                raise ValueError("asset path cannot cross a symlink")
        path = directory / digest
        if path.is_symlink():
            raise ValueError("asset path cannot be a symlink")
        return path

    @staticmethod
    def _verify(path: Path, reference: AssetReference) -> bytes:
        content = path.read_bytes()
        if (len(content) != reference.byte_length
                or sha256(content).hexdigest() != reference.sha256):
            raise AssetIntegrityError("stored asset length or SHA-256 mismatch")
        return content

    def put(self, content: bytes, media_type: str) -> AssetReference:
        if type(content) is not bytes:
            raise TypeError("asset content must be bytes")
        digest = sha256(content).hexdigest()
        reference = AssetReference(
            self._relative_path(digest), digest, len(content), media_type,
        )
        path = self._path(reference, create_parents=True)
        if path.exists():
            self._verify(path, reference)
            return reference

        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=path.parent, prefix=f".{digest}.", suffix=".tmp",
                delete=False,
            ) as temporary:
                temp_path = Path(temporary.name)
                temporary.write(content)
                temporary.flush()
                os.fsync(temporary.fileno())
            # A hard link publishes atomically and refuses to replace an existing asset.
            self._path(reference, create_parents=False)
            try:
                os.link(temp_path, path)
            except FileExistsError:
                self._verify(path, reference)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        return reference

    def read_verified(self, reference: AssetReference) -> bytes:
        path = self._path(reference, create_parents=False)
        return self._verify(path, reference)
