"""Single entry point for workspace scoping. Every domain query goes through `scoped()` (or a
helper built on it), and cross-tenant lookups surface as 404 — never 403 — so the API never
confirms that another workspace's object exists."""

from django.db.models import Model, QuerySet
from django.http import Http404
from django.shortcuts import get_object_or_404

from workspaces.models import Workspace

_CACHE_ATTR = "_adgen_workspace"


def current_workspace(request) -> Workspace:
    """The authenticated user's single workspace (one per user in M1)."""
    cached = getattr(request, _CACHE_ATTR, None)
    if cached is not None:
        return cached
    user = getattr(request, "auth", None) or request.user
    try:
        workspace = Workspace.objects.get(memberships__user=user)
    except Workspace.DoesNotExist as exc:  # e.g. a superuser created via createsuperuser
        raise Http404("No workspace") from exc
    setattr(request, _CACHE_ATTR, workspace)
    return workspace


def scoped(qs: QuerySet, request, field: str = "workspace") -> QuerySet:
    """Filter `qs` to rows whose `field` points at the request's workspace."""
    # Filter by id: works for FK paths ("workspace", "project__workspace") and for "pk".
    return qs.filter(**{field: current_workspace(request).pk})


def get_scoped_or_404(qs: QuerySet, request, field: str = "workspace", **lookup) -> Model:
    return get_object_or_404(scoped(qs, request, field), **lookup)


def workspace_for_user(user) -> Workspace | None:
    """Request-less variant (WebSocket consumers, background code). None when there is none."""
    return Workspace.objects.filter(memberships__user=user).first()
