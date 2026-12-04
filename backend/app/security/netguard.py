"""Server-side request guard (SSRF). Connects to the address that was checked, so DNS cannot be swapped."""

import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.errors import Invalid

_TRANSLATED = [ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("2002::/16")]


def _public_address(host: str, port: int) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise Invalid(f"Cannot resolve {host}") from None
    addresses = {info[4][0].split("%")[0] for info in infos}
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        translated = ip.version == 6 and any(ip in net for net in _TRANSLATED)
        if not ip.is_global or ip.is_multicast or translated:
            raise Invalid(f"{host} resolves to a private address and is blocked")
    return sorted(addresses, key=lambda a: ":" in a)[0]


def guarded_get(url: str, *, max_bytes: int = 2_000_000, timeout: float = 15, max_redirects: int = 4) -> tuple[str, str, bytes]:
    """GET a public URL. Returns (final_url, content_type, body)."""
    for _ in range(max_redirects + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
            raise Invalid("Only plain http and https addresses are allowed")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if port not in (80, 443):
            raise Invalid("Only ports 80 and 443 are allowed")
        address = _public_address(parts.hostname, port)
        netloc = f"[{address}]:{port}" if ":" in address else f"{address}:{port}"
        target = parts._replace(netloc=netloc, fragment="").geturl()
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
            request = client.build_request(
                "GET", target,
                headers={"Host": parts.netloc, "User-Agent": "Mozilla/5.0 (compatible; research-fetch)", "Accept": "text/html,text/plain"},
                extensions={"sni_hostname": parts.hostname},
            )
            response = client.send(request, stream=True)
            try:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                response.raise_for_status()
                body = b""
                for block in response.iter_bytes():
                    body += block
                    if len(body) > max_bytes:
                        break
                return url, response.headers.get("content-type", ""), body[:max_bytes]
            finally:
                response.close()
    raise Invalid("Too many redirects")
