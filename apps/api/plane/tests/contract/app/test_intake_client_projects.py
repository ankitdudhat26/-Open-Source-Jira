# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""One request link, several projects: an admin adds a client's other projects in Settings → Intake → Invited clients
("Add project"). The client keeps using the same link; with more than one project the form asks which one, and the
request lands in that project's Intake. With one project nothing changes."""

from unittest.mock import patch
from uuid import uuid4

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    Intake,
    IntakeForm,
    IntakeFormInvite,
    IntakeIssue,
    Project,
    ProjectMember,
    User,
    Workspace,
    WorkspaceMember,
)

BASE = "/api/workspaces/{slug}/projects/{project_id}/intake-form/"
PORTAL = "/api/public/intake-forms/{anchor}/"


@pytest.fixture(autouse=True)
def no_background_tasks():
    with (
        patch("plane.space.views.intake_form.issue_activity.delay"),
        patch("plane.space.views.intake_form.intake_request_received.delay"),
        patch("plane.app.views.intake.form.intake_form_invitation.delay") as invitation,
    ):
        yield invitation


def _project(workspace, admin, name, identifier, intake=True):
    project = Project.objects.create(
        name=name, identifier=identifier, workspace=workspace, created_by=admin, intake_view=intake
    )
    ProjectMember.objects.create(project=project, member=admin, workspace=workspace, role=20)
    Intake.objects.create(name=f"{name} Intake", project=project, is_default=True)
    return project


def _url(workspace, project, path=""):
    return BASE.format(slug=workspace.slug, project_id=project.id) + path


@pytest.fixture
def project_a(db, workspace, create_user):
    return _project(workspace, create_user, "Printing Limitless", "PRL")


@pytest.fixture
def project_b(db, workspace, create_user):
    return _project(workspace, create_user, "Sales Pilot", "SAL")


@pytest.fixture
def client_user(db):
    unique_id = uuid4().hex[:8]
    return User.objects.create(email=f"client-{unique_id}@example.com", username=f"client_{unique_id}")


@pytest.fixture
def client_api(client_user):
    api = APIClient()
    api.force_authenticate(user=client_user)
    return api


@pytest.fixture
def invited(session_client, workspace, project_a, client_user):
    """The client invited to project A, whose request link is on. Returns (invite id, A's anchor)."""
    anchor = session_client.patch(_url(workspace, project_a), {"is_enabled": True}, format="json").data["anchor"]
    invites = session_client.post(
        _url(workspace, project_a, "invites/"), {"emails": [client_user.email], "send_email": False}, format="json"
    ).data
    return invites[0]["id"], anchor


def _add(session_client, workspace, project, invite_id, target, **extra):
    url = _url(workspace, project, f"invites/{invite_id}/projects/")
    return session_client.post(url, {"project_id": str(target.id), **extra}, format="json")


def _send(api, anchor, project_id, name="Login fails"):
    return api.post(
        PORTAL.format(anchor=anchor) + "requests/",
        {"project_id": str(project_id), "issue": {"name": name}},
        format="json",
    )


@pytest.mark.contract
class TestOneProject:
    @pytest.mark.django_db
    def test_a_client_with_one_project_gets_no_project_choice(self, client_api, invited, project_a):
        _, anchor = invited
        portal = client_api.get(PORTAL.format(anchor=anchor)).data
        assert portal["access"] == "ok"
        assert [form["project_id"] for form in portal["forms"]] == [str(project_a.id)]

    @pytest.mark.django_db
    def test_the_invited_client_row_lists_its_project(self, session_client, workspace, project_a, invited):
        rows = session_client.get(_url(workspace, project_a, "invites/")).data
        assert rows[0]["projects"] == [
            {
                "id": str(project_a.id),
                "name": "Printing Limitless",
                "is_current": True,
                "is_open": True,
                "access": "invite",
                "can_remove": False,
            }
        ]


