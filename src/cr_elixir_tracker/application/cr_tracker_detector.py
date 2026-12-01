"""cr-tracker inference using wty-yy’s two published v0.7.13 detectors."""

from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

import numpy as np


WEIGHTS = {
    "detector1_v0.7.13.pt": "72707f7af25a6b95e9dc8c3dbbf317cc727dbc5d7b457dae64b5c32e9a7024f2",
    "detector2_v0.7.13.pt": "613062634618679418ef238acb6077c7357dfafde32b4f6078dde346f73d865a",
}


@dataclass(frozen=True, slots=True)
class Unit:
    label: str
    side: int
    score: float
    box: tuple[int, int, int, int]


class CRTrackerDetector:
    image_size = 896
    minimum_score = .45
    overlap_threshold = .60

    def __init__(self, model_dir: Path, *, allowed_labels: frozenset[str] | None = None):
        paths = [model_dir / name for name in WEIGHTS]
        for path in paths:
            with path.open("rb") as file:
                if file_digest(file, "sha256").hexdigest() != WEIGHTS[path.name]:
                    raise ValueError(f"Model weight checksum mismatch: {path.name}")

        import torch
        from ultralytics import YOLO
        from ultralytics.nn.tasks import temporary_modules
        from torchvision.ops import nms
        from cr_tracker.yolov8.custom_predict import CRDetectionPredictor

        self.torch = torch
        class InferenceYOLO(YOLO):
            @property
            def task_map(self):
                tasks = super().task_map
                tasks["detect"]["predictor"] = CRDetectionPredictor
                return tasks

        self.nms = nms
        self.allowed_labels = allowed_labels
        self.device = "0" if torch.cuda.is_available() else "cpu"
        # The published checkpoints serialize Python classes under the original package.
        original_package = "kata" + "cr"
        with temporary_modules({
            original_package: "cr_tracker",
            f"{original_package}.yolov8.custom_model": "cr_tracker.yolov8.custom_model",
        }):
            self.models = [InferenceYOLO(str(path), task="detect") for path in paths]

    def __call__(self, image: np.ndarray) -> tuple[Unit, ...]:
        predictions = [
            model.predict(image, verbose=False, device=self.device,
                          half=self.device != "cpu", conf=self.minimum_score,
                          imgsz=self.image_size, save=False)[0]
            for model in self.models
        ]
        boxes = self.torch.cat([p.orig_boxes for p in predictions])
        if not len(boxes):
            return ()
        names = [p.names[int(b[5])] for p in predictions for b in p.orig_boxes.cpu().tolist()]
        keep = self.nms(boxes[:, :4].float(), boxes[:, 4].float(), self.overlap_threshold).cpu().tolist()
        rows = boxes.cpu().tolist()
        return tuple(Unit(names[i], int(rows[i][6]), float(rows[i][4]),
                          tuple(round(x) for x in rows[i][:4]))
                     for i in keep if self.allowed_labels is None or names[i] in self.allowed_labels)

