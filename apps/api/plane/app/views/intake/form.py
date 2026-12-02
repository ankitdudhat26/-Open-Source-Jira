# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Django imports
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import Count
from django.db.models.functions import Lower
from django.utils import timezone

# Third party imports
from rest_framework import status
from rest_framework.response import Response

# Module imports
from ..base import BaseAPIView
from plane.app.permissions import allow_permission, ROLE
from plane.bgtasks.intake_form_invitation_task import intake_form_invitation
from plane.db.models import IntakeFormInvite, IntakeIssue, Project, ProjectMember, User, WorkspaceMember
from plane.db.models.intake import get_form_anchor
from plane.utils.access_control import denies
from plane.utils.host import base_host
from plane.utils.intake_form import (
    CLIENT_ROLE,
    IntakeFormError,
    form_fields,
    get_form,
    open_form_filter,
    save_form_fields,
)
from plane.utils.project_membership import is_project_client

MAX_INVITES_PER_REQUEST = 50


def form_url(request, form):
    return f"{base_host(request=request, is_space=True)}intake/{form.anchor}"


def _member_ids(project_id):
    """The active members of the project (who can be emailed about new requests)."""
    return {
        str(member_id)
        for member_id in ProjectMember.objects.filter(
            project_id=project_id, is_active=True, member__is_bot=False
        ).values_list("member_id", flat=True)
    }


def _form_data(request, form):
    members = _member_ids(form.project_id)
    return {
        "anchor": form.anchor,
        "url": form_url(request, form),
        "is_enabled": form.is_enabled,
        "fields": form_fields(form.project_id),
        # who is emailed when a client sends a request (members who left the project are dropped)
        "notify_member_ids": [
            str(member_id) for member_id in form.notify_member_ids or [] if str(member_id) in members
        ],
    }


def _client_projects_by_email(project, emails):
    """{email: [project, ...]} — every project of the workspace each client can send requests to: invited to its form,
    or a client of the project. One request link serves all of them (the client picks the project on the form)."""
    by_email = {email: {} for email in emails}
    if not emails:
        return {}
    invites = (
        IntakeFormInvite.objects.annotate(lower_email=Lower("email"))
        .filter(
            workspace_id=project.workspace_id,
            lower_email__in=emails,
            project__archived_at__isnull=True,
            project__deleted_at__isnull=True,
        )
        .select_related("project")
    )
    for invite in invites:
        by_email[invite.lower_email][invite.project_id] = (invite.project, "invite")
    client_members = (
        ProjectMember.objects.annotate(lower_email=Lower("member__email"))
        .filter(
            workspace_id=project.workspace_id,
            lower_email__in=emails,
            role=CLIENT_ROLE,
            is_active=True,
            project__archived_at__isnull=True,
            project__deleted_at__isnull=True,
        )
        .select_related("project")
    )
    for member in client_members:
        # a client of the project keeps it whatever the invites say — managed in that project's Members, not here
        by_email[member.lower_email][member.project_id] = (member.project, "member")
    return by_email


