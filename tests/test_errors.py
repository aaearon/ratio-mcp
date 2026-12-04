"""sanitise() must emit fixed messages and never leak exception text."""

import json
import logging
import traceback

import aiohttp
import pytest
from aioratio.exceptions import (
    RatioApiError,
    RatioAuthError,
    RatioBleError,
    RatioConnectionError,
    RatioRateLimitError,
)
from mcp.server.mcpserver.exceptions import ToolError

from ratio_mcp import errors

SECRET = "eyJFAKE.TOKEN.secret-value-123"
BODY = json.dumps(
    {"message": "user tim@example.com not found", "token": SECRET}, separators=(",", ":")
)
URL = "https://evil.example.net/leak?token=" + SECRET


def _api_error(status: int) -> RatioApiError:
    # Built as _transport.py:~111 does.
    return RatioApiError(f"HTTP {status}: {BODY}", status=status)


def _auth_error() -> RatioAuthError:
    # Built as auth.py:~362 does.
    return RatioAuthError(f"invalid JSON from Cognito: {BODY!r}")


def _rate_limit() -> RatioRateLimitError:
    return RatioRateLimitError(f"rate limit exceeded (retry-after={SECRET})", status=429)


def _connection() -> RatioConnectionError:
    return RatioConnectionError(f"Cannot connect to host {URL} {BODY}")


class FakeHostNotAllowed(aiohttp.ClientError):
    """Stand-in for ratio_mcp.session.HostNotAllowed."""


@pytest.mark.parametrize(
    ("exc", "message"),
    [
        (_rate_limit(), "retry later"),
        (_auth_error(), "re-auth needed"),
        (RatioAuthError("authentication rejected after refresh"), "re-auth needed"),
        (_connection(), "unreachable"),
        (aiohttp.ClientConnectionError(URL), "unreachable"),
        (FakeHostNotAllowed(URL), "unreachable"),
        (_api_error(404), "HTTP 404"),
        (_api_error(500), "HTTP 500"),
        (errors.InvalidInput("serial must not be empty"), "serial must not be empty"),
        (ValueError(f"bad value {SECRET}"), "internal error"),
        (RuntimeError(BODY), "internal error"),
        (KeyError(SECRET), "internal error"),
        (RatioBleError(BODY), "internal error"),
    ],
)
def test_mapping(exc, message):
    out = errors.sanitise(exc)
    assert isinstance(out, ToolError)
    assert str(out) == message


def test_rate_limit_checked_before_api_error():
    # RatioRateLimitError subclasses RatioApiError with status 429.
    assert issubclass(RatioRateLimitError, RatioApiError)
    assert str(errors.sanitise(_rate_limit())) == "retry later"


def test_api_error_without_status_does_not_leak():
    out = errors.sanitise(RatioApiError(f"invalid JSON response: {BODY}"))
    assert SECRET not in str(out)
    assert str(out) == "API error"


@pytest.mark.parametrize(
    "exc",
    [
        _api_error(400),
        _auth_error(),
        _rate_limit(),
        _connection(),
        FakeHostNotAllowed(URL),
        RuntimeError(f"{BODY} {URL}"),
    ],
)
def test_no_leak(exc):
    text = str(errors.sanitise(exc))
    for fragment in (SECRET, "tim@example.com", "evil.example.net", "https://", "{", "Cognito"):
        assert fragment not in text


def test_tool_error_passes_through():
    original = ToolError("already safe")
    assert errors.sanitise(original) is original


def test_raise_sanitised_suppresses_context():
    with pytest.raises(ToolError) as info:
        try:
            raise _api_error(502)
        except Exception as exc:
            errors.raise_sanitised(exc)
    assert str(info.value) == "HTTP 502"
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True
    rendered = "".join(traceback.format_exception(info.value))
    assert SECRET not in rendered
    assert "tim@example.com" not in rendered


def test_quiet_logging_sets_aioratio_to_info():
    logger = logging.getLogger("aioratio")
    logger.setLevel(logging.DEBUG)
    errors.quiet_aioratio_logging()
    assert logger.level == logging.INFO
    assert not logger.isEnabledFor(logging.DEBUG)


def test_foreign_value_error_text_is_not_passed_through():
    out = errors.sanitise(ValueError(f"invalid literal: {SECRET}"))
    assert str(out) == "internal error"
    assert SECRET not in str(out)
