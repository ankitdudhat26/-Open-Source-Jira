# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Intake → Microsoft Teams: a project admin adds Teams channels (Workflows webhook links) in Intake settings; every new
Intake request — from the client link, the app, the public API or the deploy board — is posted there as a card."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from plane.bgtasks.intake_teams_task import post_to_teams_channel, send_intake_to_teams
from plane.db.models import (
    Intake,
    IntakeIssue,
    IntakeTeamsChannel,
    Issue,
    Project,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)
from plane.license.utils.encryption import decrypt_data
from plane.utils.teams import TeamsLinkError, validate_teams_url

TEAMS_URL = (
    "https://prod-27.westeurope.logic.azure.com:443/workflows/abc123/triggers/manual/paths/invoke"
    "?api-version=2016-06-01&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=SECRETsignature987"
)
BASE = "/api/workspaces/{slug}/projects/{project_id}/intake-teams/"


def response(code):
    result = MagicMock()
    result.status_code = code
    return result


@pytest.fixture
def project(db, workspace, create_user):
    project = Project.objects.create(
        name="Zydus DMS Support", identifier="ZYD", workspace=workspace, created_by=create_user, intake_view=True
    )
    ProjectMember.objects.create(project=project, member=create_user, workspace=workspace, role=20)
    Intake.objects.create(name="Intake", project=project, is_default=True)
    State.objects.create(name="Triage", group="triage", project=project, workspace=workspace)
    State.objects.create(name="To Do", group="unstarted", project=project, workspace=workspace, default=True)
    return project


def url(workspace, project, path=""):
    return BASE.format(slug=workspace.slug, project_id=project.id) + path


def add_channel(session_client, workspace, project, name="Support team"):
    created = session_client.post(url(workspace, project), {"name": name, "url": TEAMS_URL}, format="json")
    assert created.status_code == 201, created.data
    return created.data


