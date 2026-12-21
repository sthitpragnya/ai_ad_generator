from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from accounts.models import AllowedEmail, normalize_email
from workspaces.models import Workspace, WorkspaceMembership

GENERIC_REGISTER_ERROR = "Registration is not available for this email."


class RegistrationError(Exception):
    """User-facing registration failure. Messages never reveal allowlist or account state."""


def register_user(*, email: str, password: str):
    email = normalize_email(email)
    User = get_user_model()

    if not AllowedEmail.is_allowed(email) or User.objects.filter(email=email).exists():
        raise RegistrationError(GENERIC_REGISTER_ERROR)

    try:
        validate_password(password, user=User(email=email))
    except ValidationError as exc:
        raise RegistrationError(" ".join(exc.messages)) from exc

    try:
        with transaction.atomic():
            user = User.objects.create_user(email=email, password=password)
            workspace = Workspace.objects.create(name=f"{email}'s workspace")
            WorkspaceMembership.objects.create(
                user=user, workspace=workspace, role=WorkspaceMembership.Role.OWNER
            )
    except IntegrityError as exc:  # concurrent registration of the same email
        raise RegistrationError(GENERIC_REGISTER_ERROR) from exc
    return user
