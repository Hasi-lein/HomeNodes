import base64
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from app import create_app
import app_cam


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


if __name__ == "__main__":
    unittest.main()
