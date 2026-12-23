from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path


MODEL_NAME = os.environ.get("YOLO_MODEL", "yolo26n.pt")
MAX_FILENAME_PATTERNS = 5


def is_enabled() -> bool:
    return os.environ.get("YOLO_ENABLED", "false").casefold() == "true"


class YoloUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class DetectionResult:
    annotated_jpeg: bytes
    patterns: list[str]


_model = None
_model_lock = threading.Lock()
_inference_lock = threading.Lock()


def _get_model():
    global _model
    if not is_enabled():
        raise YoloUnavailableError(
            "YOLO is disabled; enable the yolo build target on a suitable host"
        )
    if _model is None:
        with _model_lock:
            if _model is None:
                try:
                    from ultralytics import YOLO
                except ImportError as error:
                    raise YoloUnavailableError(
                        "Ultralytics is unavailable; the Pi needs a 64-bit OS "
                        "and the YOLO dependencies installed"
                    ) from error
                try:
                    _model = YOLO(MODEL_NAME)
                except Exception as error:
                    raise YoloUnavailableError(
                        f"Could not load the YOLO model {MODEL_NAME}"
                    ) from error
    return _model


def run_detection(image_path: Path) -> DetectionResult:
    model = _get_model()
    try:
        with _inference_lock:
            result = model.predict(
                source=str(image_path), conf=0.25, verbose=False
            )[0]
        class_ids = {
            int(class_id) for class_id in result.boxes.cls.tolist()
        } if result.boxes is not None else set()
        patterns = sorted(
            {
                str(result.names[class_id])
                for class_id in class_ids
                if class_id in result.names
            },
            key=str.casefold,
        )
        import cv2

        encoded, jpeg = cv2.imencode(".jpg", result.plot())
        if not encoded:
            raise RuntimeError("Could not encode the annotated image as JPEG")
    except Exception as error:
        raise RuntimeError("YOLO could not analyze this image") from error
    return DetectionResult(jpeg.tobytes(), patterns)


def analyzed_image_filename(filename: str, patterns: list[str]) -> str:
    image_path = Path(filename)
    original_stem = image_path.stem.split("__yolo__", maxsplit=1)[0]
    safe_patterns = [
        re.sub(r"[^a-z0-9]+", "-", pattern.casefold()).strip("-")[:24]
        for pattern in patterns[:MAX_FILENAME_PATTERNS]
    ]
    safe_patterns = [pattern for pattern in safe_patterns if pattern]
    if not safe_patterns:
        safe_patterns = ["no-detections"]
    if len(patterns) > MAX_FILENAME_PATTERNS:
        safe_patterns.append(f"and-{len(patterns) - MAX_FILENAME_PATTERNS}-more")
    return f"{original_stem}__yolo__{'__'.join(safe_patterns)}{image_path.suffix.lower()}"


def patterns_from_image_filename(filename: str) -> list[str]:
    stem = Path(filename).stem
    if "__yolo__" not in stem:
        return []
    suffix = stem.split("__yolo__", maxsplit=1)[1]
    if suffix == "no-detections":
        return []
    patterns = []
    for pattern in suffix.split("__"):
        if pattern.startswith("and-") and pattern.endswith("-more"):
            continue
        patterns.append(pattern.replace("-", " ").title())
    return patterns