def _invites_data(project_id, user=None):
    """The clients invited to the project's form; for each, all the projects they can send requests to on the link."""
    project = Project.objects.get(pk=project_id)
    invites = list(IntakeFormInvite.objects.filter(project_id=project_id).order_by("email"))
    emails = [invite.email.lower() for invite in invites]
    users = {user.email.lower(): user for user in User.objects.filter(email__in=emails)} if emails else {}
    request_counts = dict(
        IntakeIssue.objects.filter(project_id=project_id, created_by__in=list(users.values()))
        .values("created_by_id")
        .annotate(count=Count("id"))
        .values_list("created_by_id", "count")
    )
    projects_by_email = _client_projects_by_email(project, emails)
    open_ids = set(
        Project.objects.filter(open_form_filter(), workspace_id=project.workspace_id).values_list("id", flat=True)
    )
    manageable = manageable_project_ids(user, project, "delete") if user else set()
    # other projects are named only to someone who can see them (a workspace admin, or a member of the project)
    visible = visible_project_ids(user, project.workspace_id) if user else {project.id}
    data = []
    for invite in invites:
        client = users.get(invite.email.lower())
        all_projects = list(projects_by_email.get(invite.email.lower(), {}).values())
        client_projects = sorted(
            [item for item in all_projects if item[0].id == project.id or item[0].id in visible],
            key=lambda item: (item[0].id != project.id, item[0].name.casefold()),
        )
        data.append(
            {
                "id": str(invite.id),
                "email": invite.email,
                "name": (client.display_name if client else "") or "",
                "has_account": bool(client),
                "request_count": request_counts.get(client.id, 0) if client else 0,
                "last_sent_at": invite.last_sent_at,
                "created_at": invite.created_at,
                "projects": [
                    {
                        "id": str(item.id),
                        "name": item.name,
                        "is_current": item.id == project.id,
                        # the project takes requests now (Intake and its request link on)
                        "is_open": item.id in open_ids,
                        # invited here (removable by an admin of that project); "member": a client of the project
                        "access": access,
                        "can_remove": item.id != project.id and access == "invite" and item.id in manageable,
                    }
                    for item, access in client_projects
                ],
                # their projects the viewer is not in: counted, not named
                "hidden_project_count": len(all_projects) - len(client_projects),
            }
        )
    return data


def admin_project_ids(user, workspace_id):
    """The projects of the workspace the user administers (project Admin, or a workspace admin in the project) —
    the ones they may add a client to."""
    memberships = ProjectMember.objects.filter(
        member=user,
        workspace_id=workspace_id,
        is_active=True,
        project__archived_at__isnull=True,
        project__deleted_at__isnull=True,
    )
    is_workspace_admin = WorkspaceMember.objects.filter(
        member=user, workspace_id=workspace_id, role=ROLE.ADMIN.value, is_active=True
    ).exists()
    if not is_workspace_admin:
        memberships = memberships.filter(role=ROLE.ADMIN.value)
    return set(memberships.values_list("project_id", flat=True))


def manageable_project_ids(user, project, action):
    """The projects the user administers where Settings → Roles & access also lets them change the intake form
    ("create" to add a client, "delete" to remove one) — the same rule as on each project's own settings page."""
    slug = project.workspace.slug
    return {
        project_id
        for project_id in admin_project_ids(user, project.workspace_id)
        if not denies(user, slug, project_id, "project_settings", action)
    }


def visible_project_ids(user, workspace_id):
    """The projects of the workspace the user can see: all for a workspace admin, else the ones they are in."""
    if WorkspaceMember.objects.filter(
        member=user, workspace_id=workspace_id, role=ROLE.ADMIN.value, is_active=True
    ).exists():
        return set(
            Project.objects.filter(workspace_id=workspace_id, archived_at__isnull=True).values_list("id", flat=True)
        )
    return set(
        ProjectMember.objects.filter(member=user, workspace_id=workspace_id, is_active=True).values_list(
            "project_id", flat=True
        )
    )


