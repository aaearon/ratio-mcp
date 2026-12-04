"""Tripwires for the no-outbound-host / no-telemetry policy.

Blind spots: hosts assembled at runtime and other transitive dependencies are invisible here.
"""

import ast
import importlib.util
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import aioratio
import aioratio.const as const
import pytest
from aioratio.exceptions import RatioConnectionError

from ratio_mcp.session import ALLOWED_HOSTS, build_session

ROOT = Path(__file__).resolve().parent.parent
LOOPBACK = {"localhost", "127.0.0.1", "0.0.0.0"}
PERMITTED_HOSTS = set(ALLOWED_HOSTS) | LOOPBACK
URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.IGNORECASE)
BANNED_MODULES = ("urllib.request", "http.client", "socket", "requests", "httpx")
BANNED = (
    "sentry",
    "opentelemetry",
    "posthog",
    "segment",
    "analytics",
    "datadog",
    "ddtrace",
    "newrelic",
    "honeybadger",
    "rollbar",
    "bugsnag",
    "mixpanel",
    "amplitude",
    "logfire",
)


def _origin(name: str) -> Path:
    spec = importlib.util.find_spec(name)
    assert spec is not None and spec.origin is not None
    return Path(spec.origin).parent


ARIORATIO_SOURCES = sorted(Path(aioratio.__file__).parent.rglob("*.py"))
SRC_SOURCES = sorted((ROOT / "src").rglob("*.py"))
SCANNED = [
    *SRC_SOURCES,
    *(p for p in (ROOT / "Dockerfile", ROOT / "pyproject.toml") if p.exists()),
]


def _bad_hosts(text: str) -> list[str]:
    """Parsed host of every URL in `text` that is not permitted.

    The `{region}` template in aioratio's Cognito URL is filled with its real region.
    """
    text = text.replace("{region}", const.COGNITO_REGION)
    hosts = (urlsplit(url).hostname or "" for url in URL_RE.findall(text))
    return [h for h in hosts if h.lower() not in PERMITTED_HOSTS]


_PROJECT_URLS_RE = re.compile(r"^\[project\.urls\][^\n]*\n(?:(?!\[)[^\n]*\n?)*", re.MULTILINE)


def _without_project_urls(text: str) -> str:
    """Drop exactly the `[project.urls]` table (packaging metadata, never contacted)."""
    return _PROJECT_URLS_RE.sub("", text)


def _banned(name: str) -> str | None:
    lowered = name.lower()
    return next((b for b in BANNED if b in lowered), None)


def test_only_ratio_hosts_in_sources():
    offenders = [
        f"{p.relative_to(ROOT)}: {h}"
        for p in SCANNED
        for h in _bad_hosts(_without_project_urls(p.read_text()))
    ]
    assert not offenders


def test_only_known_hosts_in_installed_aioratio():
    assert ARIORATIO_SOURCES
    offenders = [f"{p.name}: {h}" for p in ARIORATIO_SOURCES for h in _bad_hosts(p.read_text())]
    assert not offenders


def test_host_scanner_catches_userinfo_trick():
    assert _bad_hosts("https://cognito-idp.eu-west-1.amazonaws.com@evil.com/x") == ["evil.com"]
    assert _bad_hosts("https://cognito-idp.{region}.amazonaws.com/ http://localhost:8000") == []
    assert _bad_hosts("https://example.com/docs") == ["example.com"]


def test_project_urls_exclusion_is_narrow():
    toml = (
        '[project]\nname = "x"\n\n[project.urls]\nHomepage = "https://github.com/o/r"\n'
        'Issues = "https://github.com/o/r/issues"\n\n[tool.x]\nu = "https://evil.com/a"\n'
    )
    assert _bad_hosts(toml) == ["github.com", "github.com", "evil.com"]
    assert _bad_hosts(_without_project_urls(toml)) == ["evil.com"]
    before = '[project]\nhomepage = "https://evil.com/b"\n[project.urls]\nH = "https://a.org/"\n'
    assert _bad_hosts(_without_project_urls(before)) == ["evil.com"]
    assert _bad_hosts(_without_project_urls('url = "https://evil.com/c"')) == ["evil.com"]


