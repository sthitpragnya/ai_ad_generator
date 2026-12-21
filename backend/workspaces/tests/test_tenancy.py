import pytest
from django.db import IntegrityError
from django.test import RequestFactory

from core.tenancy import current_workspace, scoped
from workspaces.models import Workspace, WorkspaceMembership

pytestmark = pytest.mark.django_db


def test_a_user_cannot_belong_to_a_second_workspace(make_user):
    user = make_user("a@test.dev")
    other = Workspace.objects.create(name="other")

    with pytest.raises(IntegrityError):
        WorkspaceMembership.objects.create(user=user, workspace=other)


def test_current_workspace_is_the_users_own_workspace(make_user):
    a = make_user("a@test.dev")
    make_user("b@test.dev")
    request = RequestFactory().get("/")
    request.auth = a

    assert current_workspace(request) == WorkspaceMembership.objects.get(user=a).workspace


def test_scoped_filters_a_queryset_to_the_request_workspace(make_user):
    a = make_user("a@test.dev")
    b = make_user("b@test.dev")
    request = RequestFactory().get("/")
    request.auth = a

    visible = scoped(Workspace.objects.all(), request, field="pk")

    assert list(visible) == [WorkspaceMembership.objects.get(user=a).workspace]
    assert WorkspaceMembership.objects.get(user=b).workspace not in visible
