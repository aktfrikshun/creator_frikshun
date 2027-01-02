import base64,datetime as dt,time,unittest
from unittest.mock import Mock
from private_cockpit_phase2 import build_app,check_config,sign,SCOPE,PUBLIC_ORIGIN,PUBLIC_HOST

TOKEN='a'*64
AUTH={'Authorization':'Basic '+base64.b64encode(('creator-owner-review:'+TOKEN).encode()).decode()}
REV=dt.datetime(2027,1,1,tzinfo=dt.timezone.utc)
BASE='http://'+PUBLIC_HOST
class PublicHTTPSFixture(unittest.TestCase):
    def setUp(self):
        self.load=Mock(return_value=[])
        self.detail=Mock(return_value=((1,'Synthetic artifact','Synthetic summary','private','draft'),[(2,'facebook','Fixture caption',['tag'],'CTA','draft',REV)]))
        self.save=Mock(return_value='saved')
        self.client=build_app(TOKEN,self.load,self.detail,self.save,public_origin=PUBLIC_ORIGIN).test_client()
    def form(self):
        expiry=int(time.time())+600;rev=REV.isoformat()
        return {'caption':'Synthetic edit','hashtags':'tag','cta':'Review','revision':rev,'expires':str(expiry),'csrf':sign(TOKEN,1,2,rev,expiry)}
    def test_public_root_auth_and_no_cache(self):
        for path in ('/','/library','/library/1'):
            r=self.client.get(path,base_url=BASE);self.assertEqual(r.status_code,401)
            self.assertIn('no-store',r.headers['Cache-Control']);self.assertEqual(r.headers['Vary'],'Authorization')
            self.assertEqual(r.headers['Strict-Transport-Security'],'max-age=31536000')
            self.assertNotIn(b'Synthetic',r.data)
        self.load.assert_not_called();self.detail.assert_not_called()
        r=self.client.get('/',base_url=BASE,headers=AUTH);self.assertEqual(r.status_code,302);self.assertEqual(r.location,'/library')
        r=self.client.get('/library/1',base_url=BASE,headers=AUTH);self.assertEqual(r.status_code,200)
        self.assertIn(b'Synthetic artifact',r.data);self.assertIn('no-store',r.headers['Cache-Control'])
    def test_only_exact_canonical_host_and_no_forwarded_headers(self):
        for host in ('http://localhost','http://127.0.0.1','http://creator.frikshun.com:8080','http://evil.test'):
            self.assertEqual(self.client.get('/library',base_url=host,headers=AUTH).status_code,400)
        for header in ('Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto'):
            self.assertEqual(self.client.get('/library',base_url=BASE,headers={**AUTH,header:'https'}).status_code,400)
        self.load.assert_not_called()
        self.assertEqual(self.client.get('/health',base_url='http://127.0.0.1:5050').status_code,200)
    def test_https_browser_origin_fixed_even_internal_http(self):
        target='/library/1/draft/2/save'
        for origin in ('http://creator.frikshun.com','https://evil.test','https://creator.frikshun.com:5050',None):
            headers=AUTH if origin is None else {**AUTH,'Origin':origin}
            self.assertEqual(self.client.post(target,base_url=BASE,headers=headers,data=self.form()).status_code,403)
        self.save.assert_not_called()
        r=self.client.post(target,base_url=BASE,headers={**AUTH,'Origin':PUBLIC_ORIGIN},data=self.form());self.assertEqual(r.status_code,303)
        self.save.assert_called_once()
    def test_public_routes_and_public_config_still_fail_closed(self):
        for path in ('/publish','/oauth/google/callback','/metrics','/model-photo-upload','/library/1/media'):
            self.assertEqual(self.client.get(path,base_url=BASE,headers=AUTH).status_code,404)
        env={'CREATOR_COCKPIT_SCOPE':SCOPE,'CREATOR_READONLY_DB_HOST':'creator-private-rehearsal-0123456789ab','CREATOR_COCKPIT_PUBLIC_ORIGIN':PUBLIC_ORIGIN}
        self.assertEqual(check_config(env),env['CREATOR_READONLY_DB_HOST'])
        for value in ('https://example.test','http://creator.frikshun.com','https://creator.frikshun.com/',''):
            with self.assertRaises(ValueError):check_config({**env,'CREATOR_COCKPIT_PUBLIC_ORIGIN':value})
        with self.assertRaises(ValueError):check_config({**env,'GOOGLE_CLIENT_ID':'synthetic'})
