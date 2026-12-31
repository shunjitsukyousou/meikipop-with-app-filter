import threading

import pytest

from meikipop.config.config import config
from meikipop.utils import texthooker


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(texthooker.webbrowser, 'open', lambda url: urls.append(url) or True)
    return urls


def run():
    texthooker.open_texthooker_page()
    for thread in threading.enumerate():
        if thread.name == "Texthooker":
            thread.join(5)


def test_opens_the_page_by_default(opened):
    run()
    assert opened == ['https://anacreondjt.gitlab.io/texthooker.html']


@pytest.mark.parametrize('key, value', [
    ('open_texthooker', False), ('texthooker_url', ''), ('texthooker_url', 'file:///C:/x.exe')])
def test_stays_closed(opened, monkeypatch, key, value):
    monkeypatch.setattr(config, key, value)
    run()
    assert opened == []


def test_a_broken_browser_does_not_raise(monkeypatch):
    def fail(url):
        raise OSError("no browser")
    monkeypatch.setattr(texthooker.webbrowser, 'open', fail)
    texthooker._open('https://example.com')
