"""Opt-in synthetic fixture only; never point to a restored or production DB."""
import os
import unittest
from pathlib import Path
import psycopg
from psycopg import sql
from private_readonly_web import DB, ROLE, TABLES, READABLE_COLUMNS, metadata_probe
from private_library_web import library_rows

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
        for name in sorted(TABLES):
            fields = {"creator_artifacts": "id integer PRIMARY KEY,title text,artifact_type text,visibility text,canonical_status text,archived boolean,created_at timestamp", "creator_post_drafts": "id integer PRIMARY KEY,artifact_id integer,archived boolean,status text"}.get(name,"id integer PRIMARY KEY")
            cls.db.execute(f'CREATE TABLE public.{name}({fields})')
        cls.db.execute("INSERT INTO creator_artifacts VALUES (1,'Synthetic private artifact','image','private','draft',false,now())")
        cls.db.execute("INSERT INTO creator_post_drafts VALUES (1,1,false,'draft'),(2,1,false,'approved'),(3,1,true,'draft')")
        for table, columns in READABLE_COLUMNS.items():
            cls.db.execute('GRANT SELECT ('+','.join(sorted(columns))+') ON '+table+' TO creator_rehearsal_reader')
        cls.db.execute('ALTER ROLE creator_rehearsal_reader IN DATABASE creator_private_rehearsal SET default_transaction_read_only=on')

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
