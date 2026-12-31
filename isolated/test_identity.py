"""Offline protocol checks using an ephemeral issuer key and in-memory sockets."""
import hashlib
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qsl, urlencode, urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import identity as auth

HOST_ID = "urn:uuid:bed01a00-0000-4000-9000-000000000001"
CLIENT = "oaiapp_testclient"
NOW = 1800000000
SAVED = {"client_id": CLIENT, "sub": "test-account"}


def part(obj):
    return auth._b64(json.dumps(obj).encode())


def integer(n):
    return auth._b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))


class SignIn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        # Fail closed: no real browser, listener, system accounts, or network.
        self.server = self.enterContext(patch.object(auth, "_Listener"))
        self.listener = self.server.return_value.__enter__.return_value
        self.listener.server_port = 51237
        self.listener.query = None
        self.https = self.enterContext(patch.object(auth.http.client, "HTTPSConnection"))
        self.https.return_value.getresponse.side_effect = self.answer
        self.enterContext(patch.object(auth.time, "time", return_value=NOW))
        pub = self.private.public_key().public_numbers()
        self.keys = [dict(kid="token-key", kty="RSA", n=integer(pub.n), e=integer(pub.e))]
        self.header = dict(kid="token-key", alg="RS256")
        self.claims = dict(sub=SAVED["sub"], aud=CLIENT, iss="https://auth.openai.com",
                           iat=NOW, exp=NOW+100)
        self.token = dict(token_type="Bearer", expires_in=3600, scope=auth._SCOPES,
                          access_token="mock-access", refresh_token="mock-refresh")
        self.callback = {"client_id": CLIENT, "code": "mock-code"}
        self.status = 200
        self.urls = []
        self.suffix = ""

    def browser(self, url):
        self.urls.append(url)
        self.params = dict(parse_qsl(urlsplit(url).query))
        data = dict(state=self.params["state"])
        data.update(self.callback)
        self.listener.query = urlencode(data) + self.suffix

    def answer(self):
        response = MagicMock(status=self.status)
        if self.https.return_value.request.call_args.args[0] == "POST":
            body = {"nonce": self.params["nonce"], **self.claims}
            signing_input = part(self.header) + "." + part(body)
            signature = self.private.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
            obj = {"id_token": signing_input + "." + auth._b64(signature), **self.token}
        else:
            obj = {"keys": self.keys}
        response.read.return_value = json.dumps(obj).encode()
        return response

    def test_new_registration_end_to_end(self):
        session = auth.login(HOST_ID, None, self.browser)
        self.server.assert_called_once_with(("127.0.0.1", 0), auth._Callback)
        self.assertEqual(self.urls[0].split("?")[0], "https://auth.openai.com/api/accounts/authorize")
        self.assertEqual(self.params["agent_name_hint"], "Freefall Isolated")
        self.assertEqual(self.params["client_id"], "dynamic_agent_client")
        self.assertEqual(self.params["ext_agent_host_id"], HOST_ID)
        self.assertEqual(self.params["redirect_uri"], "http://127.0.0.1:51237/auth/callback")
        self.assertNotIn("offline_access", self.params["scope"].split())
        self.assertEqual(self.params["code_challenge_method"], "S256")
        self.assertEqual(self.params["resource"], "https://api.openai.com/v1")
        self.assertEqual([c.args[0] for c in self.https.call_args_list], ["auth.openai.com"]*2)
        post, keys = self.https.return_value.request.call_args_list
        self.assertEqual(keys.args[:2], ("GET", "/.well-known/jwks.json"))
        self.assertEqual(post.args[:2], ("POST", "/api/accounts/oauth/token"))
        form = dict(parse_qsl(post.args[2]))
        verifier = form.pop("code_verifier")
        self.assertEqual(self.params["code_challenge"],
                         auth._b64(hashlib.sha256(verifier.encode()).digest()))
        self.assertEqual(form, dict(client_id=CLIENT, code="mock-code", grant_type="authorization_code",
                                    redirect_uri=self.params["redirect_uri"], resource=self.params["resource"]))
        self.assertEqual(session, dict(**SAVED, access_token="mock-access", expires_at=NOW+3600,
                                       scopes=auth._SCOPES.split()))
        for value in (str(session), repr(session), repr([session])):
            self.assertNotIn("mock-access", value)

    def test_returning_user_omitted_client_and_fresh_parameters(self):
        self.callback.pop("client_id")
        self.claims["aud"] = [CLIENT]
        session = auth.login(HOST_ID, SAVED, self.browser)
        old = self.params
        auth.login(HOST_ID, session, self.browser)
        self.assertEqual(self.params["client_id"], CLIENT)
        for name in ("agent_name_hint", "id_token_hint", "login_hint"):
            self.assertNotIn(name, self.params)
        for name in ("state", "nonce", "code_challenge"):
            self.assertNotEqual(old[name], self.params[name])

    def test_reject_bad_returning_identity(self):
        self.claims["sub"] = "some-other-account"
        with self.assertRaises(auth.LoginError):
            auth.login(HOST_ID, SAVED, self.browser)

    def test_bad_callback_never_exchanges(self):
        for callback, saved in [
            ({"code": "mock-code"}, None),
            ({"client_id": auth._FIRST, "code": "mock-code"}, None),
            ({"client_id": "oaiapp_other", "code": "mock-code"}, SAVED),
            ({"code": "mock-code", "error": "access_denied"}, SAVED),
            ({"code": "mock-code", "state": "wrong"}, SAVED),
            ({"code": "mock-code", "iss": "https://not-openai.invalid"}, SAVED),
        ]:
            self.callback = callback
            with self.assertRaises(auth.LoginError):
                auth.login(HOST_ID, saved, self.browser)
        self.callback = {"code": "mock-code"}
        self.suffix = "&code=another"
        with self.assertRaises(auth.LoginError):
            auth.login(HOST_ID, SAVED, self.browser)
        self.https.assert_not_called()

    def test_reject_bad_saved_data_without_opening_browser(self):
        for host, previous in [(HOST_ID, {}), (HOST_ID, {"client_id": auth._FIRST, "sub": "x"}),
                               ("not-a-host", None)]:
            with self.assertRaises(auth.LoginError):
                auth.login(host, previous, self.browser)
        self.assertFalse(self.urls)
        self.https.assert_not_called()

    def test_timeout(self):
        with patch.object(auth.time, "monotonic", side_effect=[0, 601]):
            with self.assertRaisesRegex(auth.LoginError, "timed out"):
                auth.login(HOST_ID, None, lambda _: None)
        self.https.assert_not_called()

    def test_requires_valid_signed_identity(self):
        for key, value in [
            ("iss", "https://untrusted.invalid"), ("aud", "another"), ("azp", "another"),
            ("nonce", "stale"), ("exp", NOW), ("exp", "forever"), ("iat", NOW+120),
            ("sub", " "), ("nbf", NOW+60), ("at_hash", "mismatch"),
        ]:
            with self.subTest(claim=key), patch.dict(self.claims, {key: value}):
                with self.assertRaises(auth.LoginError):
                    auth.login(HOST_ID, None, self.browser)

    def test_reject_unknown_key_invalid_signature_and_unsupported_alg(self):
        key = self.keys[0]
        for keys, header in [
            ([], {}), ([key, key], {}), ([dict(key, use="enc")], {}),
            ([dict(key, key_ops=["encrypt"])], {}), ([key], {"alg": "HS256"}),
            ([key], {"alg": "none"}), ([key], {"kid": "wrong"}),
        ]:
            self.keys = keys
            with patch.dict(self.header, header), self.assertRaises(auth.LoginError):
                auth.login(HOST_ID, None, self.browser)
        self.keys = [key]
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with self.assertRaises(auth.LoginError):
            auth.login(HOST_ID, None, self.browser)

    def test_response_scope_authoritative_and_bearer_required(self):
        self.callback["scope"] = auth._SCOPES
        for invalid in [dict(scope="openid resource.invoke"), dict(expires_in=0),
                        dict(token_type="Unknown"), dict(access_token="bad\r\nheader"),
                        dict(error="denied"), dict(id_token="malformed")]:
            with patch.dict(self.token, invalid), self.assertRaises(auth.LoginError):
                auth.login(HOST_ID, None, self.browser)

    def test_no_redirect_or_secret_logging(self):
        self.status = 302
        output = io.StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            with self.assertRaises(auth.LoginError):
                auth.login(HOST_ID, None, self.browser)
            self.https.assert_called_once()
            self.https.side_effect = OSError("mock-secret")
            with self.assertRaises(auth.LoginError) as exc:
                auth.login(HOST_ID, None, self.browser)
        self.assertNotIn("mock-secret", repr(exc.exception))
        self.assertEqual(output.getvalue(), "")

    def test_listener_checks_host_and_path_and_does_not_echo_secrets(self):
        for host, path, accepted in [
            ("127.0.0.1:51237", "/auth/callback", True),
            ("malicious.invalid", "/auth/callback", False),
            ("127.0.0.1:51237", "/callback", False),
        ]:
            self.listener.query = None
            sock = MagicMock()
            line = f"GET {path}?code=mock-secret HTTP/1.1\r\nHost: {host}\r\n\r\n"
            sock.makefile.return_value = io.BytesIO(line.encode())
            log = io.StringIO()
            with redirect_stderr(log), redirect_stdout(log):
                auth._Callback(sock, ("127.0.0.1", 34567), self.listener)
            self.assertEqual(bool(self.listener.query), accepted)
            self.assertNotIn("mock-secret", repr(sock.sendall.call_args_list))
            self.assertEqual(log.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
