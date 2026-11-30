import unittest
from unittest.mock import patch
import firebase_login as fl

class FirebaseLoginTests(unittest.TestCase):
    def claims(self):
        return {"aud":"countarc-test","iss":"https://securetoken.google.com/countarc-test",
                "sub":"firebase-uid","email":"test@example.com","email_verified":True,
                "auth_time":1000,"firebase":{"sign_in_provider":"google.com","identities":{"google.com":["google-sub"]}}}
    def test_preserve_google_subject(self):
        self.assertEqual(fl.identity(self.claims(),"countarc-test",1001)["sub"],"google-sub")
    def test_wrong_project(self):
        with self.assertRaises(ValueError):
            fl.identity(self.claims(),"other",1001)
    def test_expired_auth(self):
        with self.assertRaises(ValueError):
            fl.identity(self.claims(),"countarc-test",1601)
    def test_unverified_email(self):
        claims=self.claims()
        claims["email_verified"]=False
        with self.assertRaises(ValueError):
            fl.identity(claims,"countarc-test",1001)
    def test_wrong_provider(self):
        claims=self.claims()
        claims["firebase"]["sign_in_provider"]="password"
        with self.assertRaises(ValueError):
            fl.identity(claims,"countarc-test",1001)
    def test_disabled_unconfigured(self):
        with patch.dict("os.environ",{},clear=True):
            self.assertIsNone(fl.config())
            with self.assertRaises(ValueError):
                fl.verify("token")
