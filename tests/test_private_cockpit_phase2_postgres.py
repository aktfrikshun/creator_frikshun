"""Opt-in isolated synthetic-only PostgreSQL fixture. No target database access."""
import os,datetime as dt,unittest
from pathlib import Path
import psycopg
from psycopg import sql
from private_readonly_web import DB,TABLES
from private_cockpit_phase2 import READER,EDITOR,COLUMNS,list_posts,detail_post,edit_draft

SOCKET=os.environ.get('CREATOR_PHASE2_SYNTHETIC_SOCKET','');PORT=54398
CI_HOST=os.environ.get('CREATOR_PHASE2_SYNTHETIC_HOST','');FIXTURE_HOST='creator-private-rehearsal-0123456789ab'
REV=dt.datetime(2027,1,1,tzinfo=dt.timezone.utc)
@unittest.skipUnless(SOCKET or CI_HOST,'requires disposable synthetic-only PostgreSQL fixture')
class EditorPostgresTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if CI_HOST:
            assert not SOCKET and CI_HOST==FIXTURE_HOST and os.environ.get('CREATOR_PHASE2_SYNTHETIC_ONLY')=='1'
            cls.args={'host':CI_HOST,'port':5432,'user':'ci_fixture_admin','password':os.environ['CREATOR_PHASE2_SYNTHETIC_ADMIN_PASSWORD']}
            cls.read_args={'host':CI_HOST,'port':5432,'user':READER,'password':os.environ['CREATOR_PHASE2_SYNTHETIC_READER_PASSWORD']}
            cls.edit_args={'host':CI_HOST,'port':5432,'user':EDITOR,'password':os.environ['CREATOR_PHASE2_SYNTHETIC_EDITOR_PASSWORD']}
        else:
            path=Path(SOCKET);assert path.is_absolute() and path.name.startswith('creator-phase2-fixture-') and (path/'SYNTHETIC_ONLY').is_file()
            cls.args={'host':SOCKET,'port':PORT};cls.read_args={**cls.args,'user':READER};cls.edit_args={**cls.args,'user':EDITOR}
        cls.admin=psycopg.connect(**cls.args,dbname='postgres',autocommit=True)
        assert cls.admin.execute('SELECT count(*) FROM pg_database WHERE datname=%s',(DB,)).fetchone()==(0,)
        for role,login in [(READER,'LOGIN'),(EDITOR,'LOGIN'),('creator_cockpit_phase2_owner','NOLOGIN')]:
            assert cls.admin.execute('SELECT count(*) FROM pg_roles WHERE rolname=%s',(role,)).fetchone()==(0,)
            role_sql=sql.SQL('CREATE ROLE {} '+login+' NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS').format(sql.Identifier(role))
            if CI_HOST and role in (READER,EDITOR):role_sql+=sql.SQL(' PASSWORD {}').format(sql.Literal((cls.read_args if role==READER else cls.edit_args)['password']))
            cls.admin.execute(role_sql)
        cls.admin.execute('CREATE DATABASE creator_private_rehearsal');cls.db=psycopg.connect(**cls.args,dbname=DB,autocommit=True)
        cls.db.execute('REVOKE TEMP ON DATABASE creator_private_rehearsal FROM PUBLIC');cls.db.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC');cls.db.execute(f'GRANT USAGE ON SCHEMA public TO {READER}')
        for name in sorted(TABLES):
            cols={'creator_artifacts':'id integer PRIMARY KEY,title text,summary text,artifact_type text,visibility text,canonical_status text,archived boolean,created_at timestamptz','creator_post_drafts':'id integer PRIMARY KEY,artifact_id integer,platform text,caption text,hashtags json,call_to_action text,status text,archived boolean,updated_at timestamptz','creator_post_publications':'id integer PRIMARY KEY,post_draft_id integer'}.get(name,'id integer PRIMARY KEY')
            cls.db.execute(f'CREATE TABLE public.{name}({cols})')
        cls.db.execute("INSERT INTO creator_artifacts VALUES (1,'Synthetic private','Synthetic summary','image','private','draft',false,now()),(2,'Synthetic public','','image','public','draft',false,now()),(3,'Archived artifact','','image','private','draft',true,now())")
        for did,aid,status,archived in [(1,1,'draft',False),(2,1,'approved',False),(3,2,'draft',False),(4,1,'draft',True),(5,1,'draft',False),(6,3,'draft',False)]:
            cls.db.execute("INSERT INTO creator_post_drafts VALUES (%s,%s,'facebook','Original synthetic','[\"tag\"]','CTA',%s,%s,%s)",(did,aid,status,archived,REV))
        cls.db.execute('INSERT INTO creator_post_publications VALUES (1,5)')
        for table,cols in COLUMNS.items():cls.db.execute('GRANT SELECT ('+','.join(sorted(cols))+') ON public.'+table+' TO '+READER)
        cls.db.execute(f'ALTER ROLE {READER} IN DATABASE {DB} SET default_transaction_read_only=on')
        cls.db.execute("SET creator.private_editor_migration_scope='reviewed-private-editor-v1'")
        cls.db.execute((Path(__file__).parent.parent/'phase2/prepare_private_draft_editor.sql').read_text())
    @classmethod
    def tearDownClass(cls):cls.db.close();cls.admin.close()
    def connect_read(self):return psycopg.connect(**self.read_args,dbname=DB)
    def connect_edit(self):return psycopg.connect(**self.edit_args,dbname=DB)
    def test_exact_reader_and_editor_function(self):
        before=self.db.execute('SELECT id,artifact_id,platform,caption,hashtags::text,call_to_action,status,archived,updated_at FROM creator_post_drafts ORDER BY id').fetchall()
        self.assertEqual(len(list_posts(self.connect_read,'Synthetic')),2)
        self.assertIsNotNone(detail_post(self.connect_read,1));self.assertIsNone(detail_post(self.connect_read,3))
        # Every denied draft remains untouched (approved, public, archived, linked publication, archived artifact).
        for aid,did in ((1,2),(2,3),(1,4),(1,5),(3,6),(2,1)):
            self.assertEqual(edit_draft(self.connect_edit,aid,did,REV,'Forbidden',['tag'],'CTA'),'conflict')
        self.assertEqual(edit_draft(self.connect_edit,1,1,REV,'New synthetic',['tag','other'],'Review'),'saved')
        self.assertEqual(edit_draft(self.connect_edit,1,1,REV,'Stale replay',['tag'],'CTA'),'conflict')
        after=self.db.execute('SELECT id,artifact_id,platform,caption,hashtags::text,call_to_action,status,archived,updated_at FROM creator_post_drafts ORDER BY id').fetchall()
        self.assertEqual(before[1:],after[1:]);self.assertEqual(after[0][0:3],before[0][0:3]);self.assertEqual(after[0][6:8],before[0][6:8]);self.assertNotEqual(after[0][8],before[0][8]);self.assertEqual(after[0][3],'New synthetic')
        self.assertEqual(self.db.execute('SELECT count(*) FROM creator_post_publications').fetchone(),(1,))
        for stmt in ('SELECT * FROM creator_post_drafts','UPDATE creator_post_drafts SET caption=\'bad\' WHERE id=1','DELETE FROM creator_post_drafts WHERE id=1','CREATE TABLE prohibited(id int)'):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with self.connect_edit() as conn:conn.execute(stmt)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.connect_read() as conn:conn.execute('SELECT creator_private_editor.save_private_draft(1,1,now(),\'bad\',\'[]\'::jsonb,\'\')')

    def test_editor_privilege_drift_rejected_before_write(self):
        self.db.execute(f'GRANT SELECT (id) ON creator_post_drafts TO {EDITOR}')
        try:
            with self.assertRaises(ValueError):edit_draft(self.connect_edit,1,2,REV,'Blocked',['tag'],'CTA')
        finally:self.db.execute(f'REVOKE SELECT (id) ON creator_post_drafts FROM {EDITOR}')
        self.db.execute('GRANT EXECUTE ON FUNCTION creator_private_editor.save_private_draft(integer,integer,timestamptz,text,jsonb,text) TO PUBLIC')
        try:
            with self.assertRaises(ValueError):edit_draft(self.connect_edit,1,2,REV,'Blocked',['tag'],'CTA')
        finally:self.db.execute('REVOKE ALL ON FUNCTION creator_private_editor.save_private_draft(integer,integer,timestamptz,text,jsonb,text) FROM PUBLIC')
