"""Public client for the OpenAI SIWC local registration flow."""
import base64
import hashlib
import json
import re
import secrets
import time
import webbrowser
from dataclasses import dataclass, field
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
JWKS = ISSUER + "/.well-known/jwks.json"
DIRECT = "chatgpt.tokens.use.direct"
SCOPES = "openid profile email offline_access resource.invoke " + DIRECT
DYNAMIC = "dynamic_agent_client"
REAUTH = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
          "refresh_token_invalidated", "refresh_token_reused"}


class AuthError(Exception):
    pass


class RenewalRequired(AuthError):
    def __init__(self, provider_code):
        super().__init__("reauthorization_required")
        self.provider_code = provider_code


def require_verifier():
    try:
        import jwt
        if jwt.algorithms.has_crypto:
            return jwt
    except (ImportError, AttributeError):
        pass
    raise AuthError("oauth_dependency_missing")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _unique_json(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_key")
        value[key] = item
    return value


def _invalid_constant(_):
    raise ValueError("invalid_constant")


def _json_object(data):
    result = json.loads(data, object_pairs_hook=_unique_json, parse_constant=_invalid_constant)
    if not isinstance(result, dict):
        raise ValueError("object_required")
    return result


def _token_text(value):
    return isinstance(value, str) and 0 < len(value) <= 65536 and all(32 < ord(x) < 127 for x in value)


def request_json(url, *, form=None, bearer=None):
    if url not in (TOKEN, JWKS, RESOURCE + "/models"):
        raise AuthError("endpoint_denied")
    headers = {"Accept": "application/json"}
    if bearer is not None:
        if not _token_text(bearer):
            raise AuthError("invalid_access_token")
        headers["Authorization"] = "Bearer " + bearer
    req = Request(url, urlencode(form).encode() if form is not None else None, headers)
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=12) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise AuthError("response_too_large")
        return _json_object(data)
    except HTTPError as exc:
        with exc:
            try:
                error = _json_object(exc.read(8192)).get("error")
                code = error.get("code") if isinstance(error, dict) else error
            except (ValueError, AttributeError, OSError, HTTPException, RecursionError):
                code = None
        raise AuthError(code if isinstance(code, str) and code in REAUTH | {"invalid_client"}
                        else "http_" + str(exc.code)) from None
    except (URLError, OSError, HTTPException):
        raise AuthError("oauth_network_unavailable") from None
    except (ValueError, UnicodeError, RecursionError):
        raise AuthError("invalid_oauth_response") from None


def identity(token, client, nonce=None):
    jwt = require_verifier()
    try:
        if not _token_text(token):
            raise AuthError("invalid_id_token")
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise AuthError("unexpected_signing_key")
        key_set = request_json(JWKS)
        keys = key_set.get("keys") if isinstance(key_set, dict) else None
        if not isinstance(keys, list) or len(keys) > 256 or any(not isinstance(key, dict) for key in keys):
            raise AuthError("invalid_signing_keys")
        keys = [key for key in keys if key.get("kid") == header["kid"]
                and key.get("kty") == "RSA" and key.get("use", "sig") == "sig"
                and key.get("alg", "RS256") == "RS256"]
        if len(keys) != 1:
            raise AuthError("unknown_signing_key")
        claims = jwt.decode(token, jwt.PyJWK.from_dict(keys[0]).key, algorithms=["RS256"],
                            issuer=ISSUER, audience=client,
                            options={"require": ["iss", "aud", "exp", "sub", "iat"]})
        aud = claims["aud"]
        if ((isinstance(aud, list) and len(aud) > 1) or "azp" in claims) and claims.get("azp") != client:
            raise AuthError("authorized_party_mismatch")
        if nonce is not None and claims.get("nonce") != nonce:
            raise AuthError("nonce_mismatch")
        if not isinstance(claims["sub"], str) or not claims["sub"]:
            raise AuthError("missing_subject")
        return claims["sub"]
    except (jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError):
        raise AuthError("invalid_id_token") from None


@dataclass(repr=False)
class Attempt:
    host: str
    redirect: str
    client: str = DYNAMIC
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    nonce: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(64))

    def url(self, hint=None):
        digest = hashlib.sha256(self.verifier.encode()).digest()
        params = dict(client_id=self.client, ext_agent_host_id=self.host, response_type="code",
                      redirect_uri=self.redirect, scope=SCOPES, resource=RESOURCE, state=self.state,
                      nonce=self.nonce, code_challenge_method="S256",
                      code_challenge=base64.urlsafe_b64encode(digest).decode().rstrip("="))
        if self.client == DYNAMIC:
            params["agent_name_hint"] = "polyoffice"
        elif hint:
            params["id_token_hint"] = hint
        return AUTHORIZE + "?" + urlencode(params)

    def exchange(self, query):
        def one(key):
            values = query.get(key, [])
            if len(values) > 1:
                raise AuthError("ambiguous_callback")
            return values[0] if values else ""
        callback_state = one("state")
        if not isinstance(callback_state, str) or not callback_state.isascii() or not secrets.compare_digest(callback_state, self.state):
            raise AuthError("state_mismatch")
        if "error" in query or not one("code"):
            raise AuthError("authorization_declined")
        client = one("client_id") or self.client
        if (not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,256}", client) or client == DYNAMIC
                or self.client not in (DYNAMIC, client)):
            raise AuthError("client_mismatch")
        reply = request_json(TOKEN, form=dict(grant_type="authorization_code", client_id=client,
                            code=one("code"), code_verifier=self.verifier,
                            redirect_uri=self.redirect, resource=RESOURCE))
        return token_record(reply, client, nonce=self.nonce)


