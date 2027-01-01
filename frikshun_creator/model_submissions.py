"""Public photo delivery and the private Creator OS inbox."""

import fcntl
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from flask import Blueprint, abort, current_app, redirect, render_template, request, send_file, session, url_for
from PIL import Image
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from .routes import allowed_google_emails

bp = Blueprint("model_submissions", __name__)
MIB = 1024 * 1024
MAX_PHOTOS = 5
MAX_PHOTO_BYTES = 40 * MIB
MAX_BATCH_BYTES = 80 * MIB
MAX_PIXELS = 64_000_000
FORMATS = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"), "WEBP": ("webp", "image/webp")}


def inbox_path():
    return Path(current_app.config.get("MODEL_SUBMISSION_DIR") or Path(current_app.instance_path) / "model-submissions")


@bp.after_request
def private_response(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    return response


def upload_form(error=None, status=200, values=None, receipt=None):
    return render_template(
        "model_submissions/upload.html", error=error, values=values or {}, receipt=receipt,
        max_photos=MAX_PHOTOS, max_photo_mb=MAX_PHOTO_BYTES // MIB, max_batch_mb=MAX_BATCH_BYTES // MIB,
    ), status


@bp.errorhandler(RequestEntityTooLarge)
def upload_too_large(error):
    return upload_form("The upload is too large. Send up to 80 MB at a time.", 413)


def inspect_photo(upload, directory, index):
    upload.stream.seek(0, 2)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if not 0 < size <= MAX_PHOTO_BYTES:
        raise ValueError(f"Photo {index} must be between 1 byte and 40 MB.")

    try:
        with Image.open(upload.stream, formats=list(FORMATS)) as image:
            width, height = image.size
            if width * height > MAX_PIXELS or getattr(image, "is_animated", False):
                raise ValueError(f"Photo {index} must be a still image of up to 64 megapixels.")
            image_format = image.format
            image.load()
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError(f"Photo {index} could not be read as a JPEG, PNG or WebP image.") from error

    extension, _ = FORMATS[image_format]
    filename = f"{index}.{extension}"
    upload.stream.seek(0)
    upload.save(directory / filename)
    return {
        "file": filename, "name": secure_filename(upload.filename)[:180] or filename,
        "format": image_format, "size": size, "width": width, "height": height,
    }


def save_submission(values, photos):
    root = inbox_path()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    receipt = uuid4().hex
    with (root / ".lock").open("ab") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return upload_form("Another upload is being saved. Please try again shortly.", 503, values)

        with TemporaryDirectory(prefix=".pending-", dir=root) as staging:
            staging_path = Path(staging)
            try:
                files = [inspect_photo(photo, staging_path, i) for i, photo in enumerate(photos, 1)]
                total = sum(photo["size"] for photo in files)
                if total > MAX_BATCH_BYTES:
                    return upload_too_large(None)
            except ValueError as error:
                return upload_form(str(error), 400, values)

            used = sum(path.stat().st_size for path in root.glob("[0-9a-f]*/*") if path.is_file())
            quota = current_app.config.get("MODEL_SUBMISSION_QUOTA_BYTES", 10 * 1024 * MIB)
            if used + total > quota or shutil.disk_usage(root).free < 256 * MIB:
                return upload_form("The photo inbox is temporarily full. Please try again later.", 503, values)

            metadata = {
                **values, "receipt": receipt, "files": files, "permission_confirmed": True,
                "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            (staging_path / "submission.json").write_text(json.dumps(metadata), encoding="utf-8")
            staging_path.rename(root / receipt)
    session["model_submission_receipt"] = receipt
    return redirect(url_for(".upload"), code=303)


@bp.route("/model-photo-upload", methods=["GET", "POST"])
def upload():
    if not current_app.config.get("MODEL_SUBMISSION_PUBLIC_ENABLED", True):
        abort(404)
    if request.method == "GET":
        return upload_form(receipt=session.pop("model_submission_receipt", None))

    if request.headers.get("Sec-Fetch-Site") == "cross-site":
        abort(403)
    request.max_content_length = MAX_BATCH_BYTES + 128 * 1024
    request.max_form_memory_size = 128 * 1024
    request.max_form_parts = 12
    if request.mimetype != "multipart/form-data":
        return upload_form("Use the photo upload form to send your files.", 400)

    values = {key: request.form.get(key, "").strip() for key in ("name", "email", "notes")}
    if not 1 <= len(values["name"]) <= 120 or len(values["notes"]) > 2000:
        return upload_form("Enter a name up to 120 characters and notes up to 2,000 characters.", 400, values)
    if len(values["email"]) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", values["email"]):
        return upload_form("Enter a valid contact email.", 400, values)
    if request.form.get("permission") != "yes":
        return upload_form("Confirm that you have permission to share these photos.", 400, values)

    photos = [photo for photo in request.files.getlist("photos") if photo.filename]
    if not 1 <= len(photos) <= MAX_PHOTOS:
        return upload_form("Choose between one and five photos.", 400, values)
    return save_submission(values, photos)


@bp.before_request
def require_inbox_access():
    if request.endpoint == "model_submissions.upload":
        return
    user = session.get("creator_user") or {}
    if user.get("email", "").lower() not in allowed_google_emails():
        return redirect(url_for("creator.google_login", next=request.path), code=303)


@bp.get("/model-photo-inbox")
def inbox():
    entries = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in inbox_path().glob("[0-9a-f]*/submission.json")
    ]
    entries.sort(key=lambda entry: entry["received_at"], reverse=True)
    return render_template("model_submissions/inbox.html", entries=entries)


@bp.get("/model-photo-inbox/<receipt>/<int:index>")
def download(receipt, index):
    if not re.fullmatch(r"[0-9a-f]{32}", receipt):
        abort(404)
    directory = inbox_path() / receipt
    manifest = directory / "submission.json"
    if not manifest.is_file():
        abort(404)
    files = json.loads(manifest.read_text(encoding="utf-8"))["files"]
    if not 1 <= index <= len(files):
        abort(404)
    photo = files[index - 1]
    extension, mime_type = FORMATS[photo["format"]]
    original_stem = Path(photo["name"]).stem
    return send_file(
        directory / photo["file"], mimetype=mime_type, as_attachment=True,
        download_name=f"{original_stem}.{extension}",
    )
