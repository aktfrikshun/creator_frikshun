import datetime as dt,time,unittest
from unittest.mock import Mock,patch
from private_cockpit_phase2 import build_app,sign,check_config,SCOPE

TOKEN='a'*64;AUTH={'Authorization':'Bearer '+TOKEN};ORIGIN={**AUTH,'Origin':'http://localhost'}
REV=dt.datetime(2027,1,1,tzinfo=dt.timezone.utc)
class EditorTest(unittest.TestCase):
    def setUp(self):
        self.load=Mock(return_value=[]);self.detail=Mock(return_value=((1,'Synthetic artifact','Synthetic summary','private','draft'),[(2,'facebook','<script>draft</script>',['tag'],'CTA','draft',REV)]));self.save=Mock(return_value='saved');self.client=build_app(TOKEN,self.load,self.detail,self.save).test_client()
    def form(self,**kw):
        expiry=int(time.time())+600;rev=REV.isoformat();return {'caption':'Edited synthetic caption','hashtags':'tag\nother','cta':'Review','revision':rev,'expires':str(expiry),'csrf':sign(TOKEN,1,2,rev,expiry),**kw}
    def test_exact_auth_csrf_origin_and_success(self):
        r=self.client.get('/library/1',headers=AUTH);self.assertEqual(r.status_code,200);self.assertIn(b'&lt;script&gt;draft&lt;/script&gt;',r.data);self.assertIn(b'Save private draft text',r.data);self.save.assert_not_called()
        r=self.client.post('/library/1/draft/2/save',data=self.form(),headers=ORIGIN);self.assertEqual(r.status_code,303);self.save.assert_called_once_with(1,2,REV,'Edited synthetic caption',['tag','other'],'Review')
    def test_reject_unauth_cross_origin_wrong_csrf_and_route(self):
        for header,form,code in [({},self.form(),401),(AUTH,self.form(),403),({**AUTH,'Origin':'https://example.test'},self.form(),403),(ORIGIN,self.form(csrf='0'*64),403),(ORIGIN,self.form(caption='x'*6001),400)]:
            self.assertEqual(self.client.post('/library/1/draft/2/save',headers=header,data=form).status_code,code)
        self.assertEqual(self.client.post('/library/1/draft/3/save',headers=ORIGIN,data=self.form()).status_code,403)
        for path in ('/publish','/oauth/threads/callback','/model-photo-upload','/worker','/metrics','/library/1/media','/library/../etc/passwd','/library/1/draft/2/approve'):
            self.assertEqual(self.client.get(path,headers=AUTH).status_code,404);self.assertEqual(self.client.post(path,headers=ORIGIN,data=self.form()).status_code,404)
        self.save.assert_not_called()
    def test_expiration_and_conflict(self):
        old=int(time.time())-1;self.assertEqual(self.client.post('/library/1/draft/2/save',headers=ORIGIN,data=self.form(expires=str(old),csrf=sign(TOKEN,1,2,REV.isoformat(),old))).status_code,403)
        self.save.return_value='conflict';self.assertEqual(self.client.post('/library/1/draft/2/save',headers=ORIGIN,data=self.form()).status_code,409)
    def test_configuration_guard(self):
        env={'CREATOR_COCKPIT_SCOPE':SCOPE,'CREATOR_READONLY_DB_HOST':'creator-private-rehearsal-0123456789ab'};self.assertEqual(check_config(env),env['CREATOR_READONLY_DB_HOST'])
        for key in ('OPENAI_API_KEY','DATABASE_URL','CREATOR_AUTH_REQUIRED','HTTPS_PROXY'):
            with self.assertRaises(ValueError):check_config({**env,key:'dummy'})
        with self.assertRaises(ValueError):check_config({})
