from django.conf import settings
from django.contrib.auth import logout
from django.http import HttpRequest
from ninja.security import SessionAuth
from ninja.throttling import SimpleRateThrottle

from accounts.models import AllowedEmail, normalize_email


class AllowlistedSessionAuth(SessionAuth):
    """Session auth that re-checks the allowlist on every request.

    Deactivating an AllowedEmail is the demo kill switch: the user's session is flushed on
    their next request. CSRF is enforced by the parent APIKeyCookie for unsafe methods.
    """

    def authenticate(self, request: HttpRequest, key):
        user = request.user
        if not user.is_authenticated:
            return None
        if user.is_active and AllowedEmail.is_allowed(user.email):
            return user
        logout(request)
        return None


session_auth = AllowlistedSessionAuth()


def _client_ip(request: HttpRequest) -> str:
    return request.META.get("REMOTE_ADDR", "unknown")


class LoginIpThrottle(SimpleRateThrottle):
    scope = "login_ip"

    def __init__(self):
        super().__init__(rate=settings.LOGIN_THROTTLE_RATE)

    def get_cache_key(self, request):
        return self.cache_format % {"scope": self.scope, "ident": _client_ip(request)}


class LoginEmailThrottle(SimpleRateThrottle):
    scope = "login_email"

    def __init__(self):
        super().__init__(rate=settings.LOGIN_THROTTLE_RATE)

    def get_cache_key(self, request):
        import json

        try:
            email = normalize_email(json.loads(request.body or b"{}").get("email", ""))
        except (ValueError, AttributeError):
            return None
        if not email:
            return None
        return self.cache_format % {"scope": self.scope, "ident": email}


class RegisterIpThrottle(LoginIpThrottle):
    scope = "register_ip"


class GenerationUserThrottle(SimpleRateThrottle):
    """Per-user cap on AI generation requests (interim spend guard until credits ship).

    The rate is read per request so settings overrides take effect without a restart.
    """

    scope = "generation_user"

    def __init__(self):
        super().__init__(rate=settings.STUDIO_GENERATION_THROTTLE_RATE)

    def allow_request(self, request) -> bool:
        self.rate = settings.STUDIO_GENERATION_THROTTLE_RATE
        self.num_requests, self.duration = self.parse_rate(self.rate)
        return super().allow_request(request)

    def get_cache_key(self, request):
        user = getattr(request, "auth", None) or request.user
        if not getattr(user, "is_authenticated", False):
            return None
        return self.cache_format % {"scope": self.scope, "ident": user.pk}
