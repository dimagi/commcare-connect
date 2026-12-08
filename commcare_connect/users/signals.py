"""Security events for signing in and out and for changes to an account's credentials (utils.security_log)."""

import logging
import re

from allauth.account import signals as account_signals
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver
from oauth2_provider.signals import app_authorized

from commcare_connect.utils.security_log import (
    EMAIL_CHANGED,
    LOGIN_FAILED,
    LOGIN_SUCCEEDED,
    LOGOUT,
    OAUTH_TOKEN_ISSUED,
    PASSWORD_CHANGED,
    PASSWORD_RESET,
    log_security_event,
)


@receiver(user_login_failed)
def log_login_failed(sender, credentials, **kwargs):
    """A username or email and password were refused: the login page, the admin login or the OAuth password
    grant. An email address or phone number is never logged: for an email, or for digits that are an account's
    username, the event names the account."""
    login = credentials.get("email") or credentials.get("username") or ""
    if "@" in login:
        log_security_event(LOGIN_FAILED, user_id=_user_id_for_email(login), method="email")
    elif len(login) <= _LONGEST_PHONE_NUMBER and _PHONE_NUMBER.fullmatch(login):
        # A username may be all digits too. If it is an account's, name the account; the value is not logged.
        user_id = get_user_model().objects.filter(username=login).values_list("pk", flat=True).first()
        log_security_event(LOGIN_FAILED, user_id=user_id, method="phone" if user_id is None else "username")
    else:
        log_security_event(LOGIN_FAILED, username=login, method="username")


@receiver(user_logged_in)
def log_login_succeeded(sender, user, **kwargs):
    """A session was started: by password, or through CommCare HQ. API calls do not start one."""
    log_security_event(LOGIN_SUCCEEDED, logging.INFO, user_id=user.pk)


@receiver(user_logged_out)
def log_logout(sender, user, **kwargs):
    if user is not None:
        log_security_event(LOGOUT, logging.INFO, user_id=user.pk)


@receiver(app_authorized)
def log_oauth_token_issued(sender, token, **kwargs):
    """An OAuth access token was issued. `user_id` is missing for one issued to the application itself, and
    `client_id` for a token with no application (the model allows it)."""
    client_id = token.application.client_id if token.application is not None else None
    log_security_event(OAUTH_TOKEN_ISSUED, logging.INFO, user_id=token.user_id, client_id=client_id)


@receiver(account_signals.password_changed)
@receiver(account_signals.password_set)
def log_password_changed(sender, user, **kwargs):
    log_security_event(PASSWORD_CHANGED, logging.INFO, user_id=user.pk)


@receiver(account_signals.password_reset)
def log_password_reset(sender, user, **kwargs):
    """The password was replaced through the emailed reset link, so without knowing the old one."""
    log_security_event(PASSWORD_RESET, logging.INFO, user_id=user.pk)


@receiver(account_signals.email_changed)
@receiver(account_signals.email_added)
@receiver(account_signals.email_removed)
def log_email_changed(sender, user, signal, **kwargs):
    log_security_event(EMAIL_CHANGED, logging.INFO, user_id=user.pk, change=_EMAIL_CHANGES[signal])


_EMAIL_CHANGES = {
    account_signals.email_changed: "changed",
    account_signals.email_added: "added",
    account_signals.email_removed: "removed",
}


# What someone types when they take the login field for a phone number field, with or without an extension
# ("x9", "ext. 9"). No username looks like this. Only short values are matched, and no two parts of the pattern
# can take the same characters, so a long crafted login cannot make the match slow.
_PHONE_NUMBER = re.compile(r"\+?[\d\s().\-]{7,}(?:(?:x|ext\.?)\s?\d+)?", re.IGNORECASE)
_LONGEST_PHONE_NUMBER = 32


def _user_id_for_email(email):
    """The account that signs in with `email`, the way allauth finds it: any address on the account, not
    only the primary one that `User.email` holds, and the account that verified it before one that did not."""
    addresses = EmailAddress.objects.filter(email__iexact=email).order_by("-verified", "pk")
    user_id = addresses.values_list("user_id", flat=True).first()
    if user_id is not None:
        return user_id
    return get_user_model().objects.filter(email__iexact=email).values_list("pk", flat=True).first()
