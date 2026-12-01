"""Publish a NEW independent annotation package; refuse every existing directory."""
from __future__ import annotations

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil

from tools.annotation.gt_validator import load_source_index


def file_hash(path):
    h = sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def publish(destination, source_index, assets=(), verification=None):
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(destination)
    rows = load_source_index(source_index)
    source = Path(__file__).parent
    asset_hashes = {str(p): file_hash(p) for p in assets}
    destination.mkdir(parents=True, exist_ok=False)
    for p in (source / 'workflow').iterdir():
        if p.is_file():
            shutil.copyfile(p, destination / p.name)
    for name in ('gt_validator.py', 'annotation_viewer.py'):
        shutil.copyfile(source / name, destination / name)
    with (destination / 'source_timestamps.csv').open('x', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['frame_index', 'video_time_s'])
        writer.writerows(rows)
    if verification is not None:
        shutil.copyfile(verification, destination / 'verification.json')
    manifest = dict(schema_version=1, purpose='independent-human-annotation-preparation',
                    dataset_role='PILOT_DEVELOPMENT_NOT_HELD_OUT', gt_rows_created=0,
                    original_range_s=[135, 185], source_index_origin=str(source_index),
                    source_index_origin_sha256=file_hash(source_index), reused_assets=asset_hashes,
                    files={p.name: file_hash(p) for p in destination.iterdir() if p.is_file()})
    with (destination / 'workflow_manifest.json').open('x', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--source-index', type=Path, required=True)
    parser.add_argument('--asset', type=Path, action='append', default=[])
    parser.add_argument('--verification', type=Path)
    args = parser.parse_args()
    manifest = publish(args.output, args.source_index, args.asset, args.verification)
    print(json.dumps(dict(output=str(args.output), file_count=len(manifest['files'])+1,
                          gt_rows_created=0), ensure_ascii=False))


if __name__ == '__main__':
    main()
