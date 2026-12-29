"""Small self tests; additionally exercise Draft 2020-12 schemas when jsonschema is installed."""

import json
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from check import check_results
from generate import generate, read
from provider import mock_provider
from reference import verify


class Fixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = generate()

    def test_all_reference_cases(self):
        for case in self.bundle["cases"]:
            with self.subTest(case=case["name"]):
                self.assertEqual(verify(self.bundle, case), case["expected"])

    def test_no_private_keys(self):
        for k in self.bundle["jwks"]["keys"]:
            self.assertEqual(set(k), {"e", "n", "kty", "alg", "use", "kid"})

    def test_provider_observable_states(self):
        http = build_opener(ProxyHandler({}))
        with mock_provider(self.bundle) as (base, state):

            def get(path):
                return json.loads(http.open(base + path, timeout=3).read())

            self.assertEqual(
                get("/.well-known/openid-configuration")["issuer"],
                self.bundle["issuer"],
            )
            self.assertEqual(get("/.well-known/jwks.json"), self.bundle["jwks"])
            state.keys = generate()["jwks"]
            self.assertNotEqual(get("/.well-known/jwks.json"), self.bundle["jwks"])
            self.assertEqual(state.counts["/.well-known/jwks.json"], 2)
            state.responses[("GET", "/.well-known/jwks.json")] = (503, {}, 0)
            with self.assertRaises(HTTPError) as ctx:
                get("/.well-known/jwks.json")
            self.assertEqual(ctx.exception.code, 503)
            state.responses[("GET", "/oauth/userinfo")] = (200, b"not-json", 0)
            with self.assertRaises(ValueError):
                get("/oauth/userinfo")
            resp = http.open(Request(base + "/oauth/revoke", method="POST"), timeout=3)
            self.assertEqual(resp.status, 200)

    def test_corpus_fail_closed(self):
        for observed in [{}, {"a": "ok", "extra": "ok"}, {"a": "invalid_token"}]:
            with self.assertRaises(SystemExit):
                check_results({"a": "ok"}, observed, "fixture")

    def test_result_mismatch_diagnostics_are_redacted(self):
        check_results({"a": "ok"}, {"a": "ok"}, "fixture")
        with self.assertRaises(SystemExit) as ctx:
            check_results(
                {"a": "ok", "missing": "ok"},
                {"a": "private-value", "private-key": "ok"},
                "fixture",
            )
        self.assertEqual(
            str(ctx.exception),
            "fixture: missing=['missing'], extra_count=1, mismatched=['a']",
        )

    def test_schemas(self):
        # Required by the stand-alone compliance suite (not a production dependency).
        import jsonschema

        for name, value in [
            ("cases.schema.json", read("cases.json")),
            ("bundle.schema.json", self.bundle),
        ]:
            doc = read(name)
            jsonschema.Draft202012Validator.check_schema(doc)
            jsonschema.validate(value, doc)

        claims_schema = read("claims.schema.json")
        jsonschema.Draft202012Validator.check_schema(claims_schema)
        import jwt

        key = jwt.PyJWK.from_dict(self.bundle["jwks"]["keys"][0]).key
        for c in self.bundle["cases"]:
            if c["expected"] != "ok":
                continue
            with self.subTest(case=c["name"]):
                payload = jwt.decode(
                    c["token"],
                    key,
                    algorithms=["RS256"],
                    issuer=self.bundle["issuer"],
                    audience=self.bundle["audience"],
                )
                jsonschema.validate(payload, claims_schema)


if __name__ == "__main__":
    unittest.main()
