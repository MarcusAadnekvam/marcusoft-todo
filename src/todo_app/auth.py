"""Decides who may use the app. This is the only place that knows about identity.

cloudflare: Cloudflare Access logs the user in and adds a signed token to every
           request. The signature is checked here too, so a request that got
           around Access is refused.
tailscale: `tailscale serve` adds the Tailscale-User-Login header and strips any
           copy sent by the client. That is only trustworthy because the app
           listens on 127.0.0.1, so nothing on the network can bypass the proxy.
local:     development on this machine only, without login.
"""

import re
from dataclasses import dataclass, field

import jwt
from starlette.requests import Request

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class AuthUnavailable(Exception):
    """Cloudflare's keys could not be fetched, so nobody can be checked."""


@dataclass(frozen=True)
class Auth:
    mode: str
    allowed_user: str = ""
    team: str = ""      # Cloudflare: https://<team>.cloudflareaccess.com
    audience: str = ""  # Cloudflare: the application's AUD tag
    keys: object = field(default=None, repr=False)

    def __post_init__(self):
        if self.mode not in ("cloudflare", "tailscale", "local"):
            raise ValueError(f"Unknown auth mode: {self.mode!r}")
        if self.mode != "local" and not self.allowed_user.strip():
            raise ValueError("Set TODO_ALLOWED_USER to your login, or use --local")
        if self.mode == "cloudflare":
            if not re.fullmatch(r"[a-z0-9-]+", self.team):
                raise ValueError("Set TODO_CF_TEAM to your Cloudflare team name")
            if not self.audience.strip():
                raise ValueError("Set TODO_CF_AUD to the application's AUD tag")
            if self.keys is None:
                # Fetched when first needed, and again when Cloudflare changes keys.
                object.__setattr__(self, "keys", jwt.PyJWKClient(
                    f"{self.issuer}/cdn-cgi/access/certs",
                    lifespan=3600, timeout=10, headers={"User-Agent": "todo-app"},
                ))

    @property
    def issuer(self) -> str:
        return f"https://{self.team}.cloudflareaccess.com"

    def _is_owner(self, login) -> bool:
        return (
            isinstance(login, str)
            and login.strip().lower() == self.allowed_user.strip().lower()
        )

    def _cloudflare_allows(self, request: Request) -> bool:
        tokens = request.headers.getlist("cf-access-jwt-assertion")
        if len(tokens) != 1:
            return False
        try:
            key = self.keys.get_signing_key_from_jwt(tokens[0]).key
            claims = jwt.decode(
                tokens[0], key, algorithms=["RS256"],
                audience=self.audience.strip(), issuer=self.issuer, leeway=30,
                options={"require": ["exp", "iat", "aud", "iss", "email"]},
            )
        except jwt.PyJWKClientConnectionError as problem:
            raise AuthUnavailable from problem
        except jwt.PyJWTError:
            return False
        return self._is_owner(claims["email"])

    def allows(self, request: Request) -> bool:
        """May fetch Cloudflare's keys, so call it outside the event loop."""
        if self.mode == "cloudflare":
            return self._cloudflare_allows(request)
        if self.mode == "tailscale":
            # More than one value would mean something odd in front of us.
            logins = request.headers.getlist("tailscale-user-login")
            return len(logins) == 1 and self._is_owner(logins[0])
        # The host check stops other websites from reaching us through DNS
        # rebinding. A forwarded request means a proxy is exposing local mode.
        return (
            request.url.hostname in LOCAL_HOSTS
            and "x-forwarded-for" not in request.headers
        )


def is_own_page(request: Request) -> bool:
    """True if a write comes from our own page and not from another website.

    Identity comes from the network or a cookie, so another site open in the same browser
    could otherwise send requests as the user. Browsers do not let other sites
    set a custom header without permission, which we never give.
    """
    return (
        request.headers.get("x-todo-app") == "1"
        and request.headers.get("sec-fetch-site", "same-origin") == "same-origin"
    )
