"""Check login tokens from an OpenID Connect provider."""
from __future__ import annotations

import logging
import threading
import time

import httpx
import jwt

from starchart.config import AuthConfig

log = logging.getLogger("starchart.auth")

ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"]  # public-key only
REFRESH_SECONDS = 60
LEEWAY_SECONDS = 30


def _fetch(url: str) -> dict:
    response = httpx.get(url, timeout=10, follow_redirects=False)
    response.raise_for_status()
    return response.json()


class OidcVerifier:
    def __init__(self, config: AuthConfig, fetch=_fetch):
        self.config = config
        self.fetch = fetch
        self._keys: dict = {}
        self._fetched = float("-inf")
        self._lock = threading.Lock()

    def _key(self, kid: str):
        with self._lock:
            # an unknown id may mean the provider rotated its keys, but ask at most once a minute
            if kid not in self._keys and time.monotonic() - self._fetched >= REFRESH_SECONDS:
                self._fetched = time.monotonic()
                self._keys = self._load()
            return self._keys.get(kid)

    def _load(self) -> dict:
        issuer = self.config.issuer.rstrip("/")
        found = self.fetch(f"{issuer}/.well-known/openid-configuration")
        if found.get("issuer", "").rstrip("/") != issuer:
            raise ValueError("the provider reports a different issuer")
        if not str(found.get("jwks_uri", "")).startswith("https://"):
            raise ValueError("the provider's key address is not https")
        keys = self.fetch(found["jwks_uri"]).get("keys", [])
        return {k["kid"]: jwt.PyJWK(k) for k in keys if "kid" in k and k.get("use", "sig") == "sig"}

    def _allowed(self, claims: dict) -> bool:
        emails, domains = self.config.allowed_emails, self.config.allowed_domains
        if not emails and not domains:
            return True
        email = str(claims.get("email", "")).lower()
        if claims.get("email_verified") is not True or "@" not in email:
            return False
        return email in emails or email.rsplit("@", 1)[1] in domains

    def verify(self, token: str) -> dict | None:
        """The token's claims, or None. Never raises: any doubt means no."""
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") not in ALGORITHMS:
                return None
            key = self._key(header.get("kid", ""))
            if key is None:
                return None
            claims = jwt.decode(
                token, key.key, algorithms=ALGORITHMS, audience=self.config.audience,
                issuer=self.config.issuer, leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iss", "aud"]})
            return claims if self._allowed(claims) else None
        except Exception as exc:
            log.info("login token refused: %s", type(exc).__name__)
            return None
