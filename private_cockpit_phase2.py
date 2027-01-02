"""Private draft-only editor candidate; no provider or media capability."""
import datetime as dt,hashlib,hmac,json,os,re,time
from pathlib import Path
from flask import Flask,abort,jsonify,redirect,render_template,request,url_for
import psycopg
from psycopg.types.json import Jsonb
from private_readonly_web import DB,metadata_probe,read_secret,validate_env
from private_cockpit_phase1 import authenticated,COLUMNS as PHASE1_COLUMNS

READER='creator_cockpit_phase2_reader'; EDITOR='creator_cockpit_phase2_editor'
SCOPE='owner-private-draft-editor-v1'
PUBLIC_ORIGIN='https://creator.frikshun.com'
PUBLIC_HOST='creator.frikshun.com'
COLUMNS={**PHASE1_COLUMNS,'creator_post_drafts':PHASE1_COLUMNS['creator_post_drafts']|{'updated_at'}}
MAX_FORM_BYTES=65536
FUNCTION_BODY_MD5='f62c258202b2ce80da0fff66fd8aacaa'

def check_config(env):
    if env.get('CREATOR_COCKPIT_SCOPE')!=SCOPE:raise ValueError('Exact private editor scope required')
    if any(k.startswith('CREATOR_') and k not in {'CREATOR_COCKPIT_SCOPE','CREATOR_READONLY_DB_HOST','CREATOR_COCKPIT_PUBLIC_ORIGIN'} for k in env):raise ValueError('Unexpected Creator configuration')
    if any(env.get(k) for k in ('SECRET_KEY','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy')):raise ValueError('Unexpected session/proxy configuration')
    if 'CREATOR_COCKPIT_PUBLIC_ORIGIN' in env and env['CREATOR_COCKPIT_PUBLIC_ORIGIN']!=PUBLIC_ORIGIN:raise ValueError('Unexpected canonical HTTPS origin')
    return validate_env(env)

def reader_identity(cur):
    cur.execute("SELECT current_database(),current_user,current_setting('transaction_read_only')")
    if cur.fetchone()!=(DB,READER,'on'):raise ValueError('Unexpected reader identity')

def list_posts(connect,q):
    metadata_probe(connect,expected_role=READER,readable_columns=COLUMNS)
    with connect() as conn,conn.cursor() as cur:
        reader_identity(cur)
        cur.execute("""SELECT a.id,a.title,left(coalesce(a.summary,''),2000),a.visibility,a.canonical_status,count(d.id) FILTER (WHERE d.status='draft') FROM public.creator_artifacts a LEFT JOIN public.creator_post_drafts d ON d.artifact_id=a.id AND d.archived IS FALSE WHERE a.archived IS FALSE AND strpos(lower(a.title),lower(%s))>0 GROUP BY a.id,a.title,a.summary,a.visibility,a.canonical_status,a.created_at ORDER BY a.created_at DESC,a.id DESC LIMIT 60""",(q,))
        return cur.fetchall()

def detail_post(connect,aid):
    metadata_probe(connect,expected_role=READER,readable_columns=COLUMNS)
    with connect() as conn,conn.cursor() as cur:
        reader_identity(cur)
        cur.execute("SELECT id,title,left(coalesce(summary,''),8000),visibility,canonical_status FROM public.creator_artifacts WHERE id=%s AND archived IS FALSE",(aid,));artifact=cur.fetchone()
        if not artifact:return None
        cur.execute("SELECT id,platform,caption,hashtags,call_to_action,status,updated_at FROM public.creator_post_drafts WHERE artifact_id=%s AND archived IS FALSE ORDER BY platform,id LIMIT 20",(aid,))
        return artifact,cur.fetchall()

