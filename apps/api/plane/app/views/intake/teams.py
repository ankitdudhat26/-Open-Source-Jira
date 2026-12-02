# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Third party imports
from rest_framework import status
from rest_framework.response import Response

# Module imports
from ..base import BaseAPIView
from plane.app.permissions import allow_permission, ROLE
from plane.db.models import IntakeTeamsChannel, Project
from plane.license.utils.encryption import decrypt_data, encrypt_data
from plane.utils.host import base_host
from plane.utils.teams import TeamsLinkError, intake_card, mask_url, post_card, validate_teams_url

MAX_CHANNELS = 10


def channel_data(channel):
    return {
        "id": str(channel.id),
        "name": channel.name,
        # the link is a secret: only enough of it to recognise it
        "url_masked": mask_url(decrypt_data(channel.webhook_url)),
        "is_enabled": channel.is_enabled,
        "last_status": channel.last_status,
        "last_error": channel.last_error,
        "last_sent_at": channel.last_sent_at,
        "failure_count": channel.failure_count,
        "created_at": channel.created_at,
    }


def _name(name):
    name = " ".join(str(name or "").split())[:255]
    return name


class IntakeTeamsChannelEndpoint(BaseAPIView):
    """The Microsoft Teams channels and chats a project's new Intake requests are posted to (project admins)."""

    @allow_permission([ROLE.ADMIN])
    def get(self, request, slug, project_id):
        channels = IntakeTeamsChannel.objects.filter(project_id=project_id, workspace__slug=slug)
        return Response([channel_data(channel) for channel in channels], status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN])
    def post(self, request, slug, project_id):
        project = Project.objects.get(pk=project_id, workspace__slug=slug)
        name = _name(request.data.get("name"))
        if not name:
            return Response(
                {"error": "Give the channel a name, e.g. Support team."}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            url = validate_teams_url(request.data.get("url"))
        except TeamsLinkError as error:
            return Response({"error": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        if IntakeTeamsChannel.objects.filter(project_id=project_id).count() >= MAX_CHANNELS:
            return Response(
                {"error": f"A project can post to at most {MAX_CHANNELS} Teams channels."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        channel = IntakeTeamsChannel.objects.create(
            project=project, workspace_id=project.workspace_id, name=name, webhook_url=encrypt_data(url)
        )
        return Response(channel_data(channel), status=status.HTTP_201_CREATED)


class IntakeTeamsChannelDetailEndpoint(BaseAPIView):
    """Rename, change the link, switch on/off or remove one Teams channel."""

    def _channel(self, slug, project_id, pk):
        return IntakeTeamsChannel.objects.filter(pk=pk, project_id=project_id, workspace__slug=slug).first()

    @allow_permission([ROLE.ADMIN])
    def patch(self, request, slug, project_id, pk):
        channel = self._channel(slug, project_id, pk)
        if channel is None:
            return Response({"error": "Teams channel not found."}, status=status.HTTP_404_NOT_FOUND)
        fields = []
        if "name" in request.data:
            name = _name(request.data.get("name"))
            if not name:
                return Response({"error": "Give the channel a name."}, status=status.HTTP_400_BAD_REQUEST)
            channel.name = name
            fields.append("name")
        if "url" in request.data:
            try:
                channel.webhook_url = encrypt_data(validate_teams_url(request.data.get("url")))
            except TeamsLinkError as error:
                return Response({"error": str(error)}, status=status.HTTP_400_BAD_REQUEST)
            # a new link starts clean
            channel.last_status, channel.last_error, channel.failure_count = "", "", 0
            fields += ["webhook_url", "last_status", "last_error", "failure_count"]
        if "is_enabled" in request.data:
            channel.is_enabled = bool(request.data.get("is_enabled"))
            fields.append("is_enabled")
        if fields:
            channel.save(update_fields=[*fields, "updated_at"])
        return Response(channel_data(channel), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN])
    def delete(self, request, slug, project_id, pk):
        channel = self._channel(slug, project_id, pk)
        if channel is None:
            return Response({"error": "Teams channel not found."}, status=status.HTTP_404_NOT_FOUND)
        channel.delete(soft=False)
        return Response(status=status.HTTP_204_NO_CONTENT)


class IntakeTeamsChannelTestEndpoint(BaseAPIView):
    """Send a sample card now, so the admin sees at once whether the link works."""

    @allow_permission([ROLE.ADMIN])
    def post(self, request, slug, project_id, pk):
        channel = (
            IntakeTeamsChannel.objects.select_related("project", "project__workspace")
            .filter(pk=pk, project_id=project_id, workspace__slug=slug)
            .first()
        )
        if channel is None:
            return Response({"error": "Teams channel not found."}, status=status.HTTP_404_NOT_FOUND)
        url = decrypt_data(channel.webhook_url)
        if not url:
            return Response(
                {"error": "The saved link could not be read. Paste the Teams workflow link again."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        project = channel.project
        user = request.user
        sender = f"{user.first_name or ''} {user.last_name or ''}".strip() or user.display_name or user.email
        payload = intake_card(
            {
                "key": f"{project.identifier}-0",
                "title": "Example: Login button does nothing on the checkout page",
                "project_name": project.name,
                "sender": sender,
                "source": "test from the Intake settings",
                "priority": "High",
                "labels": "",
                "description": "New requests of this project will appear here with their title, who sent them and a "
                "link to open them in Intake.",
                "url": f"{base_host(request=request, is_app=True).rstrip('/')}/{project.workspace.slug}/projects/"
                f"{project.id}/intake",
            },
            is_test=True,
        )
        ok, _, error = post_card(url, payload)
        # the outcome shows on the settings page like a real send
        from plane.bgtasks.intake_teams_task import record

        record(channel.id, ok, error)
        channel.refresh_from_db()
        if not ok:
            return Response({"error": error, "channel": channel_data(channel)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"ok": True, "channel": channel_data(channel)}, status=status.HTTP_200_OK)
