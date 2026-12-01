"""Pilot adapter: do not replace real video times, crop geometry, or identity."""
import numpy as np
import pytest

from tools.vision.real_footage_pilot import (
    local_box, checked_video_ns, PilotRunner, read_frames,
)


def test_crop_conversion_is_translation_not_rescaling():
    assert local_box((668, 95, 1253, 965), (623, 0, 1298, 1200)) == (45, 95, 585, 870)
    with pytest.raises(ValueError):
        local_box((620, 0, 1253, 965), (623, 0, 1298, 1200))


def test_timestamp_uses_actual_decoder_ms_and_rejects_bad_order():
    assert checked_video_ns(83.333333, 50_000_000) == 83_333_333
    for value in (-1, float('nan'), float('inf'), 50.0):
        with pytest.raises(ValueError):
            checked_video_ns(value, 50_000_000)


def test_real_pipeline_without_templates_cannot_claim_a_card():
    runner = PilotRunner((0, 0, 100, 68), (2, 2, 98, 66))
    outputs = []
    patch = np.random.default_rng(71).integers(40, 230, (12, 12, 3), dtype=np.uint8)
    for index, ms in enumerate((0, 40, 80, 120, 160, 200, 240)):
        image = np.zeros((68, 100, 3), np.uint8)
        if ms:
            image[12:24, 12:24] = patch
        result, _ = runner.process(image, index, ms * 1_000_000)
        outputs.extend(result)
    assert outputs
    assert all(o.predicted_card_id is None and o.card_confidence == 0 for o in outputs)
    assert any(o.lifecycle_outcome == 'FINALIZED' for o in outputs)
    assert all(o.diagnostics['recognition']['reason'] == 'real_templates_unavailable'
               for o in outputs if o.lifecycle_outcome == 'FINALIZED')


def test_decoding_real_media_keeps_every_frame(tmp_path):
    import cv2
    path = tmp_path / 'clip.avi'
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 25, (32, 24))
    assert writer.isOpened()
    for value in (20, 40, 60):
        writer.write(np.full((24, 32, 3), value, np.uint8))
    writer.release()
    frames = list(read_frames(path))
    assert [f[0] for f in frames] == [0, 1, 2]
    assert [round(f[1]) for f in frames] == [0, 40, 80]
    assert all(f[2].shape == (24, 32, 3) for f in frames)
