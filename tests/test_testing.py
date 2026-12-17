"""The test guard must catch a missed fake even if the downloader handles the error."""

import socket
from contextlib import contextmanager

import pytest
from fieldkit import testing


@pytest.mark.parametrize("lookup", ["getaddrinfo", "gethostbyname", "gethostbyname_ex"])
def test_no_external_lookup(monkeypatch, lookup):
    def unexpected(*_args, **_kwargs):
        pytest.fail("external host reached the resolver")

    monkeypatch.setattr(socket, lookup, unexpected)
    with pytest.raises(AssertionError, match="images.invalid"):
        with contextmanager(testing.offline)(monkeypatch):
            if lookup == "getaddrinfo":
                socket.getaddrinfo(host="images.invalid", port=443)
            else:
                getattr(socket, lookup)(b"images.invalid")


@pytest.mark.parametrize("method", ["connect", "connect_ex"])
@pytest.mark.parametrize("address", [("192.0.2.1", 443), ("2001:db8::1", 443, 0, 0)])
def test_even_a_swallowed_error_fails_the_test(monkeypatch, method, address):
    def unexpected(*_args):
        pytest.fail("external address reached the socket")

    monkeypatch.setattr(socket.socket, method, unexpected)
    with pytest.raises(AssertionError, match="Unexpected network call"):
        with contextmanager(testing.offline)(monkeypatch), socket.socket() as sock:
            with pytest.raises(AssertionError, match="Unexpected network call"):
                getattr(sock, method)(address)


@pytest.mark.parametrize("host", [None, "localhost", b"127.0.0.1", "127.0.0.2", "::1"])
def test_local_resolution_and_restoration(monkeypatch, host):
    def resolve(name, port):
        return name, port

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    with monkeypatch.context() as patches, contextmanager(testing.offline)(patches):
        assert socket.getaddrinfo(host, 0) == (host, 0)
    assert socket.getaddrinfo is resolve


def test_loopback_and_unix_sockets(monkeypatch):
    addresses = []
    monkeypatch.setattr(socket.socket, "connect", lambda _sock, addr: addresses.append(addr))
    local = [("127.0.0.1", 80), ("::1", 80, 0, 0), "/tmp/local.sock"]
    with contextmanager(testing.offline)(monkeypatch), socket.socket() as sock:
        for address in local:
            sock.connect(address)
    assert addresses == local