@pytest.mark.contract
class TestTeamsLinks:
    def test_only_workflow_links_are_accepted(self):
        assert validate_teams_url(f"  {TEAMS_URL} ") == TEAMS_URL
        assert validate_teams_url(
            "https://default123.0a.environment.api.powerplatform.com:443/powerautomate/automations/direct/workflows/x"
        )
        with pytest.raises(TeamsLinkError, match="switched those off"):
            validate_teams_url("https://acme.webhook.office.com/webhookb2/abc/IncomingWebhook/def")
        with pytest.raises(TeamsLinkError, match="not a Teams workflow link"):
            validate_teams_url("https://example.com/hook")
        with pytest.raises(TeamsLinkError):
            validate_teams_url("http://prod-1.westeurope.logic.azure.com/workflows/x")

    @pytest.mark.django_db
    def test_admins_add_channels_and_the_link_is_kept_secret(self, session_client, workspace, project):
        channel = add_channel(session_client, workspace, project)
        listed = session_client.get(url(workspace, project)).data

        assert channel["url_masked"].startswith("https://prod-27.westeurope.logic.azure.com/")
        assert "SECRET" not in str(listed) and "sig=" not in str(listed)
        stored = IntakeTeamsChannel.objects.get(pk=channel["id"])
        assert stored.webhook_url != TEAMS_URL and decrypt_data(stored.webhook_url) == TEAMS_URL
        assert [c["name"] for c in listed] == ["Support team"]

        off = session_client.patch(url(workspace, project, f"{channel['id']}/"), {"is_enabled": False}, format="json")
        assert off.data["is_enabled"] is False
        bad = session_client.patch(
            url(workspace, project, f"{channel['id']}/"), {"url": "https://x.com"}, format="json"
        )
        assert bad.status_code == 400
        assert session_client.delete(url(workspace, project, f"{channel['id']}/")).status_code == 204
        assert not IntakeTeamsChannel.objects.exists()

    @pytest.mark.django_db
    def test_members_cannot_manage_teams_channels(self, workspace, project):
        member = User.objects.create(email=f"m-{uuid4().hex[:6]}@example.com", username=f"m_{uuid4().hex[:6]}")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15)
        ProjectMember.objects.create(project=project, member=member, workspace=workspace, role=15)
        api = APIClient()
        api.force_authenticate(user=member)

        assert api.get(url(workspace, project)).status_code == 403
        assert api.post(url(workspace, project), {"name": "x", "url": TEAMS_URL}, format="json").status_code == 403

    @pytest.mark.django_db
    def test_send_test_reports_success_and_failure(self, session_client, workspace, project):
        channel = add_channel(session_client, workspace, project)
        test_url = url(workspace, project, f"{channel['id']}/test/")

        with patch("plane.utils.teams.pinned_fetch", return_value=response(202)) as fetch:
            ok = session_client.post(test_url)
        with patch("plane.utils.teams.pinned_fetch", return_value=response(404)):
            failed = session_client.post(test_url)

        assert ok.status_code == 200 and ok.data["channel"]["last_status"] == "sent"
        card = fetch.call_args.kwargs["json"]
        assert card["type"] == "message"
        assert card["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"
        assert failed.status_code == 400 and "workflow may be turned off" in failed.data["error"]
        assert failed.data["channel"]["last_status"] == "failed"


@pytest.mark.contract
class TestNewRequestsGoToTeams:
    @pytest.mark.django_db
    def test_a_request_made_in_the_app_is_queued_after_it_is_saved(
        self, session_client, workspace, project, django_capture_on_commit_callbacks
    ):
        add_channel(session_client, workspace, project)
        with (
            patch("plane.app.views.intake.base.issue_activity.delay"),
            patch("plane.bgtasks.intake_teams_task.send_intake_to_teams.delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            created = session_client.post(
                f"/api/workspaces/{workspace.slug}/projects/{project.id}/intake-issues/",
                {"issue": {"name": "Invoice mail body"}},
                format="json",
            )
        assert created.status_code == 200, created.data
        intake_issue_id, app_url = delay.call_args.args
        assert IntakeIssue.objects.get(pk=intake_issue_id).issue.name == "Invoice mail body"
        assert app_url

    @pytest.mark.django_db
    def test_nothing_is_queued_without_a_channel_that_is_on(
        self, session_client, workspace, project, django_capture_on_commit_callbacks
    ):
        channel = add_channel(session_client, workspace, project)
        IntakeTeamsChannel.objects.filter(pk=channel["id"]).update(is_enabled=False)
        with (
            patch("plane.app.views.intake.base.issue_activity.delay"),
            patch("plane.bgtasks.intake_teams_task.send_intake_to_teams.delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            session_client.post(
                f"/api/workspaces/{workspace.slug}/projects/{project.id}/intake-issues/",
                {"issue": {"name": "Login fails"}},
                format="json",
            )
        delay.assert_not_called()

    @pytest.mark.django_db
    def test_the_card_shows_title_subtitle_and_a_link(self, session_client, workspace, project, create_user):
        add_channel(session_client, workspace, project, "Support team")
        add_channel(session_client, workspace, project, "Managers chat")
        issue = Issue.objects.create(
            name="E-mail notification for transactions",
            description_html="<p>Shine gets no emails after a transaction.</p>",
            priority="high",
            project=project,
            workspace=workspace,
            state=State.objects.get(project=project, name="To Do"),
        )
        intake_issue = IntakeIssue.objects.create(
            intake=Intake.objects.get(project=project),
            issue=issue,
            project=project,
            workspace=workspace,
            source_email="manish@zydus.com",
        )
        IntakeIssue.objects.filter(pk=intake_issue.pk).update(created_by=create_user)

        with patch("plane.bgtasks.intake_teams_task.post_to_teams_channel.delay") as delay:
            send_intake_to_teams(str(intake_issue.id), "https://flow.example.com")

        assert delay.call_count == 2
        card = delay.call_args.args[1]["attachments"][0]["content"]
        texts = [block["text"] for block in card["body"]]
        assert texts[0] == f"New Intake request · ZYD-{issue.sequence_id}"
        assert texts[1] == "E-mail notification for transactions"
        assert "Zydus DMS Support" in texts[2] and "via the client request link" in texts[2]
        assert "Priority: High" in texts[3]
        assert "Shine gets no emails" in texts[4]
        assert card["actions"][0]["url"] == (
            f"https://flow.example.com/{workspace.slug}/projects/{project.id}/intake"
            f"?currentTab=open&inboxIssueId={issue.id}"
        )

    @pytest.mark.django_db
    def test_a_busy_teams_is_tried_again_and_the_outcome_is_kept(self, session_client, workspace, project):
        channel = add_channel(session_client, workspace, project)
        payload = {"type": "message", "attachments": []}

        with patch("plane.utils.teams.pinned_fetch", side_effect=[response(429), response(202)]) as fetch:
            post_to_teams_channel.apply(args=(channel["id"], payload))
        sent = IntakeTeamsChannel.objects.get(pk=channel["id"])
        with patch("plane.utils.teams.pinned_fetch", return_value=response(503)) as failing:
            post_to_teams_channel.apply(args=(channel["id"], payload))
        failed = IntakeTeamsChannel.objects.get(pk=channel["id"])

        assert fetch.call_count == 2 and sent.last_status == "sent" and sent.failure_count == 0
        assert failing.call_count == 4  # first try and three retries
        assert failed.last_status == "failed" and failed.failure_count == 1 and "503" in failed.last_error


@pytest.mark.contract
class TestClientLinkRequest:
    @pytest.mark.django_db
    def test_a_request_from_the_client_link_is_queued_for_teams(
        self, session_client, workspace, project, django_capture_on_commit_callbacks
    ):
        add_channel(session_client, workspace, project)
        form_url = f"/api/workspaces/{workspace.slug}/projects/{project.id}/intake-form/"
        anchor = session_client.patch(form_url, {"is_enabled": True}, format="json").data["anchor"]
        client = User.objects.create(email=f"c-{uuid4().hex[:6]}@example.com", username=f"c_{uuid4().hex[:6]}")
        with patch("plane.app.views.intake.form.intake_form_invitation.delay"):
            session_client.post(f"{form_url}invites/", {"emails": [client.email]}, format="json")
        api = APIClient()
        api.force_authenticate(user=client)

        with (
            patch("plane.space.views.intake_form.issue_activity.delay"),
            patch("plane.space.views.intake_form.intake_request_received.delay"),
            patch("plane.bgtasks.intake_teams_task.send_intake_to_teams.delay") as delay,
            django_capture_on_commit_callbacks(execute=True),
        ):
            sent = api.post(
                f"/api/public/intake-forms/{anchor}/requests/", {"issue": {"name": "Login fails"}}, format="json"
            )

        assert sent.status_code == 201, sent.data
        assert delay.call_args.args[0] == sent.data["id"]
