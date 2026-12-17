"""Opt-in pytest helpers. No patch is installed just by importing the module."""

import ipaddress
import socket


def _local(host):
    if host is None:
        return True  # getaddrinfo's unspecified local address
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def offline(monkeypatch):
    """Use as an autouse pytest fixture to catch an unmocked downloader.

    Leave loopback servers and Unix sockets alone. Record the attempt as well
    as raising, since a downloader may catch exceptions or run in a worker.
    """
    blocked = []

    def check(host):
        if not _local(host):
            message = f"Unexpected network call to {host!r}. Fake the transport in this test."
            blocked.append(message)
            raise AssertionError(message)

    def resolver(original):
        def resolve(host, *args, **kwargs):
            check(host)
            return original(host, *args, **kwargs)

        return resolve

    def connector(original):
        def connect(sock, address):
            if isinstance(address, tuple):
                check(address[0])
            return original(sock, address)

        return connect

    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, resolver(getattr(socket, name)))
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, connector(getattr(socket.socket, name)))

    yield
    if blocked:
        raise AssertionError(blocked[0])
