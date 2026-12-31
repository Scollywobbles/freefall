"""Freefall Isolated's one-session, public-client OpenID Connect login.

https://developers.openai.com/siwc/token-sharing-open-source/sign-in
The caller owns host-ID persistence, account selection and the secret store.
No Codex state, OS secrets, local credentials or alternate endpoints are read.
"""

import base64
import hashlib
import http.client
import http.server
import json
import re
import secrets
import time
import uuid
from collections.abc import Callable
from socketserver import TCPServer
from urllib.parse import parse_qsl, urlencode

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

_AUTH_HOST = "auth.openai.com"
_ISSUER = "https://" + _AUTH_HOST
_RESOURCE = "https://api.openai.com/v1"
_FIRST = "dynamic_agent_client"
# No offline_access: a user must authorize each new session in their browser.
_SCOPES = "openid profile email resource.invoke chatgpt.tokens.use.direct"
_CALLBACK = "/auth/callback"
_MAX_BYTES = 1 << 20
_TIMEOUT = 600


class LoginError(ValueError):
    """Only static, non-sensitive messages should cross the broker boundary."""


class _Session(dict):
    def __repr__(self):
        return "<Freefall Isolated session [redacted]>"

    __str__ = __repr__


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise LoginError("Duplicate field in authorization response.")
        result[name] = value
    return result


def _document(data):
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_object)
    if not isinstance(obj, dict):
        raise LoginError("Invalid authorization document.")
    return obj


def _request(form=None):
    """Fixed TLS origin. No redirects, environment proxies or server-selected URLs."""
    conn = http.client.HTTPSConnection(_AUTH_HOST, timeout=15)
    try:
        if form is None:
            conn.request("GET", "/.well-known/jwks.json", headers={"Accept": "application/json"})
        else:
            conn.request("POST", "/api/accounts/oauth/token", urlencode(form), {
                "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"
            })
        response = conn.getresponse()
        if response.status != 200:
            raise LoginError("OpenAI did not complete sign-in. Start a new sign-in.")
        body = response.read(_MAX_BYTES + 1)
        if len(body) > _MAX_BYTES:
            raise LoginError("Authorization response exceeded the size limit.")
        return _document(body)
    finally:
        conn.close()


def _b64(blob):
    return base64.urlsafe_b64encode(blob).rstrip(b"=").decode("ascii")


def _decode(encoded):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
        raise LoginError("Invalid sign-in data.")
    return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))


def _key(kid):
    # Select one OpenAI signing key. Ignore all token-supplied key material.
    keys = [k for k in _request()["keys"] if k.get("kid") == kid]
    if len(keys) != 1:
        raise LoginError("Missing or ambiguous OpenAI signing key.")
    jwk = keys[0]
    operations = jwk.get("key_ops", ["verify"])
    if (jwk.get("kty") != "RSA" or jwk.get("use", "sig") != "sig"
            or jwk.get("alg", "RS256") != "RS256"
            or not isinstance(operations, list) or "verify" not in operations):
        raise LoginError("Invalid OpenAI signing key.")
    n = int.from_bytes(_decode(jwk["n"]), "big")
    e = int.from_bytes(_decode(jwk["e"]), "big")
    if not 2048 <= n.bit_length() <= 8192 or not 3 <= e < 2**32:
        raise LoginError("Unsupported signing key size.")
    return rsa.RSAPublicNumbers(e, n).public_key()


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _subject(token, client_id, nonce, access_token):
    if not _text(token) or len(token) > 65536:
        raise LoginError("Missing or invalid identity token.")
    first, second, third = token.split(".")
    header = _document(_decode(first))
    if (header.get("alg") != "RS256" or not _text(header.get("kid"))
            or "crit" in header or "b64" in header):
        raise LoginError("Unsupported identity token header.")
    _key(header["kid"]).verify(
        _decode(third), f"{first}.{second}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    claims = _document(_decode(second))
    now = time.time()
    audience = claims.get("aud")
    # Only our issued registration may be the intended client.
    if (claims.get("iss") != _ISSUER or audience not in (client_id, [client_id])
            or claims.get("azp", client_id) != client_id
            or not _text(claims.get("sub"))
            or ("sid" in claims and not _text(claims["sid"]))
            or not _text(claims.get("nonce"))
            or not secrets.compare_digest(claims["nonce"], nonce)
            or type(claims.get("exp")) is not int or claims["exp"] <= now
            or type(claims.get("iat")) is not int or claims["iat"] > now + 5
            or claims["iat"] >= claims["exp"]
            or type(claims.get("nbf", 0)) is not int or claims.get("nbf", 0) > now + 5):
        raise LoginError("OpenAI identity verification failed.")
    if "at_hash" in claims:
        expected = _b64(hashlib.sha256(access_token.encode("ascii")).digest()[:16])
        if not secrets.compare_digest(claims["at_hash"], expected):
            raise LoginError("Access token did not match the verified identity.")
    return claims["sub"]


def _issued(value):
    # Restrict registration to the documented oaiapp_ format; other OAuth
    # clients, including a saved dynamic_agent_client placeholder, fail closed.
    return isinstance(value, str) and bool(re.fullmatch(r"oaiapp_[A-Za-z0-9_-]{1,256}", value))


def _parse_callback(query, state, pending):
    params = _object(parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                               errors="strict", max_num_fields=16))
    if not secrets.compare_digest(params.get("state", ""), state):
        raise LoginError("The browser response was for another sign-in.")
    if "error" in params:
        raise LoginError("Authorization was declined or could not be completed.")
    client_id = params.get("client_id", pending)
    if (params.get("iss", _ISSUER) != _ISSUER or not _issued(client_id)
            or (pending != _FIRST and client_id != pending)
            or not _text(params.get("code"))):
        raise LoginError("Unexpected client or incomplete registration.")
    return client_id, params["code"]


