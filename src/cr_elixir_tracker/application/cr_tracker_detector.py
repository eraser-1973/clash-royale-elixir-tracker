

from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path

import numpy as np


WEIGHTS = {
    "cr-tracker-detector-1.pt": "ae6abfede2a2d00da3b08d61d5ac6b20a017c43d0c400fade3f3e6a16a657652",
    "cr-tracker-detector-2.pt": "c1ab2d07bd96ddb6cf8f3ba14418273af0c82ade88878d3dc5e0ed1c90a314e6",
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

