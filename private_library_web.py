"""Restricted Creator library review UI; no production Creator blueprint registered."""
import base64
import binascii
import hmac
import os
import re
from pathlib import Path
from flask import Flask, abort, jsonify, render_template, request
import psycopg
from private_readonly_web import DB, ROLE, metadata_probe, read_secret, validate_env

REVIEW_NAME = 'rehearsal-review'


def library_rows(connect, search):
    # Re-verify identity and grants before accessing approved, bounded columns.
    metadata_probe(connect)
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database(), current_user, current_setting('transaction_read_only')")
        if cur.fetchone() != (DB, ROLE, 'on'):
            raise ValueError('Unexpected reader identity')
        cur.execute("""SELECT a.title, a.artifact_type, a.visibility, a.canonical_status,
                       count(d.id), count(d.id) FILTER (WHERE d.status='draft')
                       FROM creator_artifacts a LEFT JOIN creator_post_drafts d
                       ON d.artifact_id=a.id AND d.archived IS FALSE
                       WHERE a.archived IS FALSE AND strpos(lower(a.title),lower(%s))>0
                       GROUP BY a.id,a.title,a.artifact_type,a.visibility,a.canonical_status,a.created_at
                       ORDER BY a.created_at DESC,a.id DESC LIMIT 60""", (search,))
        return cur.fetchall()


def approved(token, header):
    if header.startswith('Bearer '):
        return hmac.compare_digest(header.encode(), ('Bearer '+token).encode())
    if header.startswith('Basic '):
        try: value=base64.b64decode(header[6:],validate=True)
        except (ValueError,binascii.Error): return False
        return hmac.compare_digest(value, (REVIEW_NAME+':'+token).encode())
    return False


def build_app(token, load):
    if not re.fullmatch(r'[a-f0-9]{64}',token): raise ValueError('Invalid rehearsal token')
    app=Flask(__name__,static_folder=None)
    @app.before_request
    def guard():
        if request.method!='GET': abort(405)
        if request.path not in ('/health','/library'): abort(404)
        if request.path=='/health':
            if request.query_string: abort(404)
            return None
        if not approved(token,request.headers.get('Authorization','')):
            return ('Private Creator rehearsal only',401,{'WWW-Authenticate':'Basic realm="Private Creator rehearsal", charset="UTF-8"'})
        if set(request.args)-{'q'} or len(request.args.getlist('q'))>1 or len(request.args.get('q',''))>100: abort(400)
    @app.after_request
    def headers(response):
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Content-Security-Policy']="default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        response.headers['Referrer-Policy']='no-referrer'
        return response
    @app.get('/health')
    def health(): return jsonify(status='ok')
    @app.get('/library')
    def library():
        search=request.args.get('q','').strip()
        try: rows=load(search)
        except Exception: return 'Private library blocked',503
        return render_template('private_library.html',rows=rows,search=search)
    return app


def create_app():
    host=validate_env(os.environ)
    token=read_secret(Path('/run/secrets/readonly-access-token'))
    password=read_secret(Path('/run/secrets/readonly-db-password'))
    def connect(): return psycopg.connect(host=host,port=5432,dbname=DB,user=ROLE,password=password,connect_timeout=4)
    return build_app(token,lambda search:library_rows(connect,search))
