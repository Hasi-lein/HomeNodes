import base64
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import create_app
import app_cam
from camera_yolo import (
    DetectionResult,
    YoloUnavailableError,
    analyzed_image_filename,
)
import camera_yolo


class CameraUploadTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.image_directory = Path(self.temporary_directory.name) / "camera"
        self.environment = patch.dict(
            os.environ,
            {
                "CAMERA_UPLOAD_USERNAME": "camera-user",
                "CAMERA_UPLOAD_PASSWORD": "camera-password",
                "CAMERA_IMAGE_DIR": str(self.image_directory),
            },
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.app = create_app(
            str(Path(self.temporary_directory.name) / "readings.jsonl")
        )
        self.client = self.app.test_client()
        self.addCleanup(self.temporary_directory.cleanup)
        encoded_credentials = base64.b64encode(
            b"camera-user:camera-password"
        ).decode("ascii")
        self.auth_headers = {"Authorization": f"Basic {encoded_credentials}"}

    def test_saves_authenticated_jpeg_upload(self):
        image = b"\xff\xd8\xff" + b"jpeg-data"

        response = self.client.post(
            "/api/v1/camera/image",
            data={"image": (BytesIO(image), "../../terrace.jpg")},
            headers=self.auth_headers,
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201)
        result = response.get_json()
        self.assertEqual(result["status"], "saved")
        self.assertTrue(result["filename"].endswith("_terrace.jpg"))
        self.assertEqual(
            (self.image_directory / result["filename"]).read_bytes(), image
        )
        self.assertEqual(
            sorted(path.name for path in self.image_directory.iterdir()),
            [result["filename"]],
        )
        listing = self.client.get("/api/v1/camera/images?limit=1")
        self.assertEqual(listing.status_code, 200)
        images = listing.get_json()["images"]
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["filename"], result["filename"])
        self.assertFalse(images[0]["recognitionAvailable"])
        image_response = self.client.get(images[0]["url"])
        self.assertEqual(image_response.status_code, 200)
        self.assertEqual(image_response.data, image)
        image_response.close()

    def test_rejects_missing_or_invalid_credentials(self):
        for headers in ({}, {"Authorization": "Basic dXNlcjpwYXNz"}):
            with self.subTest(headers=headers):
                response = self.client.post(
                    "/api/v1/camera/image",
                    data={"image": (BytesIO(b"\xff\xd8\xffjpeg"), "cam.jpg")},
                    headers=headers,
                    content_type="multipart/form-data",
                )
                self.assertEqual(response.status_code, 401)

    def test_rejects_non_jpeg_upload(self):
        response = self.client.post(
            "/api/v1/camera/image",
            data={"image": (BytesIO(b"not-a-jpeg"), "cam.jpg")},
            headers=self.auth_headers,
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(self.image_directory.glob("*")), [])

    def test_rejects_oversized_image(self):
        with patch.object(app_cam, "MAX_IMAGE_BYTES", 4):
            response = self.client.post(
                "/api/v1/camera/image",
                data={"image": (BytesIO(b"\xff\xd8\xffdata"), "cam.jpg")},
                headers=self.auth_headers,
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 413)
        self.assertEqual(list(self.image_directory.glob("*")), [])

    def test_rejects_invalid_gallery_limit_and_filename(self):
        for url in (
            "/api/v1/camera/images?limit=0",
            "/api/v1/camera/images?limit=101",
            "/api/v1/camera/images?limit=not-a-number",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(
            self.client.get("/api/v1/camera/images/../secret.jpg").status_code,
            404,
        )

    def test_deletes_one_image_without_affecting_other_files(self):
        image_path = self.image_directory / "terrace.jpg"
        image_path.parent.mkdir(parents=True)
        image_path.write_bytes(b"\xff\xd8\xffjpeg")
        other_image = self.image_directory / "keep.jpeg"
        other_image.write_bytes(b"\xff\xd8\xffjpeg")
        other_file = self.image_directory / "keep.txt"
        other_file.write_text("keep")

        response = self.client.delete("/api/v1/camera/images/terrace.jpg")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"deleted": "terrace.jpg"})
        self.assertFalse(image_path.exists())
        self.assertTrue(other_image.exists())
        self.assertTrue(other_file.exists())

    def test_rejects_delete_for_invalid_or_missing_image(self):
        self.image_directory.mkdir(parents=True)
        for filename in ("../secret.jpg", ".hidden.jpg", "not-an-image.txt"):
            with self.subTest(filename=filename):
                response = self.client.delete(
                    f"/api/v1/camera/images/{filename}"
                )
                self.assertEqual(response.status_code, 404)
        self.assertEqual(
            self.client.delete("/api/v1/camera/images/missing.jpg").status_code,
            404,
        )

    def test_deletes_all_jpegs_but_preserves_other_files(self):
        self.image_directory.mkdir(parents=True)
        (self.image_directory / "one.jpg").write_bytes(b"\xff\xd8\xffjpeg")
        (self.image_directory / "two.JPEG").write_bytes(b"\xff\xd8\xffjpeg")
        (self.image_directory / "notes.txt").write_text("keep")
        (self.image_directory / ".hidden.jpg").write_bytes(b"\xff\xd8\xffjpeg")

        response = self.client.delete("/api/v1/camera/images")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"deleted": 2})
        self.assertEqual(
            sorted(path.name for path in self.image_directory.iterdir()),
            [".hidden.jpg", "notes.txt"],
        )

    def test_runs_yolo_and_replaces_image_with_annotated_result(self):
        self.image_directory.mkdir(parents=True)
        original = self.image_directory / "terrace.jpg"
        original.write_bytes(b"\xff\xd8\xfforiginal")
        annotated = b"\xff\xd8\xffannotated"

        with patch.object(
            app_cam,
            "run_detection",
            return_value=DetectionResult(annotated, ["person", "traffic light"]),
        ), patch.object(app_cam, "yolo_is_enabled", return_value=True):
            response = self.client.post("/api/v1/camera/images/terrace.jpg/recognize")

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(
            result["recognizedPatterns"], ["person", "traffic light"]
        )
        self.assertIn("__yolo__person__traffic-light.jpg", result["filename"])
        self.assertFalse(original.exists())
        self.assertEqual(
            (self.image_directory / result["filename"]).read_bytes(), annotated
        )
        listing = self.client.get("/api/v1/camera/images").get_json()["images"]
        self.assertEqual(listing[0]["recognizedPatterns"], ["Person", "Traffic Light"])

    def test_returns_service_unavailable_if_yolo_is_missing(self):
        self.image_directory.mkdir(parents=True)
        original = self.image_directory / "terrace.jpg"
        original.write_bytes(b"\xff\xd8\xfforiginal")
        with patch.object(app_cam, "yolo_is_enabled", return_value=True), patch.object(
            app_cam,
            "run_detection",
            side_effect=YoloUnavailableError("YOLO is unavailable"),
        ):
            response = self.client.post(
                "/api/v1/camera/images/terrace.jpg/recognize"
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error"], "YOLO is unavailable")
        self.assertEqual(original.read_bytes(), b"\xff\xd8\xfforiginal")

    def test_recognition_is_disabled_by_default(self):
        response = self.client.post(
            "/api/v1/camera/images/missing.jpg/recognize"
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.get_json()["error"],
            "YOLO inference is not enabled on this host",
        )

    def test_analyzed_filename_limits_pattern_suffix_and_replaces_it(self):
        filename = analyzed_image_filename(
            "capture__yolo__old-label.jpg",
            ["person", "car", "dog", "cat", "bird", "traffic light"],
        )
        self.assertEqual(
            filename,
            "capture__yolo__person__car__dog__cat__bird__and-1-more.jpg",
        )
        self.assertEqual(
            analyzed_image_filename("capture.jpg", []),
            "capture__yolo__no-detections.jpg",
        )

    def test_yolo_detection_returns_class_names_and_annotated_jpeg(self):
        boxes = SimpleNamespace(
            cls=SimpleNamespace(tolist=lambda: [1.0, 0.0, 1.0])
        )
        result = SimpleNamespace(
            boxes=boxes,
            names={0: "person", 1: "car"},
            plot=lambda: "annotated-frame",
        )
        model = SimpleNamespace(
            predict=lambda **_kwargs: [result]
        )
        encoded_jpeg = SimpleNamespace(tobytes=lambda: b"\xff\xd8\xffannotated")
        cv2 = SimpleNamespace(
            imencode=lambda extension, frame: (
                True,
                encoded_jpeg,
            )
            if extension == ".jpg" and frame == "annotated-frame"
            else (False, None)
        )

        with patch.object(camera_yolo, "_model", model):
            with patch.dict(os.environ, {"YOLO_ENABLED": "true"}):
                with patch.dict("sys.modules", {"cv2": cv2}):
                    detection = camera_yolo.run_detection(Path("image.jpg"))

        self.assertEqual(detection.patterns, ["car", "person"])
        self.assertEqual(detection.annotated_jpeg, b"\xff\xd8\xffannotated")


if __name__ == "__main__":
    unittest.main()
