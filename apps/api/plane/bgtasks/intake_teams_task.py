# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import logging
import re

# Third party imports
from celery import shared_task

# Django imports
from django.db.models import F
from django.utils import timezone

# Module imports
from plane.db.models import IntakeIssue, IntakeTeamsChannel
from plane.license.utils.encryption import decrypt_data
from plane.utils.email import generate_plain_text_from_html
from plane.utils.exception_logger import log_exception
from plane.utils.teams import intake_card, post_card

logger = logging.getLogger("plane.worker")

PRIORITY_LABELS = {"urgent": "Urgent", "high": "High", "medium": "Medium", "low": "Low", "none": "None"}
# a busy Teams is tried again after 30 s, 2 min and 8 min
RETRY_DELAYS = (30, 120, 480)


def _name(user):
    if user is None:
        return ""
    full = f"{user.first_name or ''} {user.last_name or ''}".strip()
    return full or user.display_name or user.email


def request_details(intake_issue, app_url):
    """What the card shows about a request."""
    issue, project = intake_issue.issue, intake_issue.project
    creator = intake_issue.created_by
    # a request sent on the client link carries the client's email
    from_client = bool(intake_issue.source_email)
    description = re.sub(r"\s+", " ", generate_plain_text_from_html(issue.description_html or "")).strip()
    return {
        "key": f"{project.identifier}-{issue.sequence_id}",
        "title": issue.name,
        "project_name": project.name,
        "sender": _name(creator) or intake_issue.source_email or "someone",
        "source": "via the client request link" if from_client else "added in HLIS Flow",
        "priority": PRIORITY_LABELS.get(issue.priority or "none", "None"),
        "labels": ", ".join(
            issue.labels.filter(label_issue__deleted_at__isnull=True).order_by("name").values_list("name", flat=True)
        ),
        "description": description[:300] + ("…" if len(description) > 300 else ""),
        "url": (
            f"{app_url.rstrip('/')}/{project.workspace.slug}/projects/{project.id}/intake"
            f"?currentTab=open&inboxIssueId={issue.id}"
        ),
    }


def record(channel_id, ok, error=""):
    """Keep the outcome on the channel, for the settings page."""
    update = {"last_sent_at": timezone.now(), "last_status": "sent" if ok else "failed", "last_error": error[:1000]}
    update["failure_count"] = 0 if ok else F("failure_count") + 1
    IntakeTeamsChannel.objects.filter(pk=channel_id).update(**update)


@shared_task
def send_intake_to_teams(intake_issue_id, app_url):
    """A new Intake request: one card to each Teams channel of the project that is switched on."""
    try:
        intake_issue = (
            IntakeIssue.objects.select_related("issue", "project", "project__workspace", "created_by")
            .filter(pk=intake_issue_id)
            .first()
        )
        if not intake_issue or not intake_issue.issue:
            return
        channel_ids = list(
            IntakeTeamsChannel.objects.filter(project_id=intake_issue.project_id, is_enabled=True).values_list(
                "id", flat=True
            )
        )
        if not channel_ids:
            return
        payload = intake_card(request_details(intake_issue, app_url))
        for channel_id in channel_ids:
            post_to_teams_channel.delay(str(channel_id), payload)
    except Exception as error:
        log_exception(error)


@shared_task(bind=True, max_retries=len(RETRY_DELAYS))
def post_to_teams_channel(self, channel_id, payload):
    """Post one card to one channel; a busy or unreachable Teams is tried again a few times."""
    channel = IntakeTeamsChannel.objects.filter(pk=channel_id, is_enabled=True).first()
    if channel is None:
        return
    url = decrypt_data(channel.webhook_url)
    if not url:
        record(channel_id, False, "The saved link could not be read. Paste the Teams workflow link again.")
        return
    ok, retryable, error = post_card(url, payload)
    if not ok and retryable and self.request.retries < self.max_retries:
        raise self.retry(countdown=RETRY_DELAYS[self.request.retries])
    record(channel_id, ok, error)
    if ok:
        logger.info("Intake request posted to Microsoft Teams.")
