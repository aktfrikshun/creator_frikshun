"""Private pilot entrypoint; activating live integrations requires a new reviewed image."""
import os
from pathlib import Path

DRY_RUN = ("FACEBOOK_DRY_RUN", "INSTAGRAM_DRY_RUN", "THREADS_DRY_RUN", "X_DRY_RUN", "FANVUE_DRY_RUN")
PROVIDER_PREFIXES = ("AWS_", "GOOGLE_", "OPENAI_", "META_", "S3_", "FANVUE_", "FACEBOOK_", "INSTAGRAM_", "THREADS_", "X_", "YOUTUBE_", "TIKTOK_", "KLING_")

def validate(env, instance=Path("/app/instance")):
    if not env.get("DATABASE_URL"):
        raise ValueError("DATABASE_URL required")
    if env.get("CREATOR_AUTH_REQUIRED", "").lower() != "true":
        raise ValueError("Auth remains required")
    if any(env.get(key, "").lower() != "true" for key in DRY_RUN):
        raise ValueError("Every publishing adapter must remain dry-run")
    if env.get("FAN_COMMENT_AUTO_REPLY", "").lower() != "false":
        raise ValueError("Automatic replies must remain off")
    if env.get("MODEL_SUBMISSION_PUBLIC_ENABLED", "").lower() != "false":
        raise ValueError("Public model submission gate must remain closed")
    if env.get("CREATOR_ARCHIVE_ROOT", "/app/canon/archive") != "/app/canon/archive" or env.get("CREATOR_STUDIO_ROOT", "/app/canon/studio") != "/app/canon/studio":
        raise ValueError("Unexpected canon mount root")
    for key, value in env.items():
        if value and ((key.startswith(PROVIDER_PREFIXES) and key not in DRY_RUN)
                      or (key.startswith("FLASK_") and key not in {"FLASK_APP"})):
            raise ValueError("Provider or Flask config overrides prohibited in private mode")
    for name in ("fanvue_oauth.json", "threads_oauth.json", "youtube_oauth.json", "tiktok_oauth.json"):
        if (instance / name).exists() or (instance / name).is_symlink():
            raise ValueError("OAuth token files prohibited in private mode")
    if Path("/app/.env").exists() or Path("/app/.env").is_symlink():
        raise ValueError("Dotenv prohibited in private mode")

def main():
    try:
        validate(os.environ)
    except ValueError as exc:
        raise SystemExit(f"BLOCKED private Creator startup: {exc}")
    os.environ["FRIKSERVER_PRIVATE_REHEARSAL"] = "1"
    os.execvp("gunicorn", ["gunicorn", "--bind", "0.0.0.0:5050", "--workers", "1", "--threads", "4", "--timeout", "180", "app:app"])

if __name__ == "__main__":
    main()
