"""Prediction-blind original-video frame viewer; bookmarks are not GT labels."""
from __future__ import annotations

import argparse
from collections import OrderedDict
import csv
from datetime import datetime
from pathlib import Path
import time

import cv2
import numpy as np

try:
    from .gt_validator import load_source_index
except ImportError:  # Portable, standalone workflow folder.
    from gt_validator import load_source_index

VIDEO = Path(r'C:\Users\yurui\Videos\Captures\部落冲突：皇室战争 2026-10-16 21-04-10.mp4')


class FrameReader:
    """Bounded raw-frame cache; backwards misses rescan, never approximate VFR seeking."""
    def __init__(self, video, cache_size=24):
        self.video, self.cache_size = str(video), cache_size
        self.cap = cv2.VideoCapture(self.video)
        if not self.cap.isOpened():
            raise ValueError('Cannot open original video')
        self.next_index = 0
        self.cache = OrderedDict()

    def get(self, index):
        if index < 0:
            raise ValueError('negative source frame index')
        if index in self.cache:
            return self.cache[index]
        if index < self.next_index:
            self.cap.release()
            self.cap = cv2.VideoCapture(self.video)
            self.next_index = 0
        while self.next_index <= index:
            ok, frame = self.cap.read()
            if not ok:
                raise ValueError(f'Original decode failed at frame {self.next_index}')
            pts = self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
            self.cache[self.next_index] = pts, frame
            self.next_index += 1
            while len(self.cache) > self.cache_size:
                self.cache.popitem(last=False)
        return self.cache[index]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cap.release()


def save_bookmarks(path, rows):
    with Path(path).open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['original_frame_index', 'original_pts_s'])
        writer.writerows((i, f'{t:.9f}') for i, t in rows)


def render(frame, index, pts, marked):
    # Original full image, fitted for laptop screens. No classifier ROI or predictions.
    image = cv2.resize(frame, (960, 600), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((690, 960, 3), dtype=np.uint8)
    canvas[:600] = image
    lines = [f'Original frame={index}  PTS={pts:.9f}s  bookmarks={marked}',
             'SPACE play/pause | N next | B previous | E bookmark (pause first)',
             'J back 1s | L forward 1s | Q save bookmarks and exit (no GT labels)']
    for y, text in zip((623, 649, 675), lines):
        cv2.putText(canvas, text, (10, y), cv2.FONT_HERSHEY_SIMPLEX, .55, (255, 255, 255), 1)
    return canvas


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', type=Path, default=VIDEO)
    parser.add_argument('--source-index', type=Path, default=Path(__file__).with_name('source_timestamps.csv'))
    parser.add_argument('--bookmarks', type=Path)
    parser.add_argument('--smoke-test', action='store_true', help='Show one frame then close without annotation')
    args = parser.parse_args()
    source = load_source_index(args.source_index)
    frames = [(i, float(t)) for i, t in source if 135 <= t < 185]
    # Context frames on either side are available with B/N, but cannot be bookmarked.
    first = next(j for j, (_, t) in enumerate(source) if t >= 135)
    pos, bookmarks, playing = first, [], False
    output = args.bookmarks or Path(__file__).with_name('bookmarks_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.csv')
    if output.exists():
        raise FileExistsError(output)
    title = 'Independent annotation - original PTS - no predictions'
    cv2.namedWindow(title, cv2.WINDOW_AUTOSIZE)
    try:
        with FrameReader(args.video) as reader:
            while True:
                i, expected = source[pos]
                tick = time.monotonic()
                pts, frame = reader.get(i)
                if abs(pts-float(expected)) > .00001:
                    raise ValueError(f'Source PTS mismatch: frame {i}: decoded={pts}, manifest={expected}')
                cv2.imshow(title, render(frame, i, pts, len(bookmarks)))
                if args.smoke_test:
                    cv2.waitKey(800)
                    print(f'SMOKE_OK original_frame={i} pts={pts:.9f} segment_frames={len(frames)}')
                    break
                duration = float(source[min(pos+1, len(source)-1)][1]-expected)
                wait_ms = max(1, round((duration-(time.monotonic()-tick))*1000)) if playing else 30
                key = cv2.waitKey(wait_ms) & 0xFF
                if key in (ord('q'), 27) or cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) < 1:
                    break
                if key == ord(' '):
                    playing = not playing
                if key in (ord('n'), ord('b'), ord('j'), ord('l')):
                    playing = False
                    delta = {ord('n'): 1, ord('b'): -1, ord('j'): -30, ord('l'): 30}[key]
                    pos = max(0, min(len(source)-1, pos+delta))
                elif key == ord('e'):
                    playing = False
                    if 135 <= pts < 185 and (i, pts) not in bookmarks:
                        bookmarks.append((i, pts))
                        print(f'BOOKMARK frame={i}, original_pts_s={pts:.9f}', flush=True)
                elif playing:
                    if pos+1 >= len(source) or source[pos+1][1] >= 185:
                        playing = False
                    else:
                        pos += 1
    finally:
        cv2.destroyAllWindows()
        if bookmarks:
            save_bookmarks(output, bookmarks)
            print(f'Manual bookmarks saved: {output}. These are NOT GT labels.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
