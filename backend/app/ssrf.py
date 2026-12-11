from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from urllib.parse import urljoin, urlparse

import httpx

from app.errors import StepFailed
from app.settings import Settings

Resolver = Callable[[str, int], list[str]]

_BLOCKED_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.internal",
}
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain")
_ALLOWED_PORTS = {80, 443}
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_ALLOWED_TYPES = {
    "application/json",
    "application/xml",
    "application/xhtml+xml",
}


class UnsafeURL(StepFailed):
    def __init__(self, message: str) -> None:
        super().__init__(message, transient=False)


def _mapped(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    ip = _mapped(ip)
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT:
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _default_resolve(host: str, port: int) -> list[str]:
    found: list[str] = []
    for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        found.append(str(info[4][0]))
    return found


def validate_url(url: str, *, resolve: Resolver | None = None) -> str:
    """Accept only http(s) URLs whose host resolves to public addresses."""
    if not isinstance(url, str):
        raise UnsafeURL("URL must be a string")
    candidate = url.strip()
    if not candidate:
        raise UnsafeURL("URL is empty")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
        raise UnsafeURL("URL contains control characters")
    if "\\" in candidate or "@" in candidate:
        raise UnsafeURL("URL is not allowed")
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeURL("Only http and https URLs are allowed")
    if parsed.username or parsed.password:
        raise UnsafeURL("URLs with credentials are blocked")
    host = parsed.hostname
    if not host:
        raise UnsafeURL("URL is missing a host")
    host_l = host.lower().rstrip(".")
    if host_l in _BLOCKED_HOSTS or any(host_l.endswith(suffix) for suffix in _BLOCKED_SUFFIXES):
        raise UnsafeURL("Host is blocked")
    if host_l.isdigit() or re.fullmatch(r"0x[0-9a-f]+", host_l):
        raise UnsafeURL("Numeric hosts are blocked")
    try:
        literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(host_l)
    except ValueError:
        literal = None
    if literal is None and re.fullmatch(r"[0-9.]+", host_l):
        raise UnsafeURL("Numeric hosts are blocked")
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    if port not in _ALLOWED_PORTS:
        raise UnsafeURL("Only ports 80 and 443 are allowed")
    if literal is not None:
        if _blocked_ip(literal):
            raise UnsafeURL("Address is not public")
        return candidate
    resolver = resolve or _default_resolve
    try:
        addresses = resolver(host_l, port)
    except OSError as exc:
        raise UnsafeURL("Host did not resolve") from exc
    if not addresses:
        raise UnsafeURL("Host did not resolve")
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise UnsafeURL("Resolver returned a bad address") from exc
        if _blocked_ip(ip):
            raise UnsafeURL("Host resolves to a non-public address")
    return candidate


def safe_get(
    url: str,
    settings: Settings,
    *,
    resolve: Resolver | None = None,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Fetch a URL with redirects re-checked, a size cap, and a short timeout."""
    current = validate_url(url, resolve=resolve)
    timeout = httpx.Timeout(settings.fetch_timeout_seconds, connect=min(3.0, settings.fetch_timeout_seconds))
    headers = {"User-Agent": "CrashproofResearch/1.0", "Accept": "text/html,text/plain,application/json"}
    client_kwargs: dict = {
        "timeout": timeout,
        "follow_redirects": False,
        "headers": headers,
    }
    if transport is not None:
        client_kwargs["transport"] = transport
    with httpx.Client(**client_kwargs) as client:
        for _ in range(3):
            try:
                with client.stream("GET", current) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise StepFailed("Redirect missing location", transient=True)
                        current = validate_url(urljoin(current, location), resolve=resolve)
                        continue
                    if response.status_code >= 400:
                        raise StepFailed(f"Fetch returned {response.status_code}", transient=True)
                    ctype = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if ctype and not (ctype.startswith("text/") or ctype in _ALLOWED_TYPES):
                        raise StepFailed("Unsupported content type", transient=False)
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():
                        total += len(chunk)
                        if total > settings.max_fetch_bytes:
                            raise StepFailed("Response exceeds size limit", transient=False)
                        chunks.append(chunk)
                    return b"".join(chunks).decode("utf-8", errors="replace")
            except UnsafeURL:
                raise
            except StepFailed:
                raise
            except httpx.HTTPError as exc:
                raise StepFailed("Fetch failed", transient=True) from exc
        raise StepFailed("Too many redirects", transient=False)
