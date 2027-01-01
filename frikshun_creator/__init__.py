from flask import Flask
from pathlib import Path
from dotenv import load_dotenv
from datetime import datetime, timezone
import json
import click
import logging
import os
import requests
import secrets
import time
from datetime import timedelta

from .db import close_session, configure_database, init_db
from .models import Artifact, MetricsPollRun, PostDraft, PostPublication
from .publishers.facebook import FacebookAdapter
from .publishers.instagram import InstagramAdapter
from .publishers.threads import ThreadsAdapter
from .publishers.x import XAdapter
from .publishers.fanvue import FanvueAdapter
from .routes import bp
from .model_submissions import bp as model_submissions_bp
from .services.canon_importer import CanonImporter
from .services.daily_fragment_generator import CONTENT_LANES, DailyFragmentGenerator
from .services.daily_fragment_readiness import DailyFragmentReadinessChecker
from .services.daily_fragment_workflow import (
    DailyFragmentPackage,
    artifact_local_date,
    existing_daily_fragment_artifact,
    package_from_existing_artifact,
    publish_daily_fragment_package,
    store_daily_fragment_package,
)
from .services.post_metrics import PostMetricsPoller
from .services.fan_comment_responder import FanCommentResponder
from .services.account_analytics_runner import AccountAnalyticsRunner
from .services.meta_token_manager import MetaTokenManager
from .services.sample_artifact_importer import SampleArtifactImporter
from .services.social_post_importer import SocialPostImporter
from .services.threads_oauth import ThreadsOAuth
from .services.tiktok_reel_generator import TikTokReelGenerator