class IntakeFormEndpoint(BaseAPIView):
    """The request form of the project's Intake: its link (on/off), and which fields it shows. Members read it (their
    own Intake dialog follows the fields), clients get just its link; project admins change it."""

    @allow_permission([ROLE.ADMIN, ROLE.MEMBER, ROLE.GUEST])
    def get(self, request, slug, project_id):
        project = Project.objects.get(pk=project_id, workspace__slug=slug)
        if is_project_client(request.user, slug, project_id):
            # a client only needs the link (they send requests there, logged in as they are here) — while it is open
            is_open = Project.objects.filter(open_form_filter(), pk=project.pk).exists()
            form = get_form(project) if is_open else None
            return Response(
                {"is_enabled": is_open, "url": form_url(request, form) if form else None}, status=status.HTTP_200_OK
            )
        return Response(_form_data(request, get_form(project)), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN])
    def patch(self, request, slug, project_id):
        project = Project.objects.get(pk=project_id, workspace__slug=slug)
        form = get_form(project)
        if "is_enabled" in request.data:
            is_enabled = bool(request.data.get("is_enabled"))
            if is_enabled and not project.intake_view:
                return Response({"error": "Turn on Intake for this project first."}, status=status.HTTP_400_BAD_REQUEST)
            form.is_enabled = is_enabled
        if "fields" in request.data:
            try:
                save_form_fields(form, request.data.get("fields"))
            except IntakeFormError as error:
                return Response({"error": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        if "notify_member_ids" in request.data:
            ids = request.data.get("notify_member_ids")
            if not isinstance(ids, list):
                return Response({"error": "Choose the members to email."}, status=status.HTTP_400_BAD_REQUEST)
            members = _member_ids(project_id)
            if any(str(member_id) not in members for member_id in ids):
                return Response(
                    {"error": "Only members of this project can be emailed about requests."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            form.notify_member_ids = sorted({str(member_id) for member_id in ids})
        form.save()
        return Response(_form_data(request, form), status=status.HTTP_200_OK)


class IntakeFormResetLinkEndpoint(BaseAPIView):
    """A new link for the form; the old one stops working. Invited clients get the new link when invited again."""

    @allow_permission([ROLE.ADMIN])
    def post(self, request, slug, project_id):
        project = Project.objects.get(pk=project_id, workspace__slug=slug)
        form = get_form(project)
        form.anchor = get_form_anchor()
        form.save(update_fields=["anchor", "updated_at"])
        return Response(_form_data(request, form), status=status.HTTP_200_OK)


class IntakeFormInviteEndpoint(BaseAPIView):
    """The clients invited to the project's request form. Inviting emails them the link; they log in there with that
    email to send requests and follow them. Inviting someone already invited sends the email again."""

    @allow_permission([ROLE.ADMIN])
    def get(self, request, slug, project_id):
        return Response(_invites_data(project_id, request.user), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN])
    def post(self, request, slug, project_id):
        project = Project.objects.get(pk=project_id, workspace__slug=slug)
        emails = request.data.get("emails")
        if not isinstance(emails, list) or not emails:
            return Response({"error": "Enter at least one email address."}, status=status.HTTP_400_BAD_REQUEST)
        if len(emails) > MAX_INVITES_PER_REQUEST:
            return Response(
                {"error": f"Invite at most {MAX_INVITES_PER_REQUEST} people at a time."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        cleaned = []
        for raw in emails:
            email = str(raw or "").strip().lower()
            try:
                validate_email(email)
            except ValidationError:
                return Response({"error": f"{raw} is not a valid email address."}, status=status.HTTP_400_BAD_REQUEST)
            if email not in cleaned:
                cleaned.append(email)
        if not project.intake_view:
            return Response({"error": "Turn on Intake for this project first."}, status=status.HTTP_400_BAD_REQUEST)

        # off: the clients are added without an email — the admin shares the link with them another way
        send_email = request.data.get("send_email", True) is not False

        form = get_form(project)
        url = form_url(request, form)
        sent_at = timezone.now() if send_email else None
        for email in cleaned:
            invite = IntakeFormInvite.objects.filter(project=project, email__iexact=email).first()
            if not invite:
                IntakeFormInvite.objects.create(project=project, email=email, last_sent_at=sent_at)
            elif send_email:
                invite.last_sent_at = sent_at
                invite.save(update_fields=["last_sent_at", "updated_at"])
            if send_email:
                intake_form_invitation.delay(email, str(project.id), url, str(request.user.id))
        return Response(_invites_data(project_id, request.user), status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN])
    def delete(self, request, slug, project_id, pk):
        invite = IntakeFormInvite.objects.filter(project_id=project_id, pk=pk).first()
        if invite:
            invite.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class IntakeFormClientProjectsEndpoint(BaseAPIView):
    """The projects an admin can add a client to (the ones they administer), for "Add project" on an invited client."""

    @allow_permission([ROLE.ADMIN])
    def get(self, request, slug, project_id):
        project = Project.objects.select_related("workspace").get(pk=project_id, workspace__slug=slug)
        ids = manageable_project_ids(request.user, project, "create")
        open_ids = set(Project.objects.filter(open_form_filter(), pk__in=ids).values_list("id", flat=True))
        projects = Project.objects.filter(pk__in=ids).order_by("name")
        return Response(
            [
                {
                    "id": str(item.id),
                    "name": item.name,
                    "identifier": item.identifier,
                    "intake_enabled": item.intake_view,
                    "is_open": item.id in open_ids,
                }
                for item in projects
            ],
            status=status.HTTP_200_OK,
        )


class IntakeFormInviteProjectEndpoint(BaseAPIView):
    """Add another project to an invited client, or take one away. The client keeps using the same request link and
    picks the project on the form; each project's requests land in that project's Intake."""

    def _invite(self, slug, project_id, pk):
        return IntakeFormInvite.objects.filter(pk=pk, project_id=project_id, workspace__slug=slug).first()

    def _target(self, request, invite, target_id, action):
        """(project, error response) — the project to add/remove, which the admin must administer (and be allowed to
        change the intake form of, under Settings → Roles & access)."""
        target = (
            Project.objects.filter(pk=target_id, workspace_id=invite.workspace_id, archived_at__isnull=True)
            .select_related("workspace")
            .first()
        )
        if not target:
            return None, Response({"error": "Project not found."}, status=status.HTTP_404_NOT_FOUND)
        if target.id not in manageable_project_ids(request.user, target, action):
            return None, Response(
                {"error": f"Only an admin of {target.name} can add or remove its clients."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return target, None

    @allow_permission([ROLE.ADMIN])
    def post(self, request, slug, project_id, pk):
        invite = self._invite(slug, project_id, pk)
        if not invite:
            return Response({"error": "Invited client not found."}, status=status.HTTP_404_NOT_FOUND)
        target, error = self._target(request, invite, request.data.get("project_id"), "create")
        if error:
            return error
        if not target.intake_view:
            return Response(
                {"error": f"Turn on Intake in {target.name} first (its Project settings → Intake)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        email = invite.email.lower()
        send_email = request.data.get("send_email", True) is not False
        sent_at = timezone.now() if send_email else None
        target_invite = IntakeFormInvite.objects.filter(project=target, email__iexact=email).first()
        if not target_invite:
            target_invite = IntakeFormInvite.objects.create(project=target, email=email, last_sent_at=sent_at)
        elif send_email:
            target_invite.last_sent_at = sent_at
            target_invite.save(update_fields=["last_sent_at", "updated_at"])
        # the project must take requests for the client to pick it on the form
        target_form = get_form(target)
        link_turned_on = not target_form.is_enabled
        if link_turned_on:
            target_form.is_enabled = True
            target_form.save(update_fields=["is_enabled", "updated_at"])
        if send_email:
            # the link they already use (this project's) while it is open — any of their projects' links shows all of
            # them; with this one off, the added project's own link
            current_is_open = Project.objects.filter(open_form_filter(), pk=invite.project_id).exists()
            link_form = get_form(invite.project) if current_is_open else target_form
            # ?project=: the link opens on the added project
            link = f"{form_url(request, link_form)}?project={target.id}"
            intake_form_invitation.delay(email, str(target.id), link, str(request.user.id))
        return Response(
            {"invites": _invites_data(project_id, request.user), "link_turned_on": link_turned_on},
            status=status.HTTP_200_OK,
        )

    @allow_permission([ROLE.ADMIN])
    def delete(self, request, slug, project_id, pk, target_project_id):
        invite = self._invite(slug, project_id, pk)
        if not invite:
            return Response({"error": "Invited client not found."}, status=status.HTTP_404_NOT_FOUND)
        if str(target_project_id) == str(project_id):
            return Response(
                {"error": "Use Remove to take the client off this project."}, status=status.HTTP_400_BAD_REQUEST
            )
        target, error = self._target(request, invite, target_project_id, "delete")
        if error:
            return error
        IntakeFormInvite.objects.filter(project=target, email__iexact=invite.email).delete()
        return Response({"invites": _invites_data(project_id, request.user)}, status=status.HTTP_200_OK)