@pytest.mark.contract
class TestAddAnotherProject:
    @pytest.mark.django_db
    def test_adding_a_project_turns_on_its_link_and_tells_the_client(
        self, session_client, workspace, project_a, project_b, client_user, invited, no_background_tasks
    ):
        invite_id, anchor = invited
        added = _add(session_client, workspace, project_a, invite_id, project_b)

        assert added.status_code == status.HTTP_200_OK, added.data
        assert added.data["link_turned_on"] is True
        assert IntakeForm.objects.get(project=project_b).is_enabled is True
        assert IntakeFormInvite.objects.filter(project=project_b, email=client_user.email).exists()
        projects = added.data["invites"][0]["projects"]
        assert [(p["name"], p["is_current"], p["can_remove"]) for p in projects] == [
            ("Printing Limitless", True, False),
            ("Sales Pilot", False, True),
        ]
        # the email says the new project — with the link the client already uses
        email, project_id, link, _ = no_background_tasks.call_args.args
        assert (email, project_id) == (client_user.email, str(project_b.id)) and link.endswith(f"intake/{anchor}?project={project_b.id}")

    @pytest.mark.django_db
    def test_the_same_link_offers_both_projects_and_files_the_request_in_the_chosen_one(
        self, session_client, client_api, workspace, project_a, project_b, invited
    ):
        invite_id, anchor = invited
        _add(session_client, workspace, project_a, invite_id, project_b, send_email=False)

        portal = client_api.get(PORTAL.format(anchor=anchor)).data
        assert [form["project_name"] for form in portal["forms"]] == ["Printing Limitless", "Sales Pilot"]

        sent = _send(client_api, anchor, project_b.id, "Invoice export")
        assert sent.status_code == status.HTTP_201_CREATED, sent.data
        assert sent.data["project_id"] == str(project_b.id)
        request = IntakeIssue.objects.get(pk=sent.data["id"])
        assert request.project_id == project_b.id and request.intake.project_id == project_b.id
        assert request.issue.name == "Invoice export"
        # and its own requests list shows both projects' requests
        _send(client_api, anchor, project_a.id, "Login fails")
        names = {row["name"] for row in client_api.get(PORTAL.format(anchor=anchor) + "requests/").data}
        assert names == {"Invoice export", "Login fails"}

    @pytest.mark.django_db
    def test_a_project_not_added_cannot_be_picked(
        self, session_client, client_api, workspace, create_user, project_a, invited
    ):
        _, anchor = invited
        other = _project(workspace, create_user, "Mova Ride", "MOV")
        IntakeForm.objects.create(project=other, is_enabled=True)

        assert _send(client_api, anchor, other.id).status_code == status.HTTP_403_FORBIDDEN
        assert not IntakeIssue.objects.filter(project=other).exists()

    @pytest.mark.django_db
    def test_a_project_with_intake_off_is_refused(self, session_client, workspace, create_user, project_a, invited):
        invite_id, _ = invited
        closed = _project(workspace, create_user, "Archive", "ARC", intake=False)

        refused = _add(session_client, workspace, project_a, invite_id, closed)
        assert refused.status_code == status.HTTP_400_BAD_REQUEST
        assert "Turn on Intake in Archive" in refused.data["error"]
        assert not IntakeFormInvite.objects.filter(project=closed).exists()

    @pytest.mark.django_db
    def test_adding_twice_keeps_one_invite(self, session_client, workspace, project_a, project_b, invited):
        invite_id, _ = invited
        _add(session_client, workspace, project_a, invite_id, project_b, send_email=False)
        again = _add(session_client, workspace, project_a, invite_id, project_b, send_email=False)

        assert again.status_code == status.HTTP_200_OK and again.data["link_turned_on"] is False
        assert IntakeFormInvite.objects.filter(project=project_b).count() == 1


@pytest.mark.contract
class TestRemoveAProject:
    @pytest.mark.django_db
    def test_removing_a_project_takes_it_off_the_form(
        self, session_client, client_api, workspace, project_a, project_b, client_user, invited
    ):
        invite_id, anchor = invited
        _add(session_client, workspace, project_a, invite_id, project_b, send_email=False)

        removed = session_client.delete(_url(workspace, project_a, f"invites/{invite_id}/projects/{project_b.id}/"))

        assert removed.status_code == status.HTTP_200_OK, removed.data
        assert [p["name"] for p in removed.data["invites"][0]["projects"]] == ["Printing Limitless"]
        assert not IntakeFormInvite.objects.filter(project=project_b, email=client_user.email).exists()
        assert len(client_api.get(PORTAL.format(anchor=anchor)).data["forms"]) == 1
        assert _send(client_api, anchor, project_b.id).status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_this_project_is_removed_with_remove_not_here(self, session_client, workspace, project_a, invited):
        invite_id, _ = invited
        refused = session_client.delete(_url(workspace, project_a, f"invites/{invite_id}/projects/{project_a.id}/"))
        assert refused.status_code == status.HTTP_400_BAD_REQUEST
        assert IntakeFormInvite.objects.filter(pk=invite_id).exists()