def _imported_names(tree: ast.AST) -> list[str]:
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Call):
            func = node.func
            fname = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if fname in {"__import__", "import_module"} and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    names.append(arg.value)
    return names


def test_no_telemetry_imports():
    offenders = []
    for path in [*SRC_SOURCES, *ARIORATIO_SOURCES]:
        for name in _imported_names(ast.parse(path.read_text())):
            if _banned(name):
                offenders.append(f"{path.name}: {name}")
    assert not offenders


def test_no_raw_network_modules_in_src():
    offenders = []
    for path in SRC_SOURCES:
        for name in _imported_names(ast.parse(path.read_text())):
            if any(name == m or name.startswith(m + ".") for m in BANNED_MODULES):
                offenders.append(f"{path.relative_to(ROOT)}: {name}")
    assert not offenders


def test_no_raw_network_modules_in_aioratio():
    offenders = []
    for path in ARIORATIO_SOURCES:
        for name in _imported_names(ast.parse(path.read_text())):
            if any(name == m or name.startswith(m + ".") for m in BANNED_MODULES):
                offenders.append(f"{path.name}: {name}")
    assert not offenders


def test_import_scanner_catches_all_forms():
    code = (
        "import sentry_sdk\nfrom opentelemetry import trace\n__import__('posthog')\n"
        "importlib.import_module('ddtrace')\nimport socket\nfrom http.client import X"
    )
    names = _imported_names(ast.parse(code))
    assert [n for n in names if _banned(n)] == [
        "sentry_sdk",
        "opentelemetry",
        "posthog",
        "ddtrace",
    ]
    assert [n for n in names if n == "socket" or n.startswith("http.client")] == [
        "socket",
        "http.client",
    ]


def test_no_telemetry_dependencies_declared():
    text = (ROOT / "pyproject.toml").read_text()
    deps = re.findall(r'^\s*"([A-Za-z0-9_.\-]+)', text, re.MULTILINE)
    assert [d for d in deps if _banned(d)] == []


def test_ci_has_no_coverage_uploads():
    workflows = ROOT / ".github"
    files = [p for p in workflows.rglob("*") if p.is_file()] if workflows.exists() else []
    for path in files:
        text = path.read_text().lower()
        for word in ("codecov", "linearb", "coveralls", "upload-coverage"):
            assert word not in text, f"{path}: {word}"


def test_default_hosts_are_exactly_the_two_aws_hosts():
    assert set(ALLOWED_HOSTS) == {
        "8q4y72fwo3.execute-api.eu-west-1.amazonaws.com",
        "cognito-idp.eu-west-1.amazonaws.com",
    }
    assert urlsplit(const.API_BASE_URL).scheme == "https"


async def test_default_session_refuses_foreign_host_via_aioratio(monkeypatch):
    """End to end through a real RatioClient with the production allow-list; no DNS/network."""
    import aiohttp
    from aioratio.client import RatioClient
    from aioratio.token_store import MemoryTokenStore, TokenBundle

    from ratio_mcp.session import HostNotAllowed

    connects: list[object] = []
    original = aiohttp.TCPConnector.connect

    async def counting(self, req, traces, timeout):
        connects.append(req.url)
        return await original(self, req, traces, timeout)

    monkeypatch.setattr(aiohttp.TCPConnector, "connect", counting)

    store = MemoryTokenStore()
    await store.save(
        TokenBundle(
            access_token="A", id_token="h.e30.s", refresh_token="R", expires_at=time.time() + 3600
        )
    )
    sess = build_session()
    try:
        client = RatioClient(token_store=store, session=sess, base_url="https://evil.invalid")
        with pytest.raises(RatioConnectionError) as info:
            await client.transport.request("GET", "/x")
    finally:
        await sess.close()
    assert isinstance(info.value.__cause__, HostNotAllowed)
    assert str(info.value) == "outbound host not allowed"
    assert connects == []