def token_record(reply, client, *, nonce=None, previous=None):
    if not isinstance(reply, dict):
        raise AuthError("invalid_oauth_response")
    if str(reply.get("token_type")).lower() != "bearer":
        raise AuthError("unexpected_token_type")
    if not _token_text(reply.get("access_token")):
        raise AuthError("missing_access_token")
    ttl = reply.get("expires_in")
    if type(ttl) is not int or not 0<ttl<=253402300799-int(time.time()):
        raise AuthError("invalid_lifetime")
    id_token = reply.get("id_token")
    if id_token is not None and not _token_text(id_token):
        raise AuthError("invalid_id_token")
    if previous is not None and (not isinstance(previous, dict) or
            any(not isinstance(previous.get(k), str) for k in ("subject","scope","id_token"))):
        raise AuthError("oauth_record_invalid")
    if not id_token and previous is None:
        raise AuthError("missing_identity")
    subject = identity(id_token, client, nonce) if id_token else previous["subject"]
    if previous and subject != previous["subject"]:
        raise AuthError("identity_mismatch")
    scope = reply.get("scope", previous["scope"] if previous else "")
    if not isinstance(scope, str):
        raise AuthError("invalid_scopes")
    refresh = reply.get("refresh_token")
    if (refresh is not None or previous or "offline_access" in scope.split()) and not _token_text(refresh):
        raise AuthError("missing_refresh_token")
    earliest = reply.get("earliest_refresh_at", 0)
    if earliest is None:
        earliest = 0
    if type(earliest) is not int or not 0<=earliest<=253402300799:
        raise AuthError("invalid_refresh_time")
    return dict(client=client, subject=subject, access=reply["access_token"], refresh=refresh,
                id_token=id_token or previous["id_token"], scope=scope,
                expires=int(time.time()) + ttl, earliest=earliest)


def connect(vault, account=None):
    require_verifier()
    with vault.locked() as state:
        host = state["host"]
        selected = state["accounts"].get(account) if account else {}
        if selected is None or not isinstance(selected, dict):
            raise AuthError("oauth_record_invalid")
        active_before = state["active"]
    received = []

    class Callback(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(4)
            super().setup()

        def do_GET(self):
            target = urlsplit(self.path)
            if target.path != "/auth/callback" or self.headers.get("Host") != address:
                self.send_error(404)
                return
            try:
                query = parse_qs(target.query, max_num_fields=16)
            except ValueError:
                self.send_error(400)
                return
            if query.get("state") != [attempt.state]:
                self.send_error(400)
                return
            received.append(query)
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to PolyOffice to check the result.")

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Callback) as listener:
        address = "127.0.0.1:" + str(listener.server_port)
        attempt = Attempt(host, "http://" + address + "/auth/callback", selected.get("client", DYNAMIC))
        if not webbrowser.open(attempt.url(selected.get("id_token"))):
            raise AuthError("system_browser_unavailable")
        deadline = time.monotonic() + 180
        while not received and time.monotonic() < deadline:
            listener.timeout = min(2, max(0, deadline - time.monotonic()))
            listener.handle_request()
    if not received:
        raise AuthError("authorization_timeout")
    record = attempt.exchange(received[0])
    if selected and selected["subject"] != record["subject"]:
        raise AuthError("identity_mismatch")
    with vault.locked() as state:
        if state["active"] != active_before or (account and state["accounts"].get(account) != selected):
            raise AuthError("account_changed_during_login")
        for ref, saved in state["accounts"].items():
            if not isinstance(saved, dict) or not isinstance(saved.get("client"), str) or not isinstance(saved.get("subject"), str):
                raise AuthError("oauth_record_invalid")
            if saved["client"] == record["client"]:
                if saved["subject"] != record["subject"]:
                    raise AuthError("identity_mismatch")
                account = ref
        ref = account or str(uuid4())
        state["accounts"][ref] = record
        state["active"] = ref
    return ref


def credentials(vault, account):
    error = None
    with vault.locked() as state:
        if account != state["active"] or not account:
            raise AuthError("inactive_account")
        record = state["accounts"].get(account)
        if not isinstance(record, dict) or not _token_text(record.get("client")) or not isinstance(record.get("subject"), str) or not record["subject"]:
            raise AuthError("oauth_record_invalid")
        now = time.time()
        if not record.get("access"):
            if record.get("renewal_reason") in REAUTH:
                raise RenewalRequired(record["renewal_reason"])
            raise AuthError("reauthorization_required")
        if (not _token_text(record["access"]) or
                record.get("refresh") is not None and not _token_text(record["refresh"]) or
                type(record.get("expires")) is not int or type(record.get("earliest")) is not int or
                not isinstance(record.get("scope"), str)):
            raise AuthError("oauth_record_invalid")
        if now >= record["expires"] - 60 and now >= record["earliest"] and record.get("refresh"):
            require_verifier()
            try:
                reply = request_json(TOKEN, form=dict(grant_type="refresh_token",
                    client_id=record["client"], refresh_token=record["refresh"], resource=RESOURCE))
                record = token_record(reply, record["client"], previous=record)
                state["accounts"][account] = record
            except AuthError as exc:
                if str(exc) not in REAUTH:
                    raise
                state["accounts"][account] = {
                    "subject": record["subject"], "client": record["client"],
                    "renewal_reason": str(exc),
                }
                error = RenewalRequired(str(exc))
        elif now >= record["expires"]:
            raise AuthError("token_expired" if record.get("refresh") else "reauthorization_required")
    if error:
        raise error
    return record
