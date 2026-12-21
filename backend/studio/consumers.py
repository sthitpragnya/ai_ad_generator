"""Server → client project events. Messages are hints: the client refetches state over REST on
every message and after every reconnect (Channels is at-most-once and unordered)."""

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from accounts.models import AllowedEmail
from core.tenancy import workspace_for_user
from projects.models import Project

FORBIDDEN = 4403


def project_group(project_id: int) -> str:
    return f"project.{project_id}"


@database_sync_to_async
def _may_watch(user, project_id: int) -> bool:
    if not (user.is_authenticated and user.is_active and AllowedEmail.is_allowed(user.email)):
        return False
    workspace = workspace_for_user(user)
    return (
        workspace is not None
        and Project.objects.filter(pk=project_id, workspace=workspace).exists()
    )


class ProjectConsumer(AsyncJsonWebsocketConsumer):
    group = None

    async def connect(self):
        project_id = self.scope["url_route"]["kwargs"]["project_id"]
        if not await _may_watch(self.scope["user"], project_id):
            # Accept, then close with 4403: a pre-accept rejection reaches browsers as 1006,
            # which the client would keep retrying.
            await self.accept()
            await self.close(code=FORBIDDEN)
            return
        self.group = project_group(project_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        if self.group:
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def receive_json(self, content, **kwargs):
        """Server-push only; ignore anything the client sends."""

    async def job_updated(self, event):
        await self.send_json({"type": "job.updated", **event["payload"]})
