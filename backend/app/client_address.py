"""Who is calling, by network address, without keeping the address (Phase 10, step 3; plan task 10.9).

Per-session limits do not stop a script that simply opens new sessions. A limit per network address does. Two rules keep it honest:

  * The address is read from `X-Forwarded-For` ONLY when the deployment says how many proxies sit in front of it
    (`TRUSTED_PROXY_HOPS`, 0 by default = the header is ignored and the direct peer is used). The Nth address from the RIGHT
    is taken, because the proxies append the address they saw; everything to the left of that is typed by the caller and
    can be anything. Wrong or missing data falls back to the direct peer, never to a value the caller chose.
  * Where the platform's edge writes the visitor's address into a header of its own (`CLIENT_IP_HEADER`, for example
    `cf-connecting-ip`), that is used first: how many proxies sit in between then does not matter.
  * The address is never stored. A keyed hash (HMAC with the session key) is: it can be compared and counted but not turned
    back into an address, and it cannot be brute-forced from the small space of addresses without the key. IPv6 addresses are
    reduced to their /64 network first, because one customer line owns a whole /64.

Honest limits: many people can share one address (an office, a mobile network), so the per-address limits are generous and
the per-session ones stay the main brake; a determined attacker with many addresses is not stopped by this.
"""

import hashlib
import hmac
import ipaddress

from fastapi import Request

from app.config import settings


def _parse(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(text.strip())
    except ValueError:
        return None


_FORWARDING_HEADERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip", "cf-connecting-ip", "cf-ray")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "testserver"}


def is_direct_local_request(request: Request) -> bool:
    """True only for a call made straight to this computer: no tunnel or proxy marks, and a local Host name.

    Used to fence off development-only shortcuts. A tunnel (cloudflared, ngrok) reaches the backend from this computer,
    so the peer address proves nothing; the headers it adds and the public host name do.
    """
    if any(name in request.headers for name in _FORWARDING_HEADERS):
        return False
    host = request.headers.get("host", "").lower()
    host = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    return host in _LOCAL_HOSTS


def client_address(request: Request) -> str | None:
    """The caller's address as text, or None if it cannot be known."""
    if settings.client_ip_header:  # the platform's edge writes this one itself
        address = _parse(request.headers.get(settings.client_ip_header, ""))
        if address is not None:
            return str(address)
    hops = settings.trusted_proxy_hops
    if hops > 0:
        forwarded = [part for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
        if len(forwarded) >= hops:
            address = _parse(forwarded[-hops])
            if address is not None:
                return str(address)
        # A proxy is promised but the header is missing or unusable: do not trust anything the caller sent.
    peer = request.client.host if request.client else None
    address = _parse(peer) if peer else None
    return str(address) if address is not None else None


def _network_key(address: str) -> str:
    parsed = ipaddress.ip_address(address)
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped is not None:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False).network_address)
    return str(parsed)


def hash_address(address: str | None) -> str | None:
    """A keyed, one-way label for an address (None when there is no address or no key to hash with)."""
    secret = settings.session_signing_key
    if not address or secret is None:
        return None
    digest = hmac.new(secret.get_secret_value().encode("utf-8"), b"client-address:" + _network_key(address).encode(), hashlib.sha256)
    return digest.hexdigest()[:32]


def client_hash(request: Request) -> str | None:
    return hash_address(client_address(request))
