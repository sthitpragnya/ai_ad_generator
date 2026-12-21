from django.contrib.auth import authenticate, login, logout
from django.middleware.csrf import get_token
from ninja import Router, Schema, Status
from ninja.errors import HttpError
from ninja.utils import check_csrf
from pydantic import EmailStr

from accounts.models import AllowedEmail, normalize_email
from accounts.services import RegistrationError, register_user
from core.auth import LoginEmailThrottle, LoginIpThrottle, RegisterIpThrottle, session_auth

router = Router(tags=["auth"])


class Credentials(Schema):
    email: EmailStr
    password: str


class MeOut(Schema):
    id: int
    email: str


def _me(user) -> dict:
    return {"id": user.id, "email": user.email}


@router.get("/csrf", auth=None, response={204: None})
def csrf(request):
    """Sets the csrftoken cookie the SPA echoes back in X-CSRFToken."""
    get_token(request)
    return Status(204, None)


@router.post("/register", auth=None, response={201: MeOut}, throttle=[RegisterIpThrottle()])
def register(request, data: Credentials):
    if (forbidden := check_csrf(request)) is not None:
        return forbidden
    try:
        user = register_user(email=data.email, password=data.password)
    except RegistrationError as exc:
        raise HttpError(400, str(exc)) from exc
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return Status(201, _me(user))


@router.post(
    "/login", auth=None, response=MeOut, throttle=[LoginIpThrottle(), LoginEmailThrottle()]
)
def login_view(request, data: Credentials):
    if (forbidden := check_csrf(request)) is not None:
        return forbidden
    email = normalize_email(data.email)
    user = authenticate(request, username=email, password=data.password)
    if user is None or not AllowedEmail.is_allowed(email):
        raise HttpError(401, "Invalid email or password.")
    login(request, user)
    return _me(user)


@router.post("/logout", auth=session_auth, response={204: None})
def logout_view(request):
    logout(request)
    return Status(204, None)


@router.get("/me", auth=session_auth, response=MeOut)
def me(request):
    return _me(request.auth)
