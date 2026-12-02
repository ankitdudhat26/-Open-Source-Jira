# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Microsoft Teams cards for Intake: every new request is posted to the Teams channels and chats set up in the
project's Intake settings, through Teams "Workflows" webhooks.

How a Teams user gets a link: in the channel (or chat) → ⋯ → Workflows → "Send webhook alerts to a channel" (or "…to a
chat") → save → copy the link. The old Office 365 "Incoming Webhook" connectors were switched off by Microsoft in May
2026; their links are refused here with a message saying so.
"""

# Python imports
import re
from urllib.parse import urlparse

# Django imports
from django.db import transaction

# Third party imports
import requests

# Module imports
from plane.utils.url_security import pinned_fetch

# Workflows webhook hosts: e.g. prod-12.westeurope.logic.azure.com, <env>.environment.api.powerplatform.com
TEAMS_HOST_SUFFIXES = (".logic.azure.com", ".powerplatform.com", ".powerautomate.com")
# the retired Office 365 connector webhooks (outlook.office.com/webhook, <tenant>.webhook.office.com)
RETIRED_HOSTS = ("outlook.office.com", "outlook.office365.com", "webhook.office.com")
MAX_URL_LENGTH = 2048
SEND_TIMEOUT = 15
# Teams answers these when it is busy or briefly down: the send is tried again
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}


class TeamsLinkError(ValueError):
    pass


def validate_teams_url(url):
    """The Workflows link, cleaned, or TeamsLinkError with what to do instead."""
    url = str(url or "").strip()
    if not url:
        raise TeamsLinkError("Paste the Teams workflow link.")
    if len(url) > MAX_URL_LENGTH:
        raise TeamsLinkError("This link is too long to be a Teams workflow link.")
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if any(host == retired or host.endswith(f".{retired}") for retired in RETIRED_HOSTS):
        raise TeamsLinkError(
            "This is an old Teams “Incoming Webhook” link. Microsoft switched those off in May 2026. "
            "In the channel, add the workflow “Send webhook alerts to a channel” and paste its link."
        )
    if parsed.scheme != "https" or not host.endswith(TEAMS_HOST_SUFFIXES):
        raise TeamsLinkError(
            "This is not a Teams workflow link. In the channel or chat, open Workflows, add “Send webhook alerts to "
            "a channel” (or “…to a chat”) and copy the link it gives."
        )
    return url


def mask_url(url):
    """Enough of the link to recognise it, never enough to use it (the signature is what lets anyone post)."""
    parsed = urlparse(url or "")
    if not parsed.hostname:
        return ""
    tail = re.sub(r"[^A-Za-z0-9]", "", url)[-4:]
    return f"https://{parsed.hostname}/…{tail}"


def _text(text, **extra):
    return {"type": "TextBlock", "text": text, "wrap": True, **extra}


def intake_card(details, is_test=False):
    """The Adaptive Card (1.2, the version of Microsoft's own Workflows samples) for a request.

    ``details``: key, title, project_name, sender (who sent it), source ("client link" / "added in the app"),
    priority, labels, description, url."""
    facts = [f"**{details['project_name']}**", f"from {details['sender']}"]
    if details.get("source"):
        facts.append(details["source"])
    meta = [f"Priority: {details['priority']}"]
    if details.get("labels"):
        meta.append(details["labels"])
    body = [
        _text(
            "Test message — this channel will get new Intake requests like this one"
            if is_test
            else f"New Intake request · {details['key']}",
            size="Small",
            weight="Bolder",
            color="Accent",
            spacing="None",
        ),
        _text(details["title"], size="Medium", weight="Bolder", spacing="Small"),
        _text(" · ".join(facts), isSubtle=True, spacing="None"),
        _text(" · ".join(meta), isSubtle=True, spacing="None"),
    ]
    if details.get("description"):
        body.append(_text(details["description"], maxLines=4, spacing="Medium"))
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.2",
                    "body": body,
                    "actions": [{"type": "Action.OpenUrl", "title": "Open in HLIS Flow", "url": details["url"]}],
                },
            }
        ],
    }


def post_card(url, payload):
    """POST the card. Returns (ok, retryable, error message). Teams answers 200/202 when the workflow took it."""
    try:
        response = pinned_fetch(
            "POST", url, json=payload, headers={"Content-Type": "application/json"}, timeout=SEND_TIMEOUT
        )
    except ValueError:
        return False, False, "The link points to an address that is not allowed."
    except requests.RequestException as error:
        return False, True, f"Teams could not be reached ({error.__class__.__name__})."
    if response.status_code in (200, 201, 202):
        return True, False, ""
    if response.status_code in (401, 403, 404):
        return (
            False,
            False,
            f"Teams refused the link ({response.status_code}). The workflow may be turned off or deleted — "
            "add it again in Teams and paste the new link.",
        )
    return False, response.status_code in RETRY_STATUSES, f"Teams answered {response.status_code}."


def queue_intake_teams(intake_issue, request):
    """After the request is saved: post it to the project's Teams channels (if any)."""
    from plane.bgtasks.intake_teams_task import send_intake_to_teams
    from plane.db.models import IntakeTeamsChannel
    from plane.utils.host import base_host

    if not IntakeTeamsChannel.objects.filter(project_id=intake_issue.project_id, is_enabled=True).exists():
        return
    app_url = base_host(request=request, is_app=True)
    intake_issue_id = str(intake_issue.id)
    transaction.on_commit(lambda: send_intake_to_teams.delay(intake_issue_id, app_url))
