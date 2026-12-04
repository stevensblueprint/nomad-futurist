import importlib.util
import json
import pathlib
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).parents[1] / "functions" / "registration"
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("registration_lambda", ROOT / "main.py")
registration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(registration)

class RegistrationTest(unittest.TestCase):
    def setUp(self):
        self.payload = {"projectName": " Example ", "description": "Description", "needs": "Help",
                        "supportType": "both", "fundingRange": {"minimum": 1, "maximum": 2}}

    def event(self, method="POST", resource="/projects", claims=None, body=None):
        return {"httpMethod": method, "resource": resource,
                "requestContext": {"authorizer": {"claims": claims or {"sub": "s", "email": "a@b", "cognito:groups": "Founders"}}},
                "body": json.dumps(body if body is not None else self.payload)}

    def test_validation(self):
        data, errors = registration._validate(self.payload)
        self.assertEqual(errors, {})
        self.assertEqual(data["projectName"], "Example")
        for patch_data in ({"projectName": " "}, {"supportType": "other"}, {"fundingRange": {"minimum": 3, "maximum": 2}}, {"userId": "forged"}, {"linkedInUrl": "ftp://bad"}):
            self.assertTrue(registration._validate(self.payload | patch_data)[1])

    def test_authorization_and_bad_input(self):
        event = self.event(); event["requestContext"] = {}
        self.assertEqual(registration.handler(event, None)["statusCode"], 401)
        self.assertEqual(registration.handler(self.event(claims={"sub": "s", "cognito:groups": "Mentors"}), None)["statusCode"], 403)
        event = self.event(); event["body"] = "{"
        self.assertEqual(registration.handler(event, None)["statusCode"], 400)
        event = self.event("GET", "/projects/{projectId}"); event["pathParameters"] = {"projectId": "invalid"}
        self.assertEqual(registration.handler(event, None)["statusCode"], 400)

    def test_database_failure_is_safe(self):
        with patch.object(registration.database, "connect", side_effect=RuntimeError("secret")), self.assertLogs(registration.LOGGER):
            response = registration.handler(self.event(), None)
        self.assertEqual(response["statusCode"], 500)
        self.assertNotIn("secret", response["body"])