def edit_draft(connect,aid,did,revision,caption,tags,cta):
    with connect() as conn,conn.cursor() as cur:
        cur.execute("SELECT current_database(),current_user,current_setting('transaction_read_only'),has_database_privilege(current_user,current_database(),'CREATE,TEMP'),has_schema_privilege(current_user,'public','CREATE')")
        if cur.fetchone()!=(DB,EDITOR,'off',False,False):raise ValueError('Unexpected editor identity')
        cur.execute("SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls,EXISTS(SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid) FROM pg_roles WHERE rolname=current_user")
        if cur.fetchone()!=(False,False):raise ValueError('Unexpected editor privileges')
        cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f') AND (has_table_privilege(current_user,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') OR has_any_column_privilege(current_user,c.oid,'SELECT,INSERT,UPDATE,REFERENCES'))")
        if cur.fetchone()!=(0,):raise ValueError('Editor has direct table access')
        cur.execute("""SELECT md5(p.prosrc),p.prosecdef,p.proconfig,r.rolname,
                          NOT r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolcreatedb AND NOT r.rolcreaterole AND NOT r.rolreplication AND NOT r.rolbypassrls AND NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=r.oid),
                          has_function_privilege(current_user,p.oid,'EXECUTE'),
                          EXISTS(SELECT 1 FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a WHERE a.grantee=0 AND a.privilege_type='EXECUTE'),
                          has_schema_privilege(current_user,'creator_private_editor','CREATE')
                          FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace JOIN pg_roles r ON r.oid=p.proowner
                          WHERE n.nspname='creator_private_editor' AND p.oid=to_regprocedure('creator_private_editor.save_private_draft(integer,integer,timestamptz,text,jsonb,text)')""")
        if cur.fetchone()!=(FUNCTION_BODY_MD5,True,['search_path=pg_catalog'],'creator_cockpit_phase2_owner',True,True,False,False):raise ValueError('Editor function identity or privilege drift')
        cur.execute("SELECT creator_private_editor.save_private_draft(%s,%s,%s,%s,%s,%s)",(aid,did,revision,caption,Jsonb(tags),cta));result=cur.fetchone()[0]
        if result not in ('saved','conflict','invalid'):raise ValueError('Unexpected editor result')
        return result

def sign(token,aid,did,revision,expires):
    body=f'creator-draft-save-v1|{aid}|{did}|{revision}|{expires}'
    return hmac.new(bytes.fromhex(token),body.encode(),hashlib.sha256).hexdigest()

def parse_form(form):
    needed={'caption','hashtags','cta','revision','expires','csrf'}
    if set(form)!=needed or any(len(form.getlist(k))!=1 for k in needed):raise ValueError('Unexpected form')
    caption=form['caption'];cta=form['cta'];tags=[x.strip() for x in form['hashtags'].split('\n') if x.strip()]
    if len(caption)>6000 or len(cta)>200 or len(tags)>30 or any(len(x)>100 for x in tags):raise ValueError('Invalid bounded draft text')
    if any('\x00' in x for x in [caption,cta,*tags]):raise ValueError('Invalid text')
    revision=form['revision'];stamp=dt.datetime.fromisoformat(revision)
    if stamp.tzinfo is None or len(revision)>40:raise ValueError('Invalid revision')
    expires=int(form['expires']);return caption,tags,cta,revision,stamp,expires,form['csrf']

