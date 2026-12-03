# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""
A signed-in session is renewed while it is used (at most once per SESSION_REFRESH_INTERVAL), so active users are not
logged out SESSION_COOKIE_AGE after they signed in; an idle session still expires.
"""

from datetime import timedelta

import pytest
from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory, override_settings
from django.utils import timezone

from plane.authentication.middleware.session import REFRESHED_AT_KEY, SessionMiddleware
from plane.db.models.session import Session, SessionStore


def _signed_in_session(user, **extra):
    store = SessionStore()
    store["_auth_user_id"] = str(user.id)
    for key, value in extra.items():
        store[key] = value
    store.create()
    # as if it was created days ago: 2 days of its 7 left
    Session.objects.filter(pk=store.session_key).update(expire_date=timezone.now() + timedelta(days=2))
    return store.session_key


def _run(session_key, path="/api/users/me/", status=200, cookie_name=None):
    middleware = SessionMiddleware(lambda request: HttpResponse(status=status))
    request = RequestFactory().get(path)
    if session_key:
        request.COOKIES[cookie_name or settings.SESSION_COOKIE_NAME] = session_key
    middleware.process_request(request)
    response = middleware.process_response(request, HttpResponse(status=status))
    return request, response


def _expire_date(session_key):
    return Session.objects.get(pk=session_key).expire_date


@pytest.mark.unit
@pytest.mark.django_db
class TestSessionRefresh:
    def test_active_session_is_renewed_and_cookie_resent(self, create_user):
        key = _signed_in_session(create_user)

        _, response = _run(key)

        assert _expire_date(key) > timezone.now() + timedelta(days=6)
        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        assert cookie.value == key
        assert int(cookie["max-age"]) == settings.SESSION_COOKIE_AGE

    def test_not_renewed_again_within_the_interval(self, create_user):
        key = _signed_in_session(create_user, **{REFRESHED_AT_KEY: int(timezone.now().timestamp()) - 60})

        _, response = _run(key)

        assert _expire_date(key) < timezone.now() + timedelta(days=3)
        assert settings.SESSION_COOKIE_NAME not in response.cookies

    def test_renewed_once_the_interval_has_passed(self, create_user):
        stale = int(timezone.now().timestamp()) - settings.SESSION_REFRESH_INTERVAL - 1
        key = _signed_in_session(create_user, **{REFRESHED_AT_KEY: stale})

        _, response = _run(key)

        assert _expire_date(key) > timezone.now() + timedelta(days=6)
        assert settings.SESSION_COOKIE_NAME in response.cookies

    def test_error_response_does_not_renew(self, create_user):
        key = _signed_in_session(create_user)

        _, response = _run(key, status=403)

        assert _expire_date(key) < timezone.now() + timedelta(days=3)
        assert settings.SESSION_COOKIE_NAME not in response.cookies

    def test_signed_out_session_is_not_renewed(self, create_user):
        store = SessionStore()
        store["some_key"] = "value"
        store.create()
        Session.objects.filter(pk=store.session_key).update(expire_date=timezone.now() + timedelta(days=2))

        _run(store.session_key)

        assert _expire_date(store.session_key) < timezone.now() + timedelta(days=3)

    def test_expired_session_stays_expired(self, create_user):
        key = _signed_in_session(create_user)
        Session.objects.filter(pk=key).update(expire_date=timezone.now() - timedelta(minutes=1))

        request, _ = _run(key)

        assert request.session.get("_auth_user_id") is None
        assert _expire_date(key) < timezone.now()

    def test_admin_session_keeps_its_fixed_lifetime(self, create_user):
        key = _signed_in_session(create_user)

        _, response = _run(key, path="/api/instances/admins/me/", cookie_name=settings.ADMIN_SESSION_COOKIE_NAME)

        assert _expire_date(key) < timezone.now() + timedelta(days=3)
        assert settings.ADMIN_SESSION_COOKIE_NAME not in response.cookies

    @override_settings(SESSION_REFRESH_INTERVAL=0)
    def test_renewing_can_be_turned_off(self, create_user):
        key = _signed_in_session(create_user)

        _run(key)

        assert _expire_date(key) < timezone.now() + timedelta(days=3)