@pytest.mark.contract
class TestOnlyTheirOwnProjects:
    @pytest.mark.django_db
    def test_a_project_admin_can_only_add_projects_they_administer(
        self, session_client, workspace, create_user, project_a, project_b, invited
    ):
        invite_id, _ = invited
        # an admin of A who is not in B (a workspace admin, like the rule of the project endpoints: in the project)
        admin = User.objects.create(email=f"pa-{uuid4().hex[:6]}@example.com", username=f"pa_{uuid4().hex[:6]}")
        WorkspaceMember.objects.create(workspace=workspace, member=admin, role=20)
        ProjectMember.objects.create(project=project_a, member=admin, workspace=workspace, role=20)
        api = APIClient()
        api.force_authenticate(user=admin)

        listed = api.get(_url(workspace, project_a, "client-projects/")).data
        assert [p["name"] for p in listed] == ["Printing Limitless"]
        refused = _add(api, workspace, project_a, invite_id, project_b)
        assert refused.status_code == status.HTTP_403_FORBIDDEN
        assert "Only an admin of Sales Pilot" in refused.data["error"]
        # the chip of a project they do not administer has no remove button
        IntakeFormInvite.objects.create(project=project_b, email=IntakeFormInvite.objects.get(pk=invite_id).email)
        row = api.get(_url(workspace, project_a, "invites/")).data[0]
        assert {p["name"]: p["can_remove"] for p in row["projects"]} == {
            "Printing Limitless": False,
            "Sales Pilot": False,
        }
        assert (
            api.delete(_url(workspace, project_a, f"invites/{invite_id}/projects/{project_b.id}/")).status_code
            == status.HTTP_403_FORBIDDEN
        )

    @pytest.mark.django_db
    def test_members_cannot_manage_client_projects(self, workspace, project_a, project_b, invited):
        invite_id, _ = invited
        member = User.objects.create(email=f"m-{uuid4().hex[:6]}@example.com", username=f"m_{uuid4().hex[:6]}")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15)
        ProjectMember.objects.create(project=project_a, member=member, workspace=workspace, role=15)
        api = APIClient()
        api.force_authenticate(user=member)

        assert api.get(_url(workspace, project_a, "client-projects/")).status_code == status.HTTP_403_FORBIDDEN
        assert _add(api, workspace, project_a, invite_id, project_b).status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_a_project_of_another_workspace_is_not_found(
        self, session_client, workspace, create_user, project_a, invited
    ):
        invite_id, _ = invited
        elsewhere = Workspace.objects.create(name="Other", owner=create_user, slug=f"other-{uuid4().hex[:6]}")
        WorkspaceMember.objects.create(workspace=elsewhere, member=create_user, role=20)
        foreign = _project(elsewhere, create_user, "Foreign", "FOR")

        assert _add(session_client, workspace, project_a, invite_id, foreign).status_code == status.HTTP_404_NOT_FOUND
        assert not IntakeFormInvite.objects.filter(project=foreign).exists()


