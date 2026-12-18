"""Where a Magento store may be reached (Phase 9, task 9.2; D-085; docs/PHASE9_DESIGN.md sections 7 and 9).

Unlike Shopify (a fixed `*.myshopify.com` pattern) and BigCommerce (a fixed API host), a Magento store lives at an address the
merchant types. Our server will call that address, so it is a server-side request forgery risk: a hostile or careless value could
point us at something inside our own network (a database, the cloud metadata service, another container).

Rules, all enforced here and again by a database check:
  * a plain host name only: letters, digits and hyphens in dot-separated labels, a final label that is letters (so never an IP
    address, never a port, path, user name or query), and none of the names that only exist inside a network;
  * https only, always port 443;
  * the name is resolved by us immediately before EVERY request, every answer must be a public address, and the request is then
    sent to THAT address (the name only goes in the Host header and the TLS name check). There is no gap in which the name can
    be switched to an internal address after the check ("DNS rebinding");
  * redirects are never followed (see the client).
"""

import ipaddress
import re
import socket
from collections.abc import Callable

from app.commerce.adapter import StoreUnavailableError
from app.models import MAGENTO_HOST_PATTERN  # the same pattern the database checks

_HOST = re.compile(MAGENTO_HOST_PATTERN)
_INTERNAL_SUFFIXES = ("localhost", "local", "internal", "lan", "home", "corp", "intranet", "arpa", "localdomain", "invalid")
_NEVER_PUBLIC = tuple(ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "::/8", "100::/64"))

Resolver = Callable[[str], list[str]]


def is_valid_magento_host(value: str) -> bool:
    if not value.isascii() or not value.isprintable() or any(c.isspace() for c in value):  # `$` would let a trailing newline through
        return False
    return len(value) <= 253 and _HOST.fullmatch(value) is not None and value.rsplit(".", 1)[-1] not in _INTERNAL_SUFFIXES


def is_public_address(text: str) -> bool:
    """True only for an address on the public internet. Private, loopback, link-local (cloud metadata), shared (100.64/10),
    multicast, reserved and address-translation ranges are all refused, and an IPv4 address wrapped in IPv6 is judged as IPv4."""
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv6Address) and any(ip in net for net in _NEVER_PUBLIC):
        return False
    return ip.is_global and not ip.is_multicast


def system_resolver(host: str) -> list[str]:
    try:
        found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise StoreUnavailableError("The store's address could not be found.") from exc
    return [item[4][0] for item in found]


def pinned_address(host: str, resolver: Resolver = system_resolver) -> str:
    """The one public address to connect to. If ANY answer is not public the store is refused outright."""
    answers = resolver(host)
    if not answers or not all(is_public_address(a) for a in answers):
        raise StoreUnavailableError("The store's address is not allowed.")
    ipv4 = [a for a in answers if ":" not in a]
    return (ipv4 or answers)[0]
