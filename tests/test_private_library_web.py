import base64
import unittest
from unittest.mock import Mock
from private_library_web import build_app

TOKEN='a'*64
AUTH={'Authorization':'Basic '+base64.b64encode(('rehearsal-review:'+TOKEN).encode()).decode()}
class PrivateLibraryTest(unittest.TestCase):
    def setUp(self):
        self.load=Mock(return_value=[('<script>synthetic</script>','image','private','draft',5,5)])
        self.client=build_app(TOKEN,self.load).test_client()
    def test_review_synthetic_library_and_search(self):
        r=self.client.get('/library?q=synthetic',headers=AUTH)
        self.assertEqual(r.status_code,200); self.load.assert_called_once_with('synthetic')
        self.assertIn(b'FrikShun Creator',r.data); self.assertIn(b'&lt;script&gt;synthetic&lt;/script&gt;',r.data)
        self.assertNotIn(b'<script>synthetic',r.data); self.assertIn(b'5 drafts',r.data)
        self.assertEqual(r.headers['Cache-Control'],'no-store'); self.assertIn("default-src 'none'",r.headers['Content-Security-Policy'])
    def test_no_unauthenticated_or_other_routes(self):
        self.assertEqual(self.client.get('/library').status_code,401)
        for route in ('/','/oauth/threads/callback','/model-photo-upload','/metrics','/publish','/custom-posts/1/media'):
            self.assertEqual(self.client.get(route,headers=AUTH).status_code,404)
        for method in ('POST','HEAD','PUT','PATCH','DELETE','OPTIONS'):
            self.assertEqual(self.client.open('/library',method=method,headers=AUTH).status_code,405)
        for query in ('x=1','q=a&q=b','q='+'a'*101):
            self.assertEqual(self.client.get('/library?'+query,headers=AUTH).status_code,400)
        self.load.assert_not_called()
    def test_failure_redacted(self):
        self.load.side_effect=ValueError('synthetic private diagnostic')
        r=self.client.get('/library',headers=AUTH)
        self.assertEqual(r.status_code,503); self.assertNotIn(b'synthetic private diagnostic',r.data)
