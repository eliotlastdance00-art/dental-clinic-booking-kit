"""The public address and what stands in front of the program (#97)."""
import pytest
from aiohttp.test_utils import make_mocked_request

from bot.__main__ import base_url
from bot.web.chat import client_ip


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("DOMAIN", "ADMIN_BASE_URL", "WEB_TRUST_PROXY", "WEB_HOST", "WEB_PORT"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("domain", ["dr-karayeva.example", " dr-karayeva.example ", "localhost"])
def test_a_domain_is_all_that_is_needed_for_https_links(monkeypatch, domain):
    monkeypatch.setenv("DOMAIN", domain)
    monkeypatch.setenv("ADMIN_BASE_URL", "http://127.0.0.1:8080")          # compose.yaml always gives one
    assert base_url() == f"https://{domain.strip()}"


@pytest.mark.parametrize("domain", ["", "  "])
def test_without_a_domain_nothing_changes(monkeypatch, domain):
    monkeypatch.setenv("DOMAIN", domain)
    assert base_url() == "http://127.0.0.1:8080"
    monkeypatch.setenv("ADMIN_BASE_URL", "https://other.example/")
    assert base_url() == "https://other.example"


@pytest.mark.parametrize("domain", ["https://dr.example", "dr.example/", "dr.example:8443", "dr.example www.dr.example", "dr..example",
                                    "-dr.example", "dr_a.example", "диш.example", "dr.example\nx", "203.0.113.9"])
def test_a_domain_that_is_not_just_a_name_is_explained(monkeypatch, domain):
    """Otherwise the certificate fails much later, with a message only a programmer understands."""
    monkeypatch.setenv("DOMAIN", domain)
    with pytest.raises(SystemExit) as stop:
        base_url()
    assert "DOMAIN" in str(stop.value) and "dr-karayeva.example" in str(stop.value)


def visitor(**headers):
    return client_ip(make_mocked_request("GET", "/", headers=headers, transport=_From("10.0.0.7")))


class _From:
    def __init__(self, address): self.address = address
    def get_extra_info(self, name, default=None): return (self.address, 1) if name == "peername" else default


def test_an_address_the_visitor_made_up_is_not_believed(monkeypatch):
    assert visitor(**{"X-Forwarded-For": "1.2.3.4"}) == "10.0.0.7"
    monkeypatch.setenv("WEB_TRUST_PROXY", "1")
    assert visitor(**{"X-Forwarded-For": "1.2.3.4, 203.0.113.9"}) == "203.0.113.9"      # the last one is from our own proxy
