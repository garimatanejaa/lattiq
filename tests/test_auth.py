import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from starchart.config import AuthConfig, Config, ConfigError
from starchart.server.auth import OidcVerifier
from starchart.server.mcp import build_app

ISSUER = "https://login.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwks():
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    return {"keys": [{**public, "kid": "k1", "use": "sig"}]}


class Provider:
    def __init__(self, issuer=ISSUER, jwks_uri=ISSUER + "/keys"):
        self.calls, self.issuer, self.jwks_uri = [], issuer, jwks_uri

    def __call__(self, url):
        self.calls.append(url)
        return {"issuer": self.issuer, "jwks_uri": self.jwks_uri} if url.endswith("openid-configuration") else jwks()


def token(key=KEY, kid="k1", algorithm="RS256", **claims):
    body = {"iss": ISSUER, "aud": "starchart", "exp": time.time() + 60, "sub": "u1",
            "email": "a@acme.com", "email_verified": True, **claims}
    return jwt.encode({k: v for k, v in body.items() if v is not None}, key, algorithm=algorithm, headers={"kid": kid})


def verifier(provider=None, **config):
    return OidcVerifier(AuthConfig(ISSUER, "starchart", **config), provider or Provider())


def test_good_token():
    assert verifier().verify(token())["sub"] == "u1"


@pytest.mark.parametrize("bad", [
    token(aud="other"), token(iss="https://evil.example"), token(exp=time.time() - 120), token(exp=None),
    token(key=OTHER), token(kid="unknown"), "not-a-token",
    token(key="a-shared-secret-of-enough-length-1234", algorithm="HS256"),
    jwt.encode({"iss": ISSUER, "aud": "starchart", "exp": time.time() + 60}, None, algorithm="none")])
def test_bad_tokens(bad):
    assert verifier().verify(bad) is None


def test_allow_lists_need_a_verified_email():
    limited = verifier(allowed_domains=["acme.com"], allowed_emails=["guest@x.org"])
    assert limited.verify(token()) and limited.verify(token(email="Guest@X.org"))
    for claims in ({"email": "a@evil.com"}, {"email_verified": False}, {"email": None},
                   {"email": "a@acme.com.evil.com"}):
        assert limited.verify(token(**claims)) is None


def test_keys_are_cached_and_unknown_ids_do_not_hammer_the_provider():
    provider = Provider()
    check = verifier(provider)
    for _ in range(5):
        check.verify(token())
        check.verify(token(kid="nope"))
    assert len(provider.calls) == 2


@pytest.mark.parametrize("provider", [Provider(issuer="https://evil.example"), Provider(jwks_uri="http://login.example/keys")])
def test_suspicious_provider_answers_are_refused(provider):
    assert verifier(provider).verify(token()) is None


class Runtime:
    def __init__(self, **kwargs):
        self.config = Config(sources=[], **kwargs)
        self.sources = {}


def test_server_accepts_login_or_static_token():
    auth = AuthConfig(ISSUER, "starchart")
    runtime = Runtime(host="0.0.0.0", auth=auth, token="t" * 32, public_url="https://code.acme.com")
    runtime.verifier = verifier()
    with TestClient(build_app(runtime)) as client:
        def status(value):
            return client.post("/mcp", headers={"Authorization": value} if value else {}).status_code

        assert status(None) == 401 and status("Bearer nope") == 401
        assert status("Bearer " + token()) != 401 and status("Bearer " + "t" * 32) != 401
        refused = client.post("/mcp")
        assert "resource_metadata=" in refused.headers["www-authenticate"]
        found = client.get("/.well-known/oauth-protected-resource").json()
        assert found == {"resource": "https://code.acme.com/mcp", "authorization_servers": [ISSUER]}


def test_login_alone_allows_an_open_address_and_nothing_does_not():
    build_app(Runtime(host="0.0.0.0", auth=AuthConfig(ISSUER, "starchart")))
    with pytest.raises(ConfigError):
        build_app(Runtime(host="0.0.0.0"))