@pytest.mark.contract
class TestReviewFixes:
    @pytest.mark.django_db
    def test_the_link_keeps_working_after_the_client_leaves_the_links_project(
        self, session_client, client_api, workspace, project_a, project_b, client_user, invited
    ):
        invite_id, anchor = invited
        _add(session_client, workspace, project_a, invite_id, project_b, send_email=False)
        IntakeFormInvite.objects.filter(project=project_a, email=client_user.email).delete()

        portal = client_api.get(PORTAL.format(anchor=anchor)).data
        assert portal["access"] == "ok"
        assert [form["project_name"] for form in portal["forms"]] == ["Sales Pilot"]
        assert _send(client_api, anchor, project_b.id).status_code == status.HTTP_201_CREATED
        assert _send(client_api, anchor, project_a.id).status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.django_db
    def test_a_stranger_on_the_link_is_still_not_invited(self, invited):
        _, anchor = invited
        stranger = User.objects.create(email=f"s-{uuid4().hex[:6]}@example.com", username=f"s_{uuid4().hex[:6]}")
        api = APIClient()
        api.force_authenticate(user=stranger)
        assert api.get(PORTAL.format(anchor=anchor)).data["access"] == "not_invited"
        assert _send(api, anchor, uuid4()).status_code == status.HTTP_404_NOT_FOUND

    @pytest.mark.django_db
    def test_a_client_member_project_is_not_removable_here(
        self, session_client, workspace, project_a, project_b, client_user, invited
    ):
        invite_id, _ = invited
        _add(session_client, workspace, project_a, invite_id, project_b, send_email=False)
        ProjectMember.objects.create(project=project_b, member=client_user, workspace=workspace, role=5)

        row = session_client.get(_url(workspace, project_a, "invites/")).data[0]
        beta = next(p for p in row["projects"] if p["name"] == "Sales Pilot")
        assert beta["access"] == "member" and beta["can_remove"] is False

    @pytest.mark.django_db
    def test_projects_the_viewer_is_not_in_are_counted_not_named(
        self, workspace, create_user, project_a, client_user, invited
    ):
        private = _project(workspace, create_user, "Acquisition X", "ACQ")
        IntakeFormInvite.objects.create(project=private, email=client_user.email)
        viewer = User.objects.create(email=f"v-{uuid4().hex[:6]}@example.com", username=f"v_{uuid4().hex[:6]}")
        WorkspaceMember.objects.create(workspace=workspace, member=viewer, role=15)
        ProjectMember.objects.create(project=project_a, member=viewer, workspace=workspace, role=20)
        api = APIClient()
        api.force_authenticate(user=viewer)

        row = api.get(_url(workspace, project_a, "invites/")).data[0]
        assert [p["name"] for p in row["projects"]] == ["Printing Limitless"]
        assert row["hidden_project_count"] == 1

    @pytest.mark.django_db
    def test_with_this_link_off_the_email_carries_the_added_projects_link(
        self, session_client, workspace, project_a, project_b, invited, no_background_tasks
    ):
        invite_id, _ = invited
        session_client.patch(_url(workspace, project_a), {"is_enabled": False}, format="json")

        _add(session_client, workspace, project_a, invite_id, project_b)

        link = no_background_tasks.call_args.args[2]
        assert link.endswith(f"intake/{IntakeForm.objects.get(project=project_b).anchor}?project={project_b.id}")

    @pytest.mark.django_db
    def test_roles_and_access_of_the_added_project_apply(
        self, session_client, workspace, project_a, project_b, invited
    ):
        invite_id, _ = invited

        def deny_b(user, slug, project_id, feature, action):
            return str(project_id) == str(project_b.id)

        with patch("plane.app.views.intake.form.denies", side_effect=deny_b):
            listed = session_client.get(_url(workspace, project_a, "client-projects/")).data
            refused = _add(session_client, workspace, project_a, invite_id, project_b)

        assert "Sales Pilot" not in [p["name"] for p in listed]
        assert refused.status_code == status.HTTP_403_FORBIDDEN
        assert not IntakeFormInvite.objects.filter(project=project_b).exists()


@pytest.mark.contract
class TestPortalByProject:
    @pytest.mark.django_db
    def test_notifications_can_be_limited_to_the_picked_project(
        self, session_client, client_api, workspace, project_a, project_b, invited
    ):
        invite_id, anchor = invited
        _add(session_client, workspace, project_a, invite_id, project_b, send_email=False)
        sent_a = _send(client_api, anchor, project_a.id, "Login fails").data["id"]
        sent_b = _send(client_api, anchor, project_b.id, "Invoice export").data["id"]
        # decided by the team: they show in the bell
        IntakeIssue.objects.filter(pk__in=[sent_a, sent_b]).update(status=1)
        url = PORTAL.format(anchor=anchor) + "notifications/"

        everything = client_api.get(url).data
        only_b = client_api.get(url, {"project": str(project_b.id)}).data
        elsewhere = client_api.get(url, {"project": str(uuid4())}).data

        assert {event["title"] for event in everything} == {"Login fails", "Invoice export"}
        assert [(event["title"], event["project_id"]) for event in only_b] == [("Invoice export", str(project_b.id))]
        assert elsewhere == []

    @pytest.mark.django_db
    def test_requests_and_work_items_say_their_project(
        self, session_client, client_api, workspace, project_a, project_b, invited
    ):
        invite_id, anchor = invited
        _add(session_client, workspace, project_a, invite_id, project_b, send_email=False)
        _send(client_api, anchor, project_b.id, "Invoice export")

        rows = client_api.get(PORTAL.format(anchor=anchor) + "requests/").data
        assert [(row["name"], row["project_id"]) for row in rows] == [("Invoice export", str(project_b.id))]
