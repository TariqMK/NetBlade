"""Checks that every HTTPS request NetBlade makes trusts certificates through the operating system (truststore),
and that a certificate failure is not blamed on the internet connection."""

import io
import json
import ssl
import urllib.error
import urllib.request

import pytest
import truststore

from netblade.core import oui, rdap, update_check


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def contexts(monkeypatch):
    seen = []

    def fake_urlopen(request, timeout=None, context=None):
        seen.append(context)
        url = request.full_url
        if "ipify" in url:
            return FakeResponse(b"203.0.113.7")
        if "ieee" in url:
            return FakeResponse(
                b"Registry,Assignment,Organization Name,Organization Address\n"
            )
        if "github" in url:
            return FakeResponse(
                json.dumps({"tag_name": "v1.0.0", "html_url": "u", "body": ""}).encode()
            )
        return FakeResponse(b"{}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return seen


def assert_system_trust(contexts):
    assert contexts
    for context in contexts:
        assert isinstance(context, truststore.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname


def test_rdap_uses_system_trust(contexts):
    rdap._get_json("https://rdap.example/ip/192.0.2.1")
    rdap.public_ip()
    assert_system_trust(contexts)


def test_vendor_download_uses_system_trust(contexts, tmp_path):
    oui.download(tmp_path)
    assert_system_trust(contexts)


def test_update_check_uses_system_trust(contexts):
    update_check.check("1.0.0")
    assert_system_trust(contexts)


CERTIFICATE_ERROR = urllib.error.URLError(
    ssl.SSLCertVerificationError(1, "certificate verify failed")
)


@pytest.mark.parametrize(
    ("request_site", "error_type", "host"),
    [
        (
            lambda _folder: rdap._get_json("https://rdap.example/ip/192.0.2.1"),
            rdap.RdapError,
            "rdap.example",
        ),
        (lambda _folder: rdap.public_ip(), rdap.RdapError, "api.ipify.org"),
        (oui.download, oui.OuiError, "standards-oui.ieee.org"),
        (
            lambda _folder: update_check.check("1.0.0"),
            update_check.UpdateError,
            "api.github.com",
        ),
    ],
    ids=["whois", "public-ip", "vendor-list", "update-check"],
)
def test_certificate_failure_has_its_own_message(
    monkeypatch, tmp_path, request_site, error_type, host
):
    def fake_urlopen(request, timeout=None, context=None):
        raise CERTIFICATE_ERROR

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(error_type) as caught:
        request_site(tmp_path)
    message = str(caught.value)
    assert f"Can't check the security certificate of {host}." in message
    assert "date and time" in message
    assert "internet connection" not in message


def test_public_ip_without_a_connection_still_blames_the_connection(monkeypatch):
    def fake_urlopen(request, timeout=None, context=None):
        raise urllib.error.URLError("no route")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(rdap.RdapError, match="Check the internet connection"):
        rdap.public_ip()
