"""Phase 1 Creator cockpit: owner-private, strictly read-only library/detail.

Standalone factory deliberately never imports Creator app/ORM/registry/provider code.
The only production factory reads two bounded owner-scoped files and an exact DB host.
"""
import base64
import binascii
import hmac
import os
import re
from pathlib import Path
from flask import Flask, abort, jsonify, render_template, request
import psycopg
from private_readonly_web import DB, metadata_probe, read_secret, validate_env

ROLE = 'creator_cockpit_reader'
OWNER_PRINCIPAL = 'creator-owner-review'
SCOPE = 'owner-private-readonly-v1'
COLUMNS = {
    'creator_artifacts': frozenset(('id','title','summary','artifact_type','visibility','canonical_status','archived','created_at')),
    'creator_post_drafts': frozenset(('id','artifact_id','platform','caption','hashtags','call_to_action','status','archived')),
}


def check_config(env):
    if env.get('CREATOR_COCKPIT_SCOPE') != SCOPE:
        raise ValueError('Explicit owner-private read-only scope required')
    if any(key.startswith('CREATOR_') and key not in {'CREATOR_COCKPIT_SCOPE','CREATOR_READONLY_DB_HOST'} for key in env):
        raise ValueError('Unexpected Creator configuration')
    if any(env.get(key) for key in ('SECRET_KEY','SESSION_COOKIE_SECURE','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy')):
        raise ValueError('Unexpected session or proxy configuration')
    return validate_env(env)


def verified_cursor(connect):
    """Preflight fixed identity/column grants; each read uses a new read-only transaction."""
    metadata_probe(connect,expected_role=ROLE,readable_columns=COLUMNS)
    return connect()


def check_identity(cursor):
    cursor.execute("SELECT current_database(), current_user, current_setting('transaction_read_only')")
    if cursor.fetchone() != (DB,ROLE,'on'):
        raise ValueError('Unexpected read transaction identity')


def list_posts(connect, search):
    with verified_cursor(connect) as conn, conn.cursor() as cur:
        check_identity(cur)
        cur.execute("""SELECT a.id, a.title, a.artifact_type, a.visibility, a.canonical_status,
                      count(d.id), count(d.id) FILTER (WHERE d.status='draft')
                      FROM creator_artifacts a LEFT JOIN creator_post_drafts d
                      ON d.artifact_id=a.id AND d.archived IS FALSE
                      WHERE a.archived IS FALSE AND strpos(lower(a.title),lower(%s))>0
                      GROUP BY a.id,a.title,a.artifact_type,a.visibility,a.canonical_status,a.created_at
                      ORDER BY a.created_at DESC,a.id DESC LIMIT 60""", (search,))
        return cur.fetchall()


def detail_post(connect, artifact_id):
    with verified_cursor(connect) as conn, conn.cursor() as cur:
        check_identity(cur)
        cur.execute("""SELECT id,title,left(coalesce(summary,''),8000),artifact_type,visibility,canonical_status
                      FROM creator_artifacts WHERE id=%s AND archived IS FALSE""", (artifact_id,))
        artifact=cur.fetchone()
        if artifact is None:return None
        cur.execute("""SELECT platform,left(coalesce(caption,''),8000),hashtags,left(coalesce(call_to_action,''),500),status
                      FROM creator_post_drafts WHERE artifact_id=%s AND archived IS FALSE ORDER BY platform,id LIMIT 20""", (artifact_id,))
        return artifact,cur.fetchall()


def authenticated(token, header):
    if header.startswith('Bearer '):
        return hmac.compare_digest(header.encode(),('Bearer '+token).encode())
    if header.startswith('Basic '):
        try: pair=base64.b64decode(header[6:],validate=True)
        except (ValueError,binascii.Error): return False
        return hmac.compare_digest(pair,(OWNER_PRINCIPAL+':'+token).encode())
    return False


def build_app(token,list_view,detail_view):
    if not re.fullmatch(r'[a-f0-9]{64}',token): raise ValueError('Invalid owner access token')
    app=Flask(__name__,static_folder=None)
    app.config['TRUSTED_HOSTS']=['localhost','127.0.0.1']
    @app.before_request
    def gate():
        # No forwarded trust, no implicit methods, no provider/static/media route.
        if any(key in request.headers for key in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto')): abort(400)
        if request.method!='GET':abort(405)
        if request.path not in ('/health','/library') and not re.fullmatch(r'/library/[1-9][0-9]{0,9}',request.path):abort(404)
        if request.path!='/library' and request.query_string:abort(404)
        if request.path=='/health':return None
        if not authenticated(token,request.headers.get('Authorization','')):
            return ('Owner-private Creator review',401,{'WWW-Authenticate':'Basic realm="Owner-private Creator review", charset="UTF-8"'})
        if request.path=='/library' and (set(request.args)-{'q'} or len(request.args.getlist('q'))>1 or len(request.args.get('q',''))>100):abort(400)
    @app.after_request
    def headers(response):
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Content-Security-Policy']="default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        response.headers['Referrer-Policy']='no-referrer'
        return response
    @app.get('/health')
    def health():return jsonify(status='ok')
    @app.get('/library')
    def library():
        search=request.args.get('q','').strip()
        try: rows=list_view(search)
        except Exception:return 'Private Creator view blocked',503
        return render_template('private_cockpit_library.html',rows=rows,search=search)
    @app.get('/library/<int:artifact_id>')
    def detail(artifact_id):
        if not 1<=artifact_id<=2147483647:abort(404)
        try: result=detail_view(artifact_id)
        except Exception:return 'Private Creator view blocked',503
        if result is None:abort(404)
        artifact,drafts=result
        return render_template('private_cockpit_detail.html',artifact=artifact,drafts=drafts)
    return app


def create_app():
    host=check_config(os.environ)
    token=read_secret(Path('/run/secrets/creator-cockpit-access-token'))
    password=read_secret(Path('/run/secrets/creator-cockpit-db-password'))
    if hmac.compare_digest(token,password):raise ValueError('Independent owner and database credentials required')
    def connect():return psycopg.connect(host=host,port=5432,dbname=DB,user=ROLE,password=password,connect_timeout=4,options='-c default_transaction_read_only=on -c statement_timeout=5000')
    return build_app(token,lambda search:list_posts(connect,search),lambda artifact_id:detail_post(connect,artifact_id))
