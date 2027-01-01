"""Standalone, non-impersonating private rehearsal metadata web surface.

Does not import Creator's application, OAuth routes, models, or schema initializer.
"""
import hmac
import os
import re
import stat
from pathlib import Path

from flask import Flask, abort, jsonify, request
import psycopg

DB = "creator_private_rehearsal"
ROLE = "creator_rehearsal_reader"
TABLES = frozenset(("ar_internal_metadata", "schema_migrations", "creator_account_metric_snapshots", "creator_analytics_sync_runs", "creator_artifacts", "creator_campaigns", "creator_canon_entries", "creator_chloe_chat_conversations", "creator_chloe_chat_messages", "creator_content_metric_snapshots", "creator_engagement_sender_policies", "creator_fan_events", "creator_fan_fragment_ingestions", "creator_fan_fragment_media", "creator_fans", "creator_metrics_poll_runs", "creator_platform_accounts", "creator_post_drafts", "creator_post_interactions", "creator_post_metric_snapshots", "creator_post_publications", "creator_releases", "creator_remote_content", "creator_transmissions"))
READABLE_COLUMNS = {"creator_artifacts": frozenset(("id", "title", "artifact_type", "visibility", "canonical_status", "archived", "created_at")), "creator_post_drafts": frozenset(("id", "artifact_id", "archived", "status"))}
FORBIDDEN = ("AWS_", "GOOGLE_", "OPENAI_", "META_", "S3_", "FANVUE_", "FACEBOOK_", "INSTAGRAM_", "THREADS_", "X_", "YOUTUBE_", "TIKTOK_", "KLING_", "FLASK_", "PG", "PYTHONPATH")


def read_secret(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) not in (0o400, 0o600):
            raise ValueError("Unsafe rehearsal secret file")
        value = f.read(129).strip()
    if not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("Invalid rehearsal secret format")
    return value


def validate_env(env):
    if any(value and (key.startswith(FORBIDDEN) or key in {"DATABASE_URL", "CREATOR_AUTH_REQUIRED", "MODEL_SUBMISSION_PUBLIC_ENABLED"}) for key, value in env.items()):
        raise ValueError("Forbidden legacy/provider environment")
    host = env.get("CREATOR_READONLY_DB_HOST", "")
    if not re.fullmatch(r"creator-private-rehearsal-[0-9a-f]{12}", host):
        raise ValueError("Unexpected dedicated rehearsal DB host")
    return host


def metadata_probe(connect, *, expected_role=ROLE, readable_columns=READABLE_COLUMNS):
    """Metadata-only fixed queries, fail closed on schema or privilege drift."""
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database(), current_user, current_setting('transaction_read_only'), has_database_privilege(current_user,current_database(),'CREATE,TEMP'), has_schema_privilege(current_user,'public','CREATE')")
            if cur.fetchone() != (DB, expected_role, "on", False, False):
                raise ValueError("Database identity or read-only guards failed")
            cur.execute("SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls, EXISTS (SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid) FROM pg_roles WHERE rolname=current_user")
            if cur.fetchone() != (False, False):
                raise ValueError("Unexpected reader role privilege")
            cur.execute("SELECT c.relname, has_table_privilege(current_user,c.oid,'SELECT'), has_table_privilege(current_user,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')")
            rows = cur.fetchall()
            if frozenset(row[0] for row in rows) != TABLES or any(row[1:] != (False, False) for row in rows):
                raise ValueError("Unexpected table inventory or broad privilege")
            cur.execute("SELECT c.relname,a.attname,has_column_privilege(current_user,c.oid,a.attnum,'SELECT'),has_column_privilege(current_user,c.oid,a.attnum,'INSERT,UPDATE,REFERENCES') FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f') AND a.attnum>0 AND NOT a.attisdropped")
            columns = cur.fetchall()
            expected={(table,column) for table,names in readable_columns.items() for column in names}
            if {(table,column) for table,column,readable,_ in columns if readable} != expected or any(write for _,_,_,write in columns):
                raise ValueError("Unexpected column privilege")
    return {"status": "ok", "schema_verified": True, "reader_verified": True}


def build_app(token, probe):
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("Invalid rehearsal access token")
    app = Flask(__name__, static_folder=None)
    @app.before_request
    def allowlist():
        if request.method != "GET":
            abort(405)
        if request.path not in ("/health", "/private/status") or request.query_string:
            abort(404)
        if request.path == "/private/status":
            header = request.headers.get("Authorization", "")
            if not hmac.compare_digest(header.encode(), ("Bearer " + token).encode()):
                abort(401)
    @app.after_request
    def deny_cache(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    @app.get("/health")
    def health():
        return jsonify(status="ok")
    @app.get("/private/status")
    def status():
        try:
            return jsonify(probe())
        except Exception:
            # Never include SQL, credentials, paths, real records or exception strings.
            return jsonify(status="blocked"), 503
    return app


def create_app():
    host = validate_env(os.environ)
    token = read_secret(Path("/run/secrets/readonly-access-token"))
    password = read_secret(Path("/run/secrets/readonly-db-password"))
    def connect():
        return psycopg.connect(host=host, port=5432, dbname=DB, user=ROLE, password=password, connect_timeout=4)
    return build_app(token, lambda: metadata_probe(connect))
