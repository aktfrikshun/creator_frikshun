import unittest
from unittest.mock import Mock
from private_readonly_web import build_app, validate_env

TOKEN = "a" * 64
HOST = "creator-private-rehearsal-0123456789ab"

class ReadonlyWebTest(unittest.TestCase):
    def setUp(self):
        self.probe = Mock(return_value={"status":"ok","schema_verified":True,"reader_verified":True})
        self.client = build_app(TOKEN, self.probe).test_client()
        self.auth = {"Authorization":"Bearer " + TOKEN}

    def test_allowlisted_health_and_authenticated_metadata(self):
        self.assertEqual(self.client.get('/health').status_code,200)
        self.probe.assert_not_called()
        response=self.client.get('/private/status',headers=self.auth)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json,{"status":"ok","schema_verified":True,"reader_verified":True})
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.probe.assert_called_once()

    def test_unauthorized_and_every_other_route_rejected(self):
        self.assertEqual(self.client.get('/private/status').status_code,401)
        self.assertEqual(self.client.get('/private/status',headers={'Authorization':'Bearer '+ 'b'*64}).status_code,401)
        for route in ('/', '/auth/google/login','/oauth/threads/callback','/model-photo-upload','/publish','/custom-posts/new','/metrics','/private/status?x=1'):
            self.assertEqual(self.client.get(route,headers=self.auth).status_code,404)
        for method in ('POST','PUT','PATCH','DELETE','OPTIONS','HEAD'):
            self.assertEqual(self.client.open('/private/status',method=method,headers=self.auth).status_code,405)
        self.probe.assert_not_called()

    def test_probe_failure_redacted(self):
        self.probe.side_effect=ValueError('synthetic secret diagnostic')
        response=self.client.get('/private/status',headers=self.auth)
        self.assertEqual(response.status_code,503)
        self.assertEqual(response.json,{'status':'blocked'})

    def test_env_guards(self):
        self.assertEqual(validate_env({'CREATOR_READONLY_DB_HOST':HOST}),HOST)
        for key in ('GOOGLE_ALLOWED_EMAILS','OPENAI_API_KEY','AWS_ACCESS_KEY_ID','FACEBOOK_DRY_RUN','FLASK_SECRET_KEY','DATABASE_URL','PGPASSWORD','MODEL_SUBMISSION_PUBLIC_ENABLED'):
            with self.assertRaises(ValueError): validate_env({'CREATOR_READONLY_DB_HOST':HOST,key:'dummy'})
        with self.assertRaises(ValueError): validate_env({'CREATOR_READONLY_DB_HOST':'localhost'})