def create_app(config_overrides=None):
    project_root = Path(__file__).resolve().parent.parent
    load_dotenv(project_root / ".env")

    app = Flask(__name__, template_folder=str(project_root / "templates"))
    logging.getLogger("frikshun_creator.services.daily_fragment_generator").setLevel(logging.INFO)
    app.config.from_prefixed_env()
    app.config.setdefault("DATABASE_URL", None)
    app.config.setdefault("AUTO_CREATE_TABLES", os.getenv("FRIKSERVER_RESTORED_DB") != "true")
    app.config.setdefault("MODEL_SUBMISSION_PUBLIC_ENABLED", os.getenv("MODEL_SUBMISSION_PUBLIC_ENABLED", "true").lower() == "true")
    app.config.setdefault("UPLOAD_FOLDER", str(project_root / "instance" / "uploads"))
    app.config.setdefault("MEDIA_ANALYZER_PROVIDER", os.getenv("MEDIA_ANALYZER_PROVIDER", "auto"))
    app.config.setdefault("OPENAI_VISION_MODEL", os.getenv("OPENAI_VISION_MODEL", "gpt-4.1-mini"))
    app.config.setdefault(
        "CUSTOM_POST_PUBLISH_SYNC",
        os.getenv("CUSTOM_POST_PUBLISH_SYNC", "false").lower() == "true",
    )
    app.config.setdefault(
        "OPENAI_REQUEST_RETRIES",
        int(os.getenv("OPENAI_REQUEST_RETRIES", os.getenv("OPENAI_RATE_LIMIT_RETRIES", "8"))),
    )
    app.config.setdefault("OPENAI_RATE_LIMIT_RETRIES", app.config["OPENAI_REQUEST_RETRIES"])
    app.config.setdefault("OPENAI_RATE_LIMIT_MAX_SLEEP_SECONDS", int(os.getenv("OPENAI_RATE_LIMIT_MAX_SLEEP_SECONDS", "60")))
    app.config.setdefault("OPENAI_CONNECT_TIMEOUT_SECONDS", int(os.getenv("OPENAI_CONNECT_TIMEOUT_SECONDS", "10")))
    app.config.setdefault("OPENAI_READ_TIMEOUT_SECONDS", int(os.getenv("OPENAI_READ_TIMEOUT_SECONDS", "300")))
    app.config.setdefault(
        "OPENAI_REASONING_READ_TIMEOUT_SECONDS",
        int(os.getenv("OPENAI_REASONING_READ_TIMEOUT_SECONDS", "600")),
    )
    app.config.setdefault("TIKTOK_REEL_VIDEO_PROVIDER", os.getenv("TIKTOK_REEL_VIDEO_PROVIDER", "animatic"))
    app.config.setdefault("FFMPEG_BIN", os.getenv("FFMPEG_BIN", "ffmpeg"))
    app.config.setdefault("FACEBOOK_TARGET_TYPE", os.getenv("FACEBOOK_TARGET_TYPE", "page"))
    app.config.setdefault("FACEBOOK_GRAPH_VERSION", os.getenv("FACEBOOK_GRAPH_VERSION", "v20.0"))
    app.config.setdefault("FACEBOOK_DRY_RUN", os.getenv("FACEBOOK_DRY_RUN", "true").lower() != "false")
    app.config.setdefault("FACEBOOK_PAGE_ID", os.getenv("FACEBOOK_PAGE_ID", ""))
    app.config.setdefault("FACEBOOK_PAGE_ACCESS_TOKEN", os.getenv("FACEBOOK_PAGE_ACCESS_TOKEN", ""))
    app.config.setdefault("FAN_COMMENT_AUTO_REPLY", os.getenv("FAN_COMMENT_AUTO_REPLY", "false").lower() == "true")
    app.config.setdefault("FAN_COMMENT_REPLY_MODEL", os.getenv("FAN_COMMENT_REPLY_MODEL", "gpt-4.1-mini"))
    app.config.setdefault("FAN_COMMENT_REPLY_LIMIT", int(os.getenv("FAN_COMMENT_REPLY_LIMIT", "20")))
    app.config.setdefault("META_USER_ACCESS_TOKEN", os.getenv("META_USER_ACCESS_TOKEN", ""))
    app.config.setdefault(
        "META_SHORT_LIVED_USER_ACCESS_TOKEN",
        os.getenv("META_SHORT_LIVED_USER_ACCESS_TOKEN", ""),
    )
    app.config.setdefault("INSTAGRAM_GRAPH_VERSION", os.getenv("INSTAGRAM_GRAPH_VERSION", "v20.0"))
    app.config.setdefault("INSTAGRAM_DRY_RUN", os.getenv("INSTAGRAM_DRY_RUN", "true").lower() != "false")
    app.config.setdefault("INSTAGRAM_USER_ID", os.getenv("INSTAGRAM_USER_ID", ""))
    app.config.setdefault("INSTAGRAM_ACCESS_TOKEN", os.getenv("INSTAGRAM_ACCESS_TOKEN", ""))
    app.config.setdefault("INSTAGRAM_MEDIA_BASE_URL", os.getenv("INSTAGRAM_MEDIA_BASE_URL", ""))
    app.config.setdefault("THREADS_API_VERSION", os.getenv("THREADS_API_VERSION", "v1.0"))
    app.config.setdefault("THREADS_API_BASE_URL", os.getenv("THREADS_API_BASE_URL", "https://graph.threads.net"))
    app.config.setdefault("THREADS_AUTH_URL", os.getenv("THREADS_AUTH_URL", "https://threads.net/oauth/authorize"))
    app.config.setdefault("THREADS_DRY_RUN", os.getenv("THREADS_DRY_RUN", "true").lower() != "false")
    app.config.setdefault("THREADS_APP_ID", os.getenv("THREADS_APP_ID", ""))
    app.config.setdefault("THREADS_APP_SECRET", os.getenv("THREADS_APP_SECRET", ""))
    app.config.setdefault("THREADS_REDIRECT_URI", os.getenv("THREADS_REDIRECT_URI", ""))
    app.config.setdefault("THREADS_TOKEN_PATH", os.getenv("THREADS_TOKEN_PATH", str(project_root / "instance" / "threads_oauth.json")))
    app.config.setdefault("THREADS_ACCESS_TOKEN", os.getenv("THREADS_ACCESS_TOKEN", ""))
    app.config.setdefault("THREADS_LONG_LIVED_ACCESS_TOKEN", os.getenv("THREADS_LONG_LIVED_ACCESS_TOKEN", ""))
    app.config.setdefault("THREADS_MEDIA_BASE_URL", os.getenv("THREADS_MEDIA_BASE_URL", ""))
    app.config.setdefault("X_DRY_RUN", os.getenv("X_DRY_RUN", "true").lower() != "false")
    app.config.setdefault("X_USERNAME", os.getenv("X_USERNAME", ""))
    app.config.setdefault("X_CONSUMER_KEY", os.getenv("X_CONSUMER_KEY", ""))
    app.config.setdefault("X_SECRET_KEY", os.getenv("X_SECRET_KEY", ""))
    app.config.setdefault("X_ACCESS_TOKEN", os.getenv("X_ACCESS_TOKEN", ""))
    app.config.setdefault("X_ACCESS_TOKEN_SECRET", os.getenv("X_ACCESS_TOKEN_SECRET", ""))
    app.config.setdefault("X_BEARER_TOKEN", os.getenv("X_BEARER_TOKEN", ""))
    app.config.setdefault("FANVUE_APP_ID", os.getenv("FANVUE_APP_ID", ""))
    app.config.setdefault("FANVUE_CLIENT_ID", os.getenv("FANVUE_CLIENT_ID", ""))
    app.config.setdefault("FANVUE_CLIENT_SECRET", os.getenv("FANVUE_CLIENT_SECRET", ""))
    app.config.setdefault("TIKTOK_CLIENT_KEY", os.getenv("TIKTOK_CLIENT_KEY", ""))
    app.config.setdefault("TIKTOK_CLIENT_SECRET", os.getenv("TIKTOK_CLIENT_SECRET", ""))
    app.config.setdefault("TIKTOK_REDIRECT_URI", os.getenv("TIKTOK_REDIRECT_URI", ""))
    app.config.setdefault("TIKTOK_TOKEN_PATH", os.getenv("TIKTOK_TOKEN_PATH", str(project_root / "instance" / "tiktok_oauth.json")))
    app.config.setdefault("YOUTUBE_CLIENT_ID", os.getenv("YOUTUBE_CLIENT_ID", ""))
    app.config.setdefault("YOUTUBE_CLIENT_SECRET", os.getenv("YOUTUBE_CLIENT_SECRET", ""))
    app.config.setdefault("YOUTUBE_REDIRECT_URI", os.getenv("YOUTUBE_REDIRECT_URI", ""))
    app.config.setdefault("YOUTUBE_TOKEN_PATH", os.getenv("YOUTUBE_TOKEN_PATH", str(project_root / "instance" / "youtube_oauth.json")))
    app.config.setdefault("CREATOR_AUTH_REQUIRED", os.getenv("CREATOR_AUTH_REQUIRED", "false").lower() == "true")
    app.config.setdefault("GOOGLE_OAUTH_CLIENT_ID", os.getenv("GOOGLE_OAUTH_CLIENT_ID", ""))
    app.config.setdefault("GOOGLE_OAUTH_CLIENT_SECRET", os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", ""))
    app.config.setdefault("GOOGLE_OAUTH_REDIRECT_URI", os.getenv("GOOGLE_OAUTH_REDIRECT_URI", ""))
    app.config.setdefault("GOOGLE_ALLOWED_EMAILS", os.getenv("GOOGLE_ALLOWED_EMAILS", ""))
    app.config.setdefault("FANVUE_REDIRECT_URI", os.getenv("FANVUE_REDIRECT_URI", ""))
    app.config.setdefault(
        "FANVUE_TOKEN_PATH", os.getenv("FANVUE_TOKEN_PATH", str(project_root / "instance" / "fanvue_oauth.json"))
    )
    app.config.setdefault("FANVUE_API_VERSION", os.getenv("FANVUE_API_VERSION", "2025-06-26"))
    app.config.setdefault("FANVUE_AUDIENCE", os.getenv("FANVUE_AUDIENCE", "followers-and-subscribers"))
    app.config.setdefault("FANVUE_DRY_RUN", os.getenv("FANVUE_DRY_RUN", "true").lower() != "false")
    app.config.setdefault("S3_MEDIA_BUCKET", os.getenv("S3_MEDIA_BUCKET", ""))
    app.config.setdefault("S3_MEDIA_REGION", os.getenv("S3_MEDIA_REGION", "us-east-1"))
    app.config.setdefault("S3_MEDIA_PREFIX", os.getenv("S3_MEDIA_PREFIX", "social"))
    app.config.setdefault("S3_PRESIGN_SECONDS", int(os.getenv("S3_PRESIGN_SECONDS", "3600")))
    if not app.config.get("SECRET_KEY"):
        secret_path = Path(app.instance_path) / "creator_session_secret"
        secret_path.parent.mkdir(parents=True, exist_ok=True)
        if not secret_path.exists():
            secret_path.write_text(secrets.token_urlsafe(48))
            secret_path.chmod(0o600)
        app.config["SECRET_KEY"] = secret_path.read_text().strip()
    app.config.setdefault("SESSION_COOKIE_HTTPONLY", True)
    app.config.setdefault("SESSION_COOKIE_SAMESITE", "Lax")
    app.config.setdefault("SESSION_COOKIE_SECURE", os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true")
    app.config.setdefault("PERMANENT_SESSION_LIFETIME", timedelta(hours=12))

    if config_overrides:
        app.config.update(config_overrides)
        if config_overrides.get("TESTING") and "CREATOR_AUTH_REQUIRED" not in config_overrides:
            app.config["CREATOR_AUTH_REQUIRED"] = False
    facebook_dry_run_overridden = (config_overrides or {}).get("FACEBOOK_DRY_RUN") is False
    instagram_dry_run_overridden = (config_overrides or {}).get("INSTAGRAM_DRY_RUN") is False
    threads_dry_run_overridden = (config_overrides or {}).get("THREADS_DRY_RUN") is False
    x_dry_run_overridden = (config_overrides or {}).get("X_DRY_RUN") is False
    fanvue_dry_run_overridden = (config_overrides or {}).get("FANVUE_DRY_RUN") is False
    if app.config.get("TESTING") and not facebook_dry_run_overridden:
        app.config["FACEBOOK_DRY_RUN"] = True
    if app.config.get("TESTING") and not instagram_dry_run_overridden:
        app.config["INSTAGRAM_DRY_RUN"] = True
    if app.config.get("TESTING") and not threads_dry_run_overridden:
        app.config["THREADS_DRY_RUN"] = True
    if app.config.get("TESTING") and not x_dry_run_overridden:
        app.config["X_DRY_RUN"] = True
    if app.config.get("TESTING") and not fanvue_dry_run_overridden:
        app.config["FANVUE_DRY_RUN"] = True

    configure_database(app.config.get("DATABASE_URL"))
    app.teardown_appcontext(close_session)
    app.register_blueprint(bp)
    app.register_blueprint(model_submissions_bp)

    if os.getenv("FRIKSERVER_PRIVATE_REHEARSAL") == "1":
        from flask import request, abort

        @app.before_request
        def private_rehearsal_no_mutations():
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                abort(403)

    with app.app_context():
        if app.config["AUTO_CREATE_TABLES"]:
            init_db()

    @app.cli.command("import-canon")
    def import_canon_command():
        from .db import get_session

        result = CanonImporter(get_session()).run()
        click.echo(
            "Canon import complete: "
            f"{result.created} created, {result.updated} updated, "
            f"{result.unchanged} unchanged, {result.skipped} skipped."
        )

    @app.cli.command("import-social-posts")
    def import_social_posts_command():
        from .db import get_session

        result = SocialPostImporter(get_session()).run()
        click.echo(
            "Social post import complete: "
            f"{result.created} created, {result.updated} updated, {result.skipped} skipped."
        )

    @app.cli.command("import-sample-artifacts")
    def import_sample_artifacts_command():
        from .db import get_session

        result = SampleArtifactImporter(get_session()).run()
        click.echo(
            "Sample artifact import complete: "
            f"{result.created} created, {result.updated} updated, {result.skipped} skipped."
        )

    @app.cli.command("poll-post-metrics")
    @click.option("--force", is_flag=True, help="Run even if today's scheduled poll already completed.")
    def poll_post_metrics_command(force):
        from .db import get_session

        session = get_session()
        today_utc = datetime.now(timezone.utc).date()
        latest_scheduled_poll = (
            session.query(MetricsPollRun)
            .filter(MetricsPollRun.source == "scheduler")
            .order_by(MetricsPollRun.started_at.desc())
            .first()
        )
        if (
            not force
            and latest_scheduled_poll is not None
            and latest_scheduled_poll.started_at.date() == today_utc
        ):
            click.echo(
                "Metrics poll skipped: the daily scheduled poll already ran today "
                f"at {latest_scheduled_poll.started_at.isoformat()}."
            )
            return

        result = PostMetricsPoller(session).run()
        account_result = AccountAnalyticsRunner(session, app.config).run()
        click.echo(
            "Metrics poll complete: "
            f"{result.snapshots_created} snapshots, "
            f"{result.interactions_created} new interactions, "
            f"{result.interactions_updated} updated interactions, "
            f"{result.marked_unpublished} missing posts returned to approved, "
            f"{result.skipped} skipped, {len(result.errors)} errors."
        )
        for platform, platform_result in account_result.platform_results.items():
            click.echo(
                f"{platform.title()} account sync complete: "
                f"{platform_result.account_snapshots} account snapshots, "
                f"{platform_result.discovered} content discovered, "
                f"{platform_result.content_snapshots} content snapshots, "
                f"{len(platform_result.errors)} errors."
            )
        for error in result.errors:
            click.echo(f"ERROR: {error}", err=True)
        for error in account_result.errors:
            click.echo(f"ERROR: {error}", err=True)

    @app.cli.command("engage-facebook-comments")
    @click.option("--live", is_flag=True, help="Publish eligible replies even if FAN_COMMENT_AUTO_REPLY is false.")
    @click.option("--limit", type=click.IntRange(1, 100), default=None)
    def engage_facebook_comments_command(live, limit):
        """Fetch Meta-platform fan interactions and prepare or publish Chloe-voice replies."""
        from .db import get_session

        session = get_session()
        facebook = FacebookAdapter(
            page_id=app.config.get("FACEBOOK_PAGE_ID"),
            access_token=app.config.get("FACEBOOK_PAGE_ACCESS_TOKEN"),
            graph_version=app.config.get("FACEBOOK_GRAPH_VERSION"),
            dry_run=app.config.get("FACEBOOK_DRY_RUN"),
            target_type=app.config.get("FACEBOOK_TARGET_TYPE"),
        )
        instagram = InstagramAdapter(
            user_id=app.config.get("INSTAGRAM_USER_ID"),
            access_token=app.config.get("INSTAGRAM_ACCESS_TOKEN"),
            graph_version=app.config.get("INSTAGRAM_GRAPH_VERSION"),
            media_base_url=app.config.get("INSTAGRAM_MEDIA_BASE_URL"),
            dry_run=app.config.get("INSTAGRAM_DRY_RUN"),
        )
        threads = ThreadsAdapter(
            access_token=app.config.get("THREADS_ACCESS_TOKEN"),
            oauth=ThreadsOAuth(
                app_id=app.config.get("THREADS_APP_ID"),
                app_secret=app.config.get("THREADS_APP_SECRET"),
                redirect_uri=app.config.get("THREADS_REDIRECT_URI"),
                token_path=app.config.get("THREADS_TOKEN_PATH"),
                auth_url=app.config.get("THREADS_AUTH_URL"),
                api_base_url=app.config.get("THREADS_API_BASE_URL"),
            ),
            api_version=app.config.get("THREADS_API_VERSION"),
            base_url=app.config.get("THREADS_API_BASE_URL"),
            media_base_url=app.config.get("THREADS_MEDIA_BASE_URL"),
            dry_run=app.config.get("THREADS_DRY_RUN"),
        )
        adapters = {"facebook": facebook, "instagram": instagram, "threads": threads}
        poll = PostMetricsPoller(session, adapters=adapters).run(source="fan-comment-scheduler")
        responder = FanCommentResponder(
            session=session,
            adapters=adapters,
            api_key=os.getenv("OPENAI_API_KEY"),
            model=app.config.get("FAN_COMMENT_REPLY_MODEL"),
            page_id=app.config.get("FACEBOOK_PAGE_ID"),
            live=bool(live or app.config.get("FAN_COMMENT_AUTO_REPLY")),
        )
        result = responder.run(limit=limit or app.config.get("FAN_COMMENT_REPLY_LIMIT", 20))
        click.echo(
            f"Meta engagement complete: {poll.interactions_created} new interactions, "
            f"{result.generated} replies generated, {result.sent} sent, "
            f"{result.held} held, {result.ignored} ignored, {len(result.errors)} errors; "
            f"mode={'live' if responder.live else 'review-only'}."
        )
        for error in [*poll.errors, *result.errors]:
            click.echo(f"ERROR: {error}", err=True)

    @app.cli.command("sync-account-analytics")
    @click.option("--platform", type=click.Choice(["youtube", "tiktok"]), multiple=True)
    def sync_account_analytics_command(platform):
        """Collect account-wide and individual-content analytics."""
        from .db import get_session

        result = AccountAnalyticsRunner(get_session(), app.config).run(platforms=platform or None)
        for name, platform_result in result.platform_results.items():
            click.echo(
                f"{name.title()} sync complete: "
                f"{platform_result.account_snapshots} account snapshots, "
                f"{platform_result.discovered} content discovered, "
                f"{platform_result.content_snapshots} content snapshots, "
                f"{platform_result.unavailable} unavailable, "
                f"{len(platform_result.errors)} errors."
            )
        for name, reason in result.skipped.items():
            click.echo(f"{name.title()} skipped: {reason}.")
        for error in result.errors:
            click.echo(f"ERROR: {error}", err=True)

    @app.cli.command("upgrade-meta-tokens")
    def upgrade_meta_tokens_command():
        """Exchange the current Meta user token and persist long-lived user/Page tokens."""
        manager = MetaTokenManager(
            app_id=os.getenv("META_APP_ID"),
            app_secret=os.getenv("META_APP_SECRET"),
            page_id=app.config.get("FACEBOOK_PAGE_ID"),
            graph_version=app.config.get("FACEBOOK_GRAPH_VERSION"),
            env_path=project_root / ".env",
        )
        try:
            result = manager.upgrade(
                app.config.get("META_SHORT_LIVED_USER_ACCESS_TOKEN")
                or app.config.get("META_USER_ACCESS_TOKEN")
                or app.config.get("INSTAGRAM_ACCESS_TOKEN")
            )
        except (requests.RequestException, ValueError, OSError) as error:
            raise click.ClickException(str(error))
        click.echo(
            f"Meta long-lived tokens saved for Page {result['page_name'] or result['page_id']}; "
            f"user token expires at {result['expires_at'] or 'not reported'}."
        )

    @app.cli.command("check-daily-fragment-readiness")
    def check_daily_fragment_readiness_command():
        """Validate whether daily fragment generation/publishing is ready to run live."""
        checks = DailyFragmentReadinessChecker(app).run()
        failed = [check for check in checks if not check.ok]
        for check in checks:
            status = "OK" if check.ok else "FAIL"
            click.echo(f"{status} {check.name}: {check.detail}")
        if failed:
            raise click.ClickException(f"{len(failed)} readiness checks failed.")
        click.echo("Daily fragment automation is ready for live generation and publishing.")

    @app.cli.command("start-threads-oauth")
    def start_threads_oauth_command():
        """Print the Threads authorization URL for the configured callback."""
        oauth = ThreadsOAuth(
            app_id=app.config.get("THREADS_APP_ID"),
            app_secret=app.config.get("THREADS_APP_SECRET"),
            redirect_uri=app.config.get("THREADS_REDIRECT_URI"),
            token_path=app.config.get("THREADS_TOKEN_PATH"),
            auth_url=app.config.get("THREADS_AUTH_URL"),
            api_base_url=app.config.get("THREADS_API_BASE_URL"),
        )
        try:
            authorization_url, _ = oauth.begin(persist_state=True)
        except ValueError as error:
            raise click.ClickException(str(error))
        click.echo(authorization_url)

    @app.cli.command("refresh-threads-token")
    def refresh_threads_token_command():
        """Refresh the stored Threads long-lived access token."""
        oauth = ThreadsOAuth(
            app_id=app.config.get("THREADS_APP_ID"),
            app_secret=app.config.get("THREADS_APP_SECRET"),
            redirect_uri=app.config.get("THREADS_REDIRECT_URI"),
            token_path=app.config.get("THREADS_TOKEN_PATH"),
            auth_url=app.config.get("THREADS_AUTH_URL"),
            api_base_url=app.config.get("THREADS_API_BASE_URL"),
        )
        try:
            saved = oauth.refresh()
        except (requests.RequestException, ValueError) as error:
            raise click.ClickException(str(error))
        click.echo(f"threads_user_id: {saved.get('user_id') or ''}")
        click.echo(f"expires_at: {saved.get('expires_at') or ''}")
        click.echo(f"token_path: {oauth.token_path}")

    @app.cli.command("publish-daily-fragment")
    @click.option("--body", required=True, help="The complete text-only post.")
    @click.option("--x-body", default="", help="Optional X-native caption body.")
    @click.option("--fanvue-body", default="", help="Optional intimate FanVue caption body.")
    @click.option("--title", default="Recovered Fragment", show_default=True)
    @click.option(
        "--image",
        type=click.Path(exists=True, dir_okay=False, path_type=Path),
        required=True,
        help="Image to publish to Facebook, Instagram, and X.",
    )
    @click.option(
        "--fanvue-image",
        type=click.Path(exists=True, dir_okay=False, path_type=Path),
        required=False,
        default=None,
        help="Deprecated optional FanVue-specific image. The public image is used by default.",
    )
    @click.option(
        "--local-date",
        type=click.DateTime(formats=["%Y-%m-%d"]),
        default=None,
        help="Override the local day used for caption generation and file naming (YYYY-MM-DD).",
    )
    @click.option(
        "--run-id",
        default="",
        help="Optional logical run id. Reuse it only when retrying the same run.",
    )
    @click.option("--allow-dry-run", is_flag=True, help="Record a dry run instead of refusing it.")
    def publish_daily_fragment_command(body, x_body, fanvue_body, title, image, fanvue_image, local_date, run_id, allow_dry_run):
        """Publish one Chloe fragment run to Facebook, Instagram, X, and FanVue."""
        from .db import get_session

        session = get_session()
        local_date = local_date.date() if local_date else datetime.now().astimezone().date()
        package = DailyFragmentPackage(
            title=title,
            body=body,
            x_body=x_body or body,
            fanvue_body=fanvue_body or body,
            public_image_path=image,
            fanvue_image_path=fanvue_image or image,
        )
        _, run_id, urls, errors = publish_daily_fragment_package(
            session, app.config, package, local_date, run_id=run_id, allow_dry_run=allow_dry_run
        )
        click.echo(f"run_id: {run_id}")
        for url in urls:
            click.echo(url)
        if errors:
            raise click.ClickException("; ".join(errors))

    @app.cli.command("run-daily-fragment-autopilot")
    @click.option(
        "--local-date",
        type=click.DateTime(formats=["%Y-%m-%d"]),
        default=None,
        help="Override the local day used for generation and file naming (YYYY-MM-DD).",
    )
    @click.option(
        "--run-id",
        default="",
        help="Optional logical run id. Reuse it only when retrying the same run.",
    )
    @click.option(
        "--family",
        type=click.Choice([name for name, _description in CONTENT_LANES]),
        default=None,
        help="Require a specific editorial family instead of using the automatic rotation.",
    )
    @click.option("--allow-dry-run", is_flag=True, help="Record a dry run instead of refusing it.")
    def run_daily_fragment_autopilot_command(local_date, run_id, family, allow_dry_run):
        """Generate one Chloe daily fragment package and publish it to all live platforms."""
        from .db import get_session
        from .services.generation_context import load_generation_context

        session = get_session()
        local_date = local_date.date() if local_date else datetime.now().astimezone().date()
        CanonImporter(session).run()
        artifact = existing_daily_fragment_artifact(session, run_id)
        if artifact is not None:
            package = package_from_existing_artifact(artifact)
        else:
            generator = DailyFragmentGenerator(
                app.config.get("UPLOAD_FOLDER"),
                openai_rate_limit_retries=app.config.get("OPENAI_REQUEST_RETRIES", 8),
                openai_rate_limit_max_sleep_seconds=app.config.get("OPENAI_RATE_LIMIT_MAX_SLEEP_SECONDS", 60),
                openai_connect_timeout_seconds=app.config.get("OPENAI_CONNECT_TIMEOUT_SECONDS", 10),
                openai_read_timeout_seconds=app.config.get("OPENAI_READ_TIMEOUT_SECONDS", 300),
                openai_reasoning_read_timeout_seconds=app.config.get(
                    "OPENAI_REASONING_READ_TIMEOUT_SECONDS", 600
                ),
            )
            try:
                package = generator.generate(
                    local_date,
                    load_generation_context(session),
                    selected_lane=family,
                )
            except requests.HTTPError as error:
                response = getattr(error, "response", None)
                if response is not None and response.status_code == 429:
                    raise click.ClickException(
                        "OpenAI rate limit persisted after retries. "
                        f"Diagnostic: {generator.openai_error_summary(error)}. "
                        "Wait a few minutes and rerun "
                        "`flask --app app run-daily-fragment-autopilot`, or raise "
                        "`OPENAI_RATE_LIMIT_RETRIES` / `OPENAI_RATE_LIMIT_MAX_SLEEP_SECONDS` in `.env`."
                    ) from error
                raise
        _, run_id, urls, errors = publish_daily_fragment_package(
            session, app.config, package, local_date, run_id=run_id, allow_dry_run=allow_dry_run
        )
        click.echo(f"run_id: {run_id}")
        click.echo(package.title)
        for url in urls:
            click.echo(url)
        if errors:
            raise click.ClickException("; ".join(errors))

    @app.cli.command("diagnose-daily-fragment-models")
    @click.option(
        "--local-date",
        type=click.DateTime(formats=["%Y-%m-%d"]),
        default=None,
        help="Override the local day used to build the diagnostic prompt (YYYY-MM-DD).",
    )
    @click.option(
        "--family",
        type=click.Choice([name for name, _description in CONTENT_LANES]),
        default=None,
        help="Use one editorial family for both model requests.",
    )
    @click.option("--primary-model", default=None, help="Primary model; defaults to OPENAI_TEXT_MODEL.")
    @click.option(
        "--comparison-model",
        default=None,
        help="Comparison model; defaults to OPENAI_DIAGNOSTIC_MODEL or gpt-4.1-mini.",
    )
    def diagnose_daily_fragment_models_command(local_date, family, primary_model, comparison_model):
        """Send the same daily-post prompt to two models without saving or publishing."""
        from .db import get_session
        from .services.generation_context import load_generation_context

        session = get_session()
        local_date = local_date.date() if local_date else datetime.now().astimezone().date()
        CanonImporter(session).run()
        generation_context = load_generation_context(session)
        generator = DailyFragmentGenerator(
            app.config.get("UPLOAD_FOLDER"),
            openai_rate_limit_retries=app.config.get("OPENAI_REQUEST_RETRIES", 8),
            openai_rate_limit_max_sleep_seconds=app.config.get("OPENAI_RATE_LIMIT_MAX_SLEEP_SECONDS", 60),
            openai_connect_timeout_seconds=app.config.get("OPENAI_CONNECT_TIMEOUT_SECONDS", 10),
            openai_read_timeout_seconds=app.config.get("OPENAI_READ_TIMEOUT_SECONDS", 300),
            openai_reasoning_read_timeout_seconds=app.config.get(
                "OPENAI_REASONING_READ_TIMEOUT_SECONDS", 600
            ),
        )
        family = family or generator.select_content_lane(local_date, generation_context)
        primary_model = primary_model or generator.text_model
        comparison_model = comparison_model or os.getenv("OPENAI_DIAGNOSTIC_MODEL", "gpt-4.1-mini")
        failures = []
        for label, model in (("primary", primary_model), ("comparison", comparison_model)):
            started_at = time.monotonic()
            try:
                plan = generator.generate_plan(
                    local_date,
                    generation_context,
                    selected_lane=family,
                    model=model,
                )
                click.echo(
                    f"{label}: model={model} status=completed "
                    f"duration_seconds={time.monotonic() - started_at:.3f} title={plan.title_suffix}"
                )
            except Exception as error:
                failures.append(f"{label} ({model}): {type(error).__name__}: {error}")
                click.echo(
                    f"{label}: model={model} status=failed "
                    f"duration_seconds={time.monotonic() - started_at:.3f} "
                    f"error_type={type(error).__name__}"
                )
        if failures:
            raise click.ClickException("; ".join(failures))

    @app.cli.command("generate-daily-fragment-run")
    @click.option(
        "--local-date",
        type=click.DateTime(formats=["%Y-%m-%d"]),
        default=None,
        help="Override the local day used for generation and file naming (YYYY-MM-DD).",
    )
    @click.option(
        "--run-id",
        default="",
        help="Optional logical run id. Reuse it only when regenerating or inspecting the same saved run.",
    )
    @click.option(
        "--family",
        type=click.Choice([name for name, _description in CONTENT_LANES]),
        default=None,
        help="Require a specific editorial family instead of using the automatic rotation.",
    )
    def generate_daily_fragment_run_command(local_date, run_id, family):
        """Generate one Chloe daily fragment package and save it locally without publishing."""
        from .db import get_session
        from .services.generation_context import load_generation_context

        session = get_session()
        local_date = local_date.date() if local_date else datetime.now().astimezone().date()
        CanonImporter(session).run()
        artifact = existing_daily_fragment_artifact(session, run_id)
        if artifact is not None:
            package = package_from_existing_artifact(artifact)
            saved_local_date = artifact_local_date(artifact)
            click.echo(f"run_id: {run_id}")
            click.echo(package.title)
            click.echo(f"saved_local_date: {saved_local_date or local_date.isoformat()}")
            click.echo(f"public_image: {package.public_image_path}")
            click.echo(f"fanvue_image: {package.fanvue_image_path}")
            return

        generator = DailyFragmentGenerator(
            app.config.get("UPLOAD_FOLDER"),
            openai_rate_limit_retries=app.config.get("OPENAI_REQUEST_RETRIES", 8),
            openai_rate_limit_max_sleep_seconds=app.config.get("OPENAI_RATE_LIMIT_MAX_SLEEP_SECONDS", 60),
            openai_connect_timeout_seconds=app.config.get("OPENAI_CONNECT_TIMEOUT_SECONDS", 10),
            openai_read_timeout_seconds=app.config.get("OPENAI_READ_TIMEOUT_SECONDS", 300),
            openai_reasoning_read_timeout_seconds=app.config.get(
                "OPENAI_REASONING_READ_TIMEOUT_SECONDS", 600
            ),
        )
        try:
            package = generator.generate(
                local_date,
                load_generation_context(session),
                selected_lane=family,
            )
        except requests.HTTPError as error:
            response = getattr(error, "response", None)
            if response is not None and response.status_code == 429:
                raise click.ClickException(
                    "OpenAI rate limit persisted after retries. "
                    f"Diagnostic: {generator.openai_error_summary(error)}. "
                    "Wait a few minutes and rerun "
                    "`flask --app app generate-daily-fragment-run`, or raise "
                    "`OPENAI_RATE_LIMIT_RETRIES` / `OPENAI_RATE_LIMIT_MAX_SLEEP_SECONDS` in `.env`."
                ) from error
            raise

        artifact, saved_run_id = store_daily_fragment_package(session, package, local_date, run_id=run_id)
        click.echo(f"run_id: {saved_run_id}")
        click.echo(package.title)
        click.echo(f"saved_local_date: {artifact_local_date(artifact)}")
        click.echo(f"public_image: {package.public_image_path}")
        click.echo(f"fanvue_image: {package.fanvue_image_path}")

    @app.cli.command("publish-daily-fragment-run")
    @click.option(
        "--run-id",
        required=True,
        help="Logical run id of a previously generated daily fragment run.",
    )
    @click.option(
        "--local-date",
        type=click.DateTime(formats=["%Y-%m-%d"]),
        default=None,
        help="Optional override for the local day used during publishing (YYYY-MM-DD).",
    )
    @click.option("--allow-dry-run", is_flag=True, help="Record a dry run instead of refusing it.")
    def publish_daily_fragment_run_command(run_id, local_date, allow_dry_run):
        """Publish a previously generated Chloe fragment run by run id."""
        from .db import get_session

        session = get_session()
        artifact = existing_daily_fragment_artifact(session, run_id)
        if artifact is None:
            raise click.ClickException(f"No generated daily fragment run found for run_id `{run_id}`.")

        package = package_from_existing_artifact(artifact)
        stored_local_date = artifact_local_date(artifact)
        publish_local_date = (
            local_date.date()
            if local_date
            else datetime.fromisoformat(stored_local_date).date()
            if stored_local_date
            else datetime.now().astimezone().date()
        )
        _, run_id, urls, errors = publish_daily_fragment_package(
            session, app.config, package, publish_local_date, run_id=run_id, allow_dry_run=allow_dry_run
        )
        click.echo(f"run_id: {run_id}")
        click.echo(package.title)
        for url in urls:
            click.echo(url)
        if errors:
            raise click.ClickException("; ".join(errors))

    @app.cli.command("preview-daily-fragment-series")
    @click.option("--count", default=10, show_default=True, type=int, help="How many preview posts to generate.")
    @click.option(
        "--local-date",
        type=click.DateTime(formats=["%Y-%m-%d"]),
        default=None,
        help="Start date for the preview sequence (YYYY-MM-DD).",
    )
    def preview_daily_fragment_series_command(count, local_date):
        """Generate a dry preview series of Chloe daily posts without publishing."""
        from .db import get_session
        from .services.generation_context import load_generation_context

        if count < 1:
            raise click.ClickException("count must be at least 1.")

        session = get_session()
        local_date = local_date.date() if local_date else datetime.now().astimezone().date()
        CanonImporter(session).run()
        generator = DailyFragmentGenerator(app.config.get("UPLOAD_FOLDER"))
        previews = generator.preview_series(local_date, load_generation_context(session), count)
        click.echo(json.dumps([preview.__dict__ for preview in previews], indent=2))

    @app.cli.command("generate-tiktok-reel")
    @click.option("--concept", required=True, help="Short concept seed, for example 'dating a virtual girl'.")
    @click.option("--shot-count", default=5, show_default=True, type=int, help="Number of shots to plan and render.")
    @click.option(
        "--local-date",
        type=click.DateTime(formats=["%Y-%m-%d"]),
        default=None,
        help="Override the local day used for generation and export naming (YYYY-MM-DD).",
    )
    def generate_tiktok_reel_command(concept, shot_count, local_date):
        """Generate and export a TikTok-style review reel without publishing it."""
        from .db import get_session
        from .services.generation_context import load_generation_context

        if shot_count < 3 or shot_count > 8:
            raise click.ClickException("shot-count must be between 3 and 8.")

        session = get_session()
        local_date = local_date.date() if local_date else datetime.now().astimezone().date()
        CanonImporter(session).run()
        generator = TikTokReelGenerator(
            app.config.get("UPLOAD_FOLDER"),
            video_provider=app.config.get("TIKTOK_REEL_VIDEO_PROVIDER"),
            ffmpeg_bin=app.config.get("FFMPEG_BIN"),
            progress_callback=click.echo,
        )
        export = generator.generate_and_store(
            session,
            local_date,
            load_generation_context(session),
            concept=concept,
            shot_count=shot_count,
        )
        click.echo(f"title: {export.title}")
        click.echo(f"artifact_id: {export.artifact_id}")
        click.echo(f"draft_id: {export.draft_id}")
        click.echo(f"video: {export.video_path}")
        click.echo(f"metadata: {export.metadata_path}")
        click.echo(f"draft: {export.draft_path}")
        click.echo("manual_review_required: true")

    return app