class _Callback(http.server.BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass  # Even the request line includes the authorization code.

    def do_GET(self):
        host = f"127.0.0.1:{self.server.server_port}"
        path, sep, query = self.path.partition("?")
        valid = (self.headers.get_all("Host") == [host] and path == _CALLBACK
                 and sep and "#" not in query and len(query) <= 16384)
        if valid:
            self.server.query = query
        self.send_response(200 if valid else 400)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(b"Return to Freefall Isolated to check sign-in." if valid
                         else b"Invalid callback.")


class _Listener(TCPServer):
    allow_reuse_address = False
    query = None

    @property
    def server_port(self):
        return self.server_address[1]

    def handle_error(self, request, client_address):
        pass  # Never print exceptions triggered by a browser request.


def _authorize(host_id, pending, show_url, nonce, verifier):
    state = secrets.token_urlsafe(32)
    with _Listener(("127.0.0.1", 0), _Callback) as listener:
        uri = f"http://127.0.0.1:{listener.server_port}{_CALLBACK}"
        params = dict(client_id=pending, ext_agent_host_id=host_id, response_type="code",
                      redirect_uri=uri, scope=_SCOPES, resource=_RESOURCE, state=state,
                      nonce=nonce, code_challenge_method="S256",
                      code_challenge=_b64(hashlib.sha256(verifier.encode("ascii")).digest()))
        if pending == _FIRST:
            params["agent_name_hint"] = "Freefall Isolated"
        deadline = time.monotonic() + _TIMEOUT
        show_url(_ISSUER + "/api/accounts/authorize?" + urlencode(params))
        while True:
            listener.timeout = deadline - time.monotonic()
            if listener.timeout <= 0:
                raise LoginError("Sign-in timed out. Start a new sign-in.")
            if listener.query is not None:
                return (*_parse_callback(listener.query, state, pending), uri)
            listener.handle_request()


def login(host_id: str, previous: dict | None, show_url: Callable[[str], None]) -> dict:
    """Open a browser via show_url. Return a short-lived session only after verification.

    Supply the same host's saved client_id and sub in previous for a returning
    account. Pass None only for explicit new registration. Do not log show_url's
    argument or serialize the returned dict outside the isolated worker.
    """
    try:
        parsed = uuid.UUID(host_id)
        if parsed.urn != host_id or parsed.version != 4:
            raise LoginError("Expected this installation's UUIDv4 URN.")
        pending = _FIRST
        if previous is not None:
            pending = previous.get("client_id")
            if not _issued(pending) or not _text(previous.get("sub")):
                raise LoginError("Incomplete saved registration.")
        nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        client_id, code, uri = _authorize(host_id, pending, show_url, nonce, verifier)
        start = int(time.time())
        result = _request(dict(grant_type="authorization_code", client_id=client_id,
                               code=code, code_verifier=verifier, redirect_uri=uri,
                               resource=_RESOURCE))
        result.pop("refresh_token", None)
        token, lifetime = result.get("access_token"), result.get("expires_in")
        scopes = result.get("scope", "").split()
        if ("error" in result or result.get("token_type", "").lower() != "bearer"
                or not _text(token) or len(token) > 65536
                or not re.fullmatch(r"[a-zA-Z0-9._~+/-]+=*", token)
                or type(lifetime) is not int or lifetime <= 0
                or not {"openid", "resource.invoke", "chatgpt.tokens.use.direct"} <= set(scopes)):
            raise LoginError("Missing valid ChatGPT plan authorization.")
        sub = _subject(result["id_token"], client_id, nonce, token)
        if previous is not None and sub != previous["sub"]:
            raise LoginError("Sign-in identity differs from the selected account.")
        expires_at = start + min(lifetime, 3600)
        if expires_at <= time.time():
            raise LoginError("The session has expired.")
        return _Session(client_id=client_id, sub=sub, access_token=token,
                        expires_at=expires_at, scopes=scopes)
    except LoginError:
        raise
    except Exception:
        # HTTP, browser, JSON and signature errors may contain untrusted text.
        pass
    raise LoginError("Could not complete or verify OpenAI sign-in.")
