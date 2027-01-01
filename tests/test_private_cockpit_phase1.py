import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from private_cockpit_phase1 import build_app, check_config, create_app, COLUMNS, SCOPE
from private_readonly_web import read_secret

TOKEN='a'*64
AUTH={'Authorization':'Basic '+base64.b64encode(('creator-owner-review:'+TOKEN).encode()).decode()}
HOST='creator-private-rehearsal-0123456789ab'

class CockpitPhase1Test(unittest.TestCase):
    def setUp(self):
        self.list=Mock(return_value=[(1,'<script>synthetic title</script>','image','private','draft',1,1)])
        self.detail=Mock(return_value=((1,'Synthetic title','<img src=x onerror=bad>summary','image','private','draft'), [('facebook','<script>draft</script>',['#synthetic'],'Review only','draft')]))
        self.client=build_app(TOKEN,self.list,self.detail).test_client()
    def test_owner_authenticated_list_and_detail(self):
        response=self.client.get('/library?q=synthetic',headers=AUTH)
        self.assertEqual(response.status_code,200);self.list.assert_called_once_with('synthetic')
        self.assertIn(b'/library/1',response.data);self.assertIn(b'&lt;script&gt;synthetic title&lt;/script&gt;',response.data)
        response=self.client.get('/library/1',headers=AUTH)
        self.assertEqual(response.status_code,200);self.detail.assert_called_once_with(1)
        self.assertIn(b'&lt;img src=x onerror=bad&gt;summary',response.data);self.assertIn(b'&lt;script&gt;draft&lt;/script&gt;',response.data)
        self.assertEqual(response.headers['Cache-Control'],'no-store');self.assertIn("default-src 'none'",response.headers['Content-Security-Policy'])
        self.assertNotIn('Set-Cookie',response.headers)
    def test_missing_invalid_old_principal_and_no_session(self):
        for headers in ({},{'Authorization':'Bearer '+'b'*64},{'Authorization':'Basic '+base64.b64encode(('rehearsal-review:'+TOKEN).encode()).decode()}):
            self.assertEqual(self.client.get('/library/1',headers=headers).status_code,401)
        self.list.assert_not_called();self.detail.assert_not_called()
    def test_denies_provider_model_mutation_worker_media_and_traversal(self):
        for path in ('/','/auth/google/login','/oauth/threads/callback','/model-photo-upload','/model-photo-inbox','/api/v1/intake/fan-fragments','/metrics','/engagement','/publish','/worker','/custom-posts/1/media','/library/1/media','/library/../etc/passwd','/library/%2e%2e%2fetc%2fpasswd','/library/1?path=/etc/passwd','/library/2147483648','/library/01'):
            self.assertEqual(self.client.get(path,headers=AUTH).status_code,404,path)
        for method in ('POST','PUT','PATCH','DELETE','HEAD','OPTIONS'):
            self.assertEqual(self.client.open('/library/1',method=method,headers=AUTH).status_code,405)
        self.assertEqual(self.client.get('/library?q=a&q=b',headers=AUTH).status_code,400)
        self.assertEqual(self.client.get('/library',headers={**AUTH,'Host':'public.example.test'}).status_code,400)
        self.assertEqual(self.client.get('/library',headers={**AUTH,'X-Forwarded-Host':'public.example.test'}).status_code,400)
        self.list.assert_not_called();self.detail.assert_not_called()
    def test_missing_artifact_and_redacted_failure(self):
        self.detail.return_value=None;self.assertEqual(self.client.get('/library/1',headers=AUTH).status_code,404)
        self.detail.side_effect=ValueError('synthetic sensitive trace');r=self.client.get('/library/1',headers=AUTH)
        self.assertEqual(r.status_code,503);self.assertNotIn(b'synthetic sensitive trace',r.data)
    def test_factory_fail_closed_scope_and_secrets(self):
        config={'CREATOR_COCKPIT_SCOPE':SCOPE,'CREATOR_READONLY_DB_HOST':HOST}
        self.assertEqual(check_config(config),HOST)
        for env in ({},{'CREATOR_READONLY_DB_HOST':HOST},{**config,'CREATOR_AUTH_REQUIRED':'false'},{**config,'OPENAI_API_KEY':'dummy'},{**config,'DATABASE_URL':'dummy'},{**config,'GOOGLE_ALLOWED_EMAILS':'dummy'},{**config,'HTTPS_PROXY':'dummy'},{**config,'CREATOR_COCKPIT_AUTH_BYPASS':'true'}):
            with self.assertRaises(ValueError):check_config(env)
        with patch.dict(os.environ,config,clear=True),patch('private_cockpit_phase1.read_secret',side_effect=FileNotFoundError):
            with self.assertRaises(FileNotFoundError):create_app()
        with patch.dict(os.environ,config,clear=True),patch('private_cockpit_phase1.read_secret',return_value=TOKEN):
            with self.assertRaises(ValueError):create_app()
        with patch.dict(os.environ,config,clear=True),patch('private_cockpit_phase1.read_secret',side_effect=[TOKEN,'b'*64]),patch('private_cockpit_phase1.psycopg.connect') as connect:
            app=create_app()
            self.assertEqual(app.test_client().get('/health').status_code,200)
            self.assertEqual(app.test_client().get('/library/1').status_code,401)
            connect.assert_not_called()
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'token';p.write_text(TOKEN);p.chmod(0o400);self.assertEqual(read_secret(p),TOKEN)
            p.chmod(0o644)
            with self.assertRaises(ValueError):read_secret(p)
            symlink=Path(td)/'symlink';symlink.symlink_to(p)
            with self.assertRaises(OSError):read_secret(symlink)
    def test_no_media_path_or_publication_columns(self):
        cols=set().union(*COLUMNS.values())
        self.assertNotIn('media_path',cols);self.assertNotIn('generated_metadata',cols);self.assertNotIn('external_post_id',cols)
        self.assertEqual(set(COLUMNS),{'creator_artifacts','creator_post_drafts'})
