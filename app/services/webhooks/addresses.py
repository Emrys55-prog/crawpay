"""Which addresses a webhook may be sent to.

The merchant chooses the URL, so without these checks our server could be aimed at itself, at the private
network or at a cloud platform's internal services. The check runs when the URL is saved AND on every attempt,
and the sender connects to the address that was checked, never to a second lookup of the name.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as LookupTimeout
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.core.config import Settings

MAX_URL = 500
LOOKUP_SECONDS = 5
# Python calls these "global"; they are not safe destinations.
_REFUSED_V4 = tuple(ipaddress.ip_network(n) for n in ("168.63.129.16/32", "192.88.99.0/24"))
_REFUSED_V6 = tuple(ipaddress.ip_network(n) for n in ("2002::/16", "2001::/32"))
_GLOBAL_V6 = ipaddress.ip_network("2000::/3")  # anything outside this (NAT64, mapped, local) is refused
_LABEL = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")
_lookups = ThreadPoolExecutor(max_workers=8, thread_name_prefix="webhook-dns")


class AddressError(ValueError):
    """`category` is what the merchant is shown."""

    def __init__(self, message: str, category: str = "address_not_allowed") -> None:
        super().__init__(message)
        self.category = category


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    path: str
    loopback: bool = False


def parse(url: str, settings: Settings) -> Target:
    """Checks the text of the URL only. No network."""
    if not url or len(url) > MAX_URL or any(not "!" <= ch <= "~" for ch in url) or "\\" in url:
        raise AddressError("Enter a web address of at most 500 characters without spaces.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise AddressError("That is not a valid web address.") from None
    host = (parts.hostname or "").lower()
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise AddressError("The address cannot contain a username or password.")
    if "#" in url:
        raise AddressError("The address cannot contain '#'.")
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")

    if (settings.webhook_allow_loopback and parts.scheme == "http" and host == "127.0.0.1" and port):
        return Target("http", host, port, path, loopback=True)
    if parts.scheme != "https":
        raise AddressError("The address must start with https://")
    if port not in (None, 443):
        raise AddressError("Only port 443 is allowed.")
    labels = host.split(".")
    # A last label with no letter means an IP address in one of its many spellings.
    if (len(host) > 253 or len(labels) < 2 or not all(_LABEL.fullmatch(x) for x in labels)
            or not any(c.isalpha() for c in labels[-1]) or labels[-1].startswith("0x")):
        raise AddressError("Use a domain name such as shop.example.com, not an IP address.")
    if host in _own_hosts(settings):
        raise AddressError("The address cannot point back to this service.")
    return Target("https", host, 443, path)


def _own_hosts(settings: Settings) -> set[str]:
    urls = (settings.app_url, settings.live_app_url, settings.mpesa_callback_base_url)
    hosts = {(urlsplit(u).hostname or "").lower() for u in urls if u}
    hosts.update(h.split(":")[0].lower() for h in settings.allowed_hosts_list)
    return hosts - {""}


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return False
    if ip.version == 4:
        return not any(ip in n for n in _REFUSED_V4)
    return ip in _GLOBAL_V6 and not any(ip in n for n in _REFUSED_V6)


def _getaddrinfo(host: str, port: int) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def resolve(target: Target, lookup=None) -> list[str]:
    """Every address of the name, IPv4 first. All must be public, or none is used."""
    if target.loopback:
        return ["127.0.0.1"]
    future = _lookups.submit(lookup or _getaddrinfo, target.host, target.port)
    try:
        found = future.result(LOOKUP_SECONDS)
    except (OSError, UnicodeError, LookupTimeout):
        raise AddressError("The name could not be looked up.", "dns_failed") from None
    if not found:
        raise AddressError("The name has no address.", "dns_failed")
    if not all(is_public(a) for a in found):
        raise AddressError("The name points to a private or internal address.")
    return sorted(dict.fromkeys(found), key=lambda a: ":" in a)
