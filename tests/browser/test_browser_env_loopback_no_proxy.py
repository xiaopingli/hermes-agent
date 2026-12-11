"""Loopback CDP dials must never go through a proxy (#110565).

``websockets>=14`` connects with ``proxy=True`` and resolves the proxy via
``urllib.request.getproxies()``, which on macOS reads the *system* proxy even with no
``*_proxy`` env vars. The browser child env therefore carries loopback ``NO_PROXY`` entries
(both casings, operator entries kept), and the in-process CDP dials pass ``proxy=None``
for loopback URLs only.
"""

import urllib.request

import pytest

import browser.session as bs
from agent.proxy_bypass import add_loopback_no_proxy, loopback_connect_kwargs, loopback_request_kwargs


@pytest.fixture
def stub_sanitized_env(monkeypatch):
    """Replace the credential-scrub layer with a fixed dict so the test sees exactly what
    ``build_browser_env`` adds on top."""
    from terminal_backends import local
    holder = {}
    monkeypatch.setattr(local, "hermes_subprocess_env", lambda inherit_credentials=False: dict(holder))
    return holder


@pytest.mark.parametrize("operator_env", [
    {"NO_PROXY": "git.internal, 10.0.0.0/8"},
    {"no_proxy": "git.internal, 10.0.0.0/8"},
    {"NO_PROXY": "git.internal", "no_proxy": "10.0.0.0/8"},
])
def test_browser_env_merges_operator_no_proxy_into_both_casings(stub_sanitized_env, operator_env):
    # Either spelling may carry the operator's list; the child env must not hand urllib/requests a
    # loopback-only `no_proxy` that shadows it (#156568).
    stub_sanitized_env.update(operator_env)
    env = bs.build_browser_env()
    assert env["NO_PROXY"] == "git.internal,10.0.0.0/8,127.0.0.1,localhost,::1"
    assert env["no_proxy"] == "git.internal,10.0.0.0/8,127.0.0.1,localhost,::1"


def test_uppercase_only_operator_no_proxy_bypasses_its_host(monkeypatch):
    for key in ("NO_PROXY", "no_proxy", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(key, raising=False)
    env = add_loopback_no_proxy({"NO_PROXY": "browser,localhost,127.0.0.1", "HTTPS_PROXY": "http://proxy:8888"})
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    # urllib reads the lowercase key when both exist (two-pass, lowercase wins): the operator's
    # CDP host must still bypass the proxy, and hosts it never listed must still use it.
    assert urllib.request.proxy_bypass_environment("browser:3000") is True
    assert urllib.request.proxy_bypass_environment("not-listed.example:443") is False


def test_operator_no_proxy_wildcard_is_left_alone():
    # ``*,127.0.0.1,...`` is no longer the wildcard for urllib/requests: appending would flip a
    # bypass-everything config into proxy-everything-but-loopback.
    assert add_loopback_no_proxy({"NO_PROXY": "*"}) == {"NO_PROXY": "*"}


NO_PROXIES = {"proxies": {"http": None, "https": None}}


@pytest.mark.parametrize("url, expected, http_expected", [
    ("ws://127.0.0.1:9222/devtools/browser/abc", {"proxy": None}, NO_PROXIES),
    ("ws://localhost:9222/devtools/browser/abc", {"proxy": None}, NO_PROXIES),
    ("ws://[::1]:9222/devtools/browser/abc", {"proxy": None}, NO_PROXIES),
    ("http://127.0.0.2:9222", {"proxy": None}, NO_PROXIES),
    ("http://[::ffff:127.0.0.1]:9222", {"proxy": None}, NO_PROXIES),
    ("ws://localhost.evil.com:9222/devtools/browser/abc", {}, {}),
    ("wss://connect.browserbase.com/cdp?apiKey=x", {}, {}),
])
def test_in_process_cdp_dial_disables_proxy_only_for_loopback(url, expected, http_expected):
    assert loopback_connect_kwargs(url) == expected
    assert loopback_request_kwargs(url) == http_expected
