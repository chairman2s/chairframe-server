"""A frame finds the server (discovery.py; the app's side is android/test/FinderTest.java)."""

import socket

import pytest

from chairframe import discovery


@pytest.fixture
def responder():
    r = discovery.Responder(8123, listen=("127.0.0.1", 0))
    r.start()
    yield r
    r.stop()


def ask(to, question=b"ChairFrame?", wait=2.0):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(wait)
        s.sendto(question, to)
        try:
            return s.recvfrom(64)[0]
        except TimeoutError:
            return None


def test_it_answers_with_the_port(responder):
    assert ask(responder.address) == b"ChairFrame 8123"
    assert ask(responder.address, b"hello?", wait=0.05) is None
    assert ask(responder.address) == b"ChairFrame 8123"  # still there


def test_only_the_home_network():
    assert discovery.answer(b"ChairFrame?", "192.168.1.30", 8090) == b"ChairFrame 8090"
    assert discovery.answer(b"ChairFrame?", "8.8.8.8", 8090) is None


def test_a_taken_port_is_no_error(responder):
    second = discovery.Responder(8123, listen=responder.address)
    second.start()
    assert second.address is None
    second.stop()
