from pathlib import Path
import cv2
import json
import numpy as np
import pytest

from cr_elixir_tracker.application.live_vision import LiveVision, make_pipeline
from cr_elixir_tracker.capture.client import ClientFrame

ROOT = Path(__file__).resolve().parents[3] / "assets/templates/mvp_red_objects"


@pytest.mark.parametrize("card_id", ["bomber", "goblins", "giant", "musketeer", "minions", "mini_pekka", "cannon", "baby_dragon"])
def test_complete_object_is_named_once_even_if_only_its_edge_moves(card_id):
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    entry = next(c for c in manifest["cards"] if c["card_id"] == card_id)["templates"][0]
    x1, y1, x2, y2 = entry["bbox_xyxy_half_open"]
    gray = cv2.imdecode(np.frombuffer((ROOT / entry["path"]).read_bytes(), np.uint8), 0)
    sprite = cv2.cvtColor(cv2.resize(gray, (x2-x1, y2-y1)), cv2.COLOR_GRAY2BGR)
    live = LiveVision(make_pipeline((675,1200), ROOT), "unit", 1, 0)
    named = []
    for seq in range(26):
        image = np.full((1200,675,3), 120, np.uint8)
        if seq >= 2:
            y, x = 320, 228 + seq // 3
            image[y:y+sprite.shape[0],x:x+sprite.shape[1]] = sprite
        evidence, reviews = live.process_audit(ClientFrame(image, seq, seq*100_000_000))
        named.extend(s.card_id for s in reviews if s.card_id)
    assert named == [card_id]


def test_empty_arena_never_suggests_a_card():
    live = LiveVision(make_pipeline((675,1200), ROOT), "unit", 1, 0)
    image = np.full((1200,675,3), 120, np.uint8)
    assert all(not live.process(ClientFrame(image, i, i*100_000_000)) for i in range(12))


def test_same_moving_object_after_a_short_animation_gap_is_reported_once():
    root = json.loads((ROOT / "manifest.json").read_bytes())
    entry = next(c for c in root["cards"] if c["card_id"] == "mini_pekka")["templates"][0]
    x1, y1, x2, y2 = entry["bbox_xyxy_half_open"]
    pixels = cv2.imdecode(np.frombuffer((ROOT / entry["path"]).read_bytes(), np.uint8), 1)
    sprite = cv2.resize(pixels, (x2-x1, y2-y1))
    live = LiveVision(make_pipeline((675,1200), ROOT), "motion", 1, 0)
    named = []
    for i in range(28):
        frame = np.full((1200,675,3), 120, np.uint8)
        if 2 <= i <= 4 or 12 <= i <= 16:
            y = 260+5*i
            frame[y:y+sprite.shape[0], 228:228+sprite.shape[1]] = sprite
        named.extend(s.card_id for s in live.process(ClientFrame(frame,i,i*100_000_000)) if s.card_id)
    assert named == ["mini_pekka"]