def build_app(token,load_list,load_detail,save_draft,*,public_origin=None):
    if not re.fullmatch(r'[a-f0-9]{64}',token):raise ValueError('Invalid owner token')
    if public_origin not in (None,PUBLIC_ORIGIN):raise ValueError('Unexpected canonical HTTPS origin')
    public=public_origin==PUBLIC_ORIGIN
    app=Flask(__name__,static_folder=None);app.config.update(TRUSTED_HOSTS=['localhost','127.0.0.1',*( [PUBLIC_HOST] if public else [])],MAX_CONTENT_LENGTH=MAX_FORM_BYTES)
    @app.before_request
    def gate():
        if any(k in request.headers for k in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto')):abort(400)
        # Public mode is strictly a fixed-origin application behind an independently
        # verified HTTPS-only origin-authenticated reverse proxy. Do not trust viewer
        # forwarding headers; the proxy must remove them before backend delivery.
        if public and request.path!='/health' and request.host!=PUBLIC_HOST:abort(400)
        if public and request.path=='/health' and request.host not in (PUBLIC_HOST,'localhost','127.0.0.1','localhost:5050','127.0.0.1:5050'):abort(400)
        read=request.method=='GET' and (request.path in ('/health','/library') or (public and request.path=='/') or re.fullmatch(r'/library/[1-9][0-9]{0,9}',request.path))
        write=request.method=='POST' and re.fullmatch(r'/library/[1-9][0-9]{0,9}/draft/[1-9][0-9]{0,9}/save',request.path)
        if not read and not write:abort(404 if request.method in ('GET','POST') else 405)
        if request.path!='/library' and request.query_string:abort(404)
        if request.path=='/health':return None
        if not authenticated(token,request.headers.get('Authorization','')):return ('Owner-private Creator editor',401,{'WWW-Authenticate':'Basic realm="Owner-private Creator editor", charset="UTF-8"'})
        if request.path=='/library' and (set(request.args)-{'q'} or len(request.args.getlist('q'))>1 or len(request.args.get('q',''))>100):abort(400)
        if write:
            expected_origin=PUBLIC_ORIGIN if public else request.host_url.rstrip('/')
            if request.headers.get('Origin')!=expected_origin or request.mimetype!='application/x-www-form-urlencoded':abort(403)
    @app.after_request
    def headers(response):
        response.headers['Cache-Control']='no-store, private, max-age=0' if public else 'no-store';response.headers['X-Content-Type-Options']='nosniff';response.headers['Content-Security-Policy']="default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'";response.headers['Referrer-Policy']='no-referrer'
        if public:
            response.headers['Pragma']='no-cache';response.headers['Vary']='Authorization';response.headers['Strict-Transport-Security']='max-age=31536000'
        return response
    @app.get('/health')
    def health():return jsonify(status='ok')
    if public:
        @app.get('/')
        def home():return redirect(url_for('library'),code=302)
    @app.get('/library')
    def library():
        q=request.args.get('q','').strip()
        try:rows=load_list(q)
        except Exception:return 'Private Creator view blocked',503
        return render_template('private_editor_library.html',rows=rows,q=q)
    @app.get('/library/<int:aid>')
    def detail(aid):
        if not 1<=aid<=2147483647:abort(404)
        try:result=load_detail(aid)
        except Exception:return 'Private Creator view blocked',503
        if not result:abort(404)
        artifact,drafts=result;forms=[];expires=int(time.time())+600
        for did,platform,caption,tags,cta,status,revision in drafts:
            rev=revision.isoformat() if revision and revision.tzinfo else None
            editable=artifact[3]=='private' and status=='draft' and rev is not None
            forms.append((did,platform,caption,tags,cta,status,editable,rev,expires,sign(token,aid,did,rev,expires) if editable else ''))
        return render_template('private_editor_detail.html',artifact=artifact,forms=forms)
    @app.post('/library/<int:aid>/draft/<int:did>/save')
    def save(aid,did):
        if not (1<=aid<=2147483647 and 1<=did<=2147483647):abort(404)
        try:caption,tags,cta,rev,stamp,expires,csrf=parse_form(request.form)
        except (ValueError,TypeError,OverflowError):abort(400)
        now=int(time.time())
        if not now<=expires<=now+600 or not hmac.compare_digest(csrf,sign(token,aid,did,rev,expires)):abort(403)
        try:result=save_draft(aid,did,stamp,caption,tags,cta)
        except Exception:return 'Private draft save blocked',503
        if result=='saved':return redirect(url_for('detail',aid=aid),code=303)
        if result=='conflict':return 'Draft cannot be edited or has changed; reload review.',409
        return 'Invalid draft text',400
    return app

def create_app():
    host=check_config(os.environ)
    token=read_secret(Path('/run/secrets/creator-editor-access-token'));reader=read_secret(Path('/run/secrets/creator-editor-reader-password'));editor=read_secret(Path('/run/secrets/creator-editor-write-password'))
    if len({token,reader,editor})!=3:raise ValueError('Distinct owner/reader/editor credentials required')
    def connect_read():return psycopg.connect(host=host,port=5432,dbname=DB,user=READER,password=reader,connect_timeout=4,options='-c default_transaction_read_only=on -c statement_timeout=5000')
    def connect_edit():return psycopg.connect(host=host,port=5432,dbname=DB,user=EDITOR,password=editor,connect_timeout=4,options='-c statement_timeout=5000 -c lock_timeout=2000')
    return build_app(token,lambda q:list_posts(connect_read,q),lambda a:detail_post(connect_read,a),lambda *args:edit_draft(connect_edit,*args),public_origin=os.environ.get('CREATOR_COCKPIT_PUBLIC_ORIGIN'))
