from __future__ import annotations

import hmac
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_from_directory, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from camera_yolo import (
    YoloUnavailableError,
    analyzed_image_filename,
    is_enabled as yolo_is_enabled,
    patterns_from_image_filename,
    run_detection,
)


camera_api = Blueprint("camera_api", __name__)
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_MULTIPART_OVERHEAD_BYTES = 64 * 1024


def _authorized() -> bool:
    username = os.environ.get("CAMERA_UPLOAD_USERNAME", "")
    password = os.environ.get("CAMERA_UPLOAD_PASSWORD", "")
    authorization = request.authorization
    return bool(
        username
        and password
        and authorization
        and authorization.type.lower() == "basic"
        and hmac.compare_digest(
            (authorization.username or "").encode(), username.encode()
        )
        and hmac.compare_digest(
            (authorization.password or "").encode(), password.encode()
        )
    )


@camera_api.errorhandler(RequestEntityTooLarge)
def request_too_large(_error: RequestEntityTooLarge):
    return jsonify({"error": "image exceeds 10 MiB limit"}), 413


@camera_api.get("/api/v1/camera/images")
def list_camera_images():
    try:
        limit = int(request.args.get("limit", "100"))
    except ValueError:
        return jsonify({"error": "limit must be an integer from 1 to 100"}), 400
    if limit < 1 or limit > 100:
        return jsonify({"error": "limit must be an integer from 1 to 100"}), 400

    directory = Path(os.environ.get("CAMERA_IMAGE_DIR", "/data/camera"))
    if not directory.is_dir():
        return jsonify({"images": []})

    image_paths = sorted(
        (
            path
            for path in directory.iterdir()
            if path.is_file()
            and not path.name.startswith(".")
            and path.suffix.lower() in {".jpg", ".jpeg"}
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )[:limit]
    images = [
        {
            "filename": path.name,
            "url": url_for("camera_api.get_camera_image", filename=path.name),
            "modifiedAt": datetime.fromtimestamp(
                path.stat().st_mtime, timezone.utc
            ).isoformat(timespec="seconds"),
            "sizeBytes": path.stat().st_size,
            "recognizedPatterns": patterns_from_image_filename(path.name),
            "recognitionAvailable": yolo_is_enabled(),
        }
        for path in image_paths
    ]
    return jsonify({"images": images})


@camera_api.post("/api/v1/camera/images/<filename>/recognize")
def recognize_camera_image(filename: str):
    if not yolo_is_enabled():
        return jsonify({"error": "YOLO inference is not enabled on this host"}), 503
    if (
        Path(filename).name != filename
        or filename.startswith(".")
        or Path(filename).suffix.lower() not in {".jpg", ".jpeg"}
    ):
        return jsonify({"error": "invalid image filename"}), 404

    directory = Path(os.environ.get("CAMERA_IMAGE_DIR", "/data/camera"))
    image_path = directory / filename
    if not image_path.is_file():
        return jsonify({"error": "image not found"}), 404

    temporary_path: Path | None = None
    destination: Path | None = None
    try:
        result = run_detection(image_path)
        result_filename = analyzed_image_filename(filename, result.patterns)
        destination = directory / result_filename
        with tempfile.NamedTemporaryFile(
            dir=directory, prefix=".yolo-", suffix=".jpg", delete=False
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(result.annotated_jpeg)
        temporary_path.replace(destination)
        temporary_path = None
        if destination != image_path:
            try:
                image_path.unlink()
            except OSError:
                destination.unlink(missing_ok=True)
                raise
    except YoloUnavailableError as error:
        current_app.logger.exception("YOLO model is unavailable")
        return jsonify({"error": str(error)}), 503
    except (OSError, RuntimeError) as error:
        current_app.logger.exception("Could not run YOLO on %s", filename)
        return jsonify({"error": str(error)}), 500
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    current_app.logger.info(
        "YOLO replaced terrace image %s with %s (%s)",
        filename,
        result_filename,
        ", ".join(result.patterns) if result.patterns else "no detections",
    )
    return jsonify(
        {
            "filename": result_filename,
            "recognizedPatterns": result.patterns,
            "url": url_for(
                "camera_api.get_camera_image", filename=result_filename
            ),
        }
    )


@camera_api.delete("/api/v1/camera/images")
def delete_camera_images():
    directory = Path(os.environ.get("CAMERA_IMAGE_DIR", "/data/camera"))
    if not directory.is_dir():
        return jsonify({"deleted": 0})

    deleted = 0
    try:
        for path in directory.iterdir():
            if (
                path.name.startswith(".")
                or path.suffix.lower() not in {".jpg", ".jpeg"}
                or not path.is_file()
            ):
                continue
            path.unlink()
            deleted += 1
    except OSError:
        current_app.logger.exception("Could not delete terrace camera images")
        return jsonify({"error": "could not delete all camera images"}), 500
    return jsonify({"deleted": deleted})


@camera_api.delete("/api/v1/camera/images/<filename>")
def delete_camera_image(filename: str):
    if (
        Path(filename).name != filename
        or filename.startswith(".")
        or Path(filename).suffix.lower() not in {".jpg", ".jpeg"}
    ):
        return jsonify({"error": "invalid image filename"}), 404

    image_path = Path(os.environ.get("CAMERA_IMAGE_DIR", "/data/camera")) / filename
    if not image_path.is_file():
        return jsonify({"error": "image not found"}), 404
    try:
        image_path.unlink()
    except OSError:
        current_app.logger.exception("Could not delete terrace camera image")
        return jsonify({"error": "could not delete camera image"}), 500
    return jsonify({"deleted": filename})


@camera_api.get("/api/v1/camera/images/<filename>")
def get_camera_image(filename: str):
    if (
        Path(filename).name != filename
        or filename.startswith(".")
        or Path(filename).suffix.lower() not in {".jpg", ".jpeg"}
    ):
        return jsonify({"error": "invalid image filename"}), 404
    directory = Path(os.environ.get("CAMERA_IMAGE_DIR", "/data/camera"))
    return send_from_directory(directory, filename, mimetype="image/jpeg")


@camera_api.post("/api/v1/camera/image")
def receive_camera_image():
    """Accept one authenticated JPEG upload from the terrace camera."""
    if not _authorized():
        response = jsonify({"error": "authentication required"})
        response.status_code = 401
        response.headers["WWW-Authenticate"] = 'Basic realm="HomeNodes camera upload"'
        return response

    upload = request.files.get("image")
    if upload is None or not upload.filename:
        return jsonify({"error": "multipart field 'image' is required"}), 400

    image = upload.stream.read(MAX_IMAGE_BYTES + 1)
    if len(image) > MAX_IMAGE_BYTES:
        return jsonify({"error": "image exceeds 10 MiB limit"}), 413
    if not image.startswith(b"\xff\xd8\xff"):
        return jsonify({"error": "uploaded file is not a JPEG image"}), 400

    directory = Path(os.environ.get("CAMERA_IMAGE_DIR", "/data/camera"))
    directory.mkdir(parents=True, exist_ok=True)
    original_name = secure_filename(upload.filename) or "capture.jpg"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    filename = f"{timestamp}_{uuid.uuid4().hex[:8]}_{original_name}"
    destination = directory / filename
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=directory, prefix=".camera-upload-", delete=False
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(image)
        temporary_path.replace(destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    current_app.logger.info("Saved terrace camera image to %s", destination)
    return jsonify({"status": "saved", "filename": filename}), 201
