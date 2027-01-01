"""Opt-in synthetic fixture only; never point to a restored or production DB."""
import os
import unittest
from pathlib import Path
import psycopg
from psycopg import sql
from private_readonly_web import DB, ROLE, TABLES, READABLE_COLUMNS, metadata_probe
from private_library_web import library_rows
from private_cockpit_phase1 import ROLE as COCKPIT_ROLE, COLUMNS as COCKPIT_COLUMNS, list_posts, detail_post, build_app

SOCKET = os.environ.get('CREATOR_SYNTHETIC_TEST_SOCKET','')
PORT = 54397
CI_HOST = os.environ.get('CREATOR_SYNTHETIC_TEST_HOST','')
CI_FIXTURE_HOST = 'creator-private-rehearsal-0123456789ab'

@unittest.skipUnless(SOCKET or CI_HOST, 'requires isolated synthetic PostgreSQL fixture')
class ReadonlyPostgresTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if CI_HOST:
            assert not SOCKET and CI_HOST==CI_FIXTURE_HOST and os.environ.get('CREATOR_SYNTHETIC_TEST_ONLY')=='1'
            cls.admin_args={'host':CI_HOST,'port':5432,'user':'ci_fixture_admin','password':os.environ['CREATOR_SYNTHETIC_ADMIN_PASSWORD']}
            cls.reader_args={'host':CI_HOST,'port':5432,'user':ROLE,'password':os.environ['CREATOR_SYNTHETIC_READER_PASSWORD']}
        else:
            path=Path(SOCKET)
            assert path.is_absolute() and path.name.startswith('creator-ro-fixture-') and (path/'SYNTHETIC_ONLY').is_file()
            cls.admin_args={'host':SOCKET,'port':PORT}
            cls.reader_args={'host':SOCKET,'port':PORT,'user':ROLE}
        cls.admin=psycopg.connect(**cls.admin_args,dbname='postgres',autocommit=True)
        assert cls.admin.execute('SELECT count(*) FROM pg_database WHERE datname=%s',(DB,)).fetchone()==(0,)
        assert cls.admin.execute('SELECT count(*) FROM pg_roles WHERE rolname=%s',(ROLE,)).fetchone()==(0,)
        role_sql=sql.SQL('CREATE ROLE creator_rehearsal_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
        if CI_HOST: role_sql+=sql.SQL(' PASSWORD {}').format(sql.Literal(cls.reader_args['password']))
        cls.admin.execute(role_sql)
        cls.admin.execute('CREATE DATABASE creator_private_rehearsal')
        cls.db=psycopg.connect(**cls.admin_args,dbname=DB,autocommit=True)
        cls.db.execute('REVOKE TEMP ON DATABASE creator_private_rehearsal FROM PUBLIC')
        cls.db.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
        cls.db.execute('GRANT USAGE ON SCHEMA public TO creator_rehearsal_reader')
        cockpit_sql=sql.SQL('CREATE ROLE creator_cockpit_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
        if CI_HOST:
            cockpit_password=os.environ.get('CREATOR_SYNTHETIC_COCKPIT_PASSWORD')
            if cockpit_password: cockpit_sql+=sql.SQL(' PASSWORD {}').format(sql.Literal(cockpit_password))
            cls.cockpit_args={'host':CI_HOST,'port':5432,'user':COCKPIT_ROLE,'password':cockpit_password}
        else: cls.cockpit_args={'host':SOCKET,'port':PORT,'user':COCKPIT_ROLE}
        cls.admin.execute(cockpit_sql)
        cls.db.execute('GRANT USAGE ON SCHEMA public TO creator_cockpit_reader')
        for name in sorted(TABLES):
            fields = {"creator_artifacts": "id integer PRIMARY KEY,title text,summary text,artifact_type text,visibility text,canonical_status text,archived boolean,created_at timestamp", "creator_post_drafts": "id integer PRIMARY KEY,artifact_id integer,platform text,caption text,hashtags jsonb,call_to_action text,archived boolean,status text"}.get(name,"id integer PRIMARY KEY")
            cls.db.execute(f'CREATE TABLE public.{name}({fields})')
        cls.db.execute("INSERT INTO creator_artifacts VALUES (1,'Synthetic private artifact','Synthetic summary','image','private','draft',false,now())")
        cls.db.execute("INSERT INTO creator_post_drafts (id,artifact_id,platform,caption,hashtags,call_to_action,archived,status) VALUES (1,1,'facebook','Synthetic draft','[\"tag\"]','Review',false,'draft'),(2,1,'threads','Synthetic second','[]','',false,'approved'),(3,1,'x','Archived','[]','',true,'draft')")
        for table, columns in READABLE_COLUMNS.items():
            cls.db.execute('GRANT SELECT ('+','.join(sorted(columns))+') ON '+table+' TO creator_rehearsal_reader')
        cls.db.execute('ALTER ROLE creator_rehearsal_reader IN DATABASE creator_private_rehearsal SET default_transaction_read_only=on')
        for table, columns in COCKPIT_COLUMNS.items():
            cls.db.execute('GRANT SELECT ('+','.join(sorted(columns))+') ON '+table+' TO creator_cockpit_reader')
        cls.db.execute('ALTER ROLE creator_cockpit_reader IN DATABASE creator_private_rehearsal SET default_transaction_read_only=on')

    @classmethod
    def tearDownClass(cls):
        cls.db.close(); cls.admin.close()

    def reader(self):
        return psycopg.connect(**self.reader_args,dbname=DB)

    def test_metadata_and_independent_permissions(self):
        self.assertEqual(metadata_probe(self.reader),{'status':'ok','schema_verified':True,'reader_verified':True})
        with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):
            with self.reader() as conn: conn.execute('INSERT INTO creator_artifacts VALUES (2)')
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.reader() as conn:
                conn.execute('SET TRANSACTION READ WRITE')
                conn.execute('INSERT INTO creator_artifacts VALUES (2)')
        self.assertEqual(self.db.execute('SELECT count(*) FROM creator_artifacts').fetchone(),(1,))

    def test_synthetic_library_query_is_bounded_and_literal(self):
        expected=[('Synthetic private artifact','image','private','draft',2,1)]
        self.assertEqual(library_rows(self.reader,''),expected)
        self.assertEqual(library_rows(self.reader,'PRIVATE'),expected)
        self.assertEqual(library_rows(self.reader,"x' OR 1=1--"),[])
        self.assertEqual(self.db.execute('SELECT count(*) FROM creator_artifacts').fetchone(),(1,))

    def test_privilege_and_schema_drift_fail_closed(self):
        self.db.execute('GRANT UPDATE ON creator_artifacts TO creator_rehearsal_reader')
        try:
            with self.assertRaises(ValueError): metadata_probe(self.reader)
        finally:
            self.db.execute('REVOKE UPDATE ON creator_artifacts FROM creator_rehearsal_reader')
        self.db.execute('CREATE TABLE unapproved_table(id integer)')
        try:
            with self.assertRaises(ValueError): metadata_probe(self.reader)
        finally:
            self.db.execute('DROP TABLE unapproved_table')

    @unittest.skipIf(CI_HOST and not os.environ.get('CREATOR_SYNTHETIC_COCKPIT_PASSWORD'), 'Phase 1 TCP synthetic proof requires distinct generated fixture password')
    def test_phase1_get_readonly_and_exact_columns(self):
        def connect():return psycopg.connect(**self.cockpit_args,dbname=DB)
        before=self.db.execute("SELECT (SELECT json_agg(a ORDER BY id) FROM creator_artifacts a),(SELECT json_agg(d ORDER BY id) FROM creator_post_drafts d)").fetchone()
        client=build_app('a'*64,lambda q:list_posts(connect,q),lambda aid:detail_post(connect,aid)).test_client()
        auth={'Authorization':'Bearer '+'a'*64}
        self.assertEqual(client.get('/library',headers=auth).status_code,200)
        detail=client.get('/library/1',headers=auth);self.assertEqual(detail.status_code,200);self.assertIn(b'Synthetic draft',detail.data);self.assertNotIn(b'Archived',detail.data)
        self.assertEqual(client.get('/library/2',headers=auth).status_code,404)
        self.assertEqual(client.get('/library?q=x%27%20OR%201%3D1--',headers=auth).status_code,200)
        self.assertEqual(client.post('/library/1',headers=auth).status_code,405)
        self.assertEqual(self.db.execute("SELECT (SELECT json_agg(a ORDER BY id) FROM creator_artifacts a),(SELECT json_agg(d ORDER BY id) FROM creator_post_drafts d)").fetchone(),before)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with connect() as conn:
                conn.execute('SET TRANSACTION READ WRITE');conn.execute("UPDATE creator_post_drafts SET caption='forbidden' WHERE id=1")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with connect() as conn:conn.execute('SELECT * FROM creator_fans')
        self.db.execute('GRANT SELECT ON creator_fans TO creator_cockpit_reader')
        try:self.assertEqual(client.get('/library/1',headers=auth).status_code,503)
        finally:self.db.execute('REVOKE SELECT ON creator_fans FROM creator_cockpit_reader')
