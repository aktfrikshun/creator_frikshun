from io import BytesIO

from flask import Flask
from PIL import Image
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from frikshun_creator.model_submissions import bp
from frikshun_creator.routes import bp as creator_bp


def form(*photos):
    return {
        "name": "Model Name", "email": "model@example.com",
        "permission": "yes", "photos": list(photos),
    }



class ModelSubmissionsTest(unittest.TestCase):
    def setUp(self):
        uploads = TemporaryDirectory()
        self.addCleanup(uploads.cleanup)
        tmp_path = Path(uploads.name)
        app = Flask(__name__, template_folder="../templates")
        app.config.update(
            TESTING=True, SECRET_KEY="test", MODEL_SUBMISSION_DIR=tmp_path,
            CREATOR_AUTH_REQUIRED=False, GOOGLE_ALLOWED_EMAILS="reviewer@example.com",
        )
        app.register_blueprint(creator_bp)
        app.register_blueprint(bp)
        self.client = app.test_client()


    def test_explicit_public_gate_closed(self):
        self.client.application.config["MODEL_SUBMISSION_PUBLIC_ENABLED"] = False
        self.assertEqual(self.client.get("/model-photo-upload").status_code, 404)
        self.assertEqual(self.client.post("/model-photo-upload").status_code, 404)

    def test_public_upload_and_private_original_download(self):
        client = self.client
        photo = BytesIO()
        Image.new("RGB", (3000, 2000)).save(photo, "JPEG")
        original = photo.getvalue()
        photo.seek(0)

        response = client.post("/model-photo-upload", data=form((photo, "portrait.jpeg")))
        assert response.status_code == 303
        with client.session_transaction() as browser:
            receipt = browser["model_submission_receipt"]
        assert b"Photos received" in client.get(response.location).data
        assert b"Photos received" not in client.get(f"/model-photo-upload?received={receipt}").data

        download = f"/model-photo-inbox/{receipt}/1"
        assert client.get(download).status_code == 303
        with client.session_transaction() as browser:
            browser["creator_user"] = {"email": "outsider@example.com"}
        assert client.get("/model-photo-inbox").status_code == 303
        with client.session_transaction() as browser:
            browser["creator_user"] = {"email": "reviewer@example.com"}
        inbox = client.get("/model-photo-inbox")
        assert b"3000" in inbox.data
        assert download.encode() in inbox.data
        with client.get(download) as response:
            assert response.data == original
            assert response.headers["Content-Disposition"].startswith("attachment")
            assert response.headers["Cache-Control"] == "no-store"
        assert client.get(f"/model-photo-inbox/{receipt}/2").status_code == 404


    def test_invalid_batch_leaves_no_submission(self):
        client = self.client
        valid = BytesIO()
        Image.new("RGB", (32, 24)).save(valid, "PNG")
        valid.seek(0)
        response = client.post(
            "/model-photo-upload",
            data=form((valid, "valid.png"), (BytesIO(b"<html>"), "fake.jpg")),
        )
        assert response.status_code == 400
        with client.application.app_context():
            assert [item.name for item in client.application.config["MODEL_SUBMISSION_DIR"].iterdir()] == [".lock"]
