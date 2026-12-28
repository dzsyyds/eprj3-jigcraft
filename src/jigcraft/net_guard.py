"""Outbound HTTP safety guards: scheme/IP validation (SSRF), bounded reads, and safe redirects."""

from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

MAX_JSON_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_MESH_DOWNLOAD_BYTES = 100 * 1024 * 1024
MAX_REDIRECTS = 5

_CHUNK_BYTES = 65536
_SENSITIVE_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie"})
_METADATA_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("fd00:ec2::254/128"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("::/128"),
)
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
_BLOCKED_EXACT_HOSTS = frozenset({"localhost", "metadata.google.internal"})


def _is_always_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_always_blocked_ip(ip.ipv4_mapped)
    return any(ip in net for net in _METADATA_NETWORKS)


def _is_private_or_non_global_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_private_or_non_global_ip(ip.ipv4_mapped)
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _resolve_host_ips(hostname: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        raw_ip = sockaddr[0]
        try:
            ips.append(ipaddress.ip_address(raw_ip.split("%", 1)[0]))
        except ValueError:
            continue
    return ips


def validate_http_url(
    url: str,
    *,
    allow_private: bool = False,
    resolve_dns: bool = True,
) -> str:
    """Validate that an outbound URL uses http/https and targets an allowed host/IP."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL 不能为空")
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise ValueError(f"禁止非 HTTP(S) 协议: {scheme or '(empty)'}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("禁止在 URL 中内嵌凭证")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL 缺少有效主机名")

    port = parsed.port
    if port is None:
        port = 443 if scheme == "https" else 80

    # IP literal check
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        ip_obj = ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if _is_always_blocked_ip(ip_obj):
            raise ValueError(f"禁止访问保留或链路本地/元数据地址: {hostname}")
        if not allow_private and _is_private_or_non_global_ip(ip_obj):
            raise ValueError(f"禁止访问内网或环回地址: {hostname}")
        return cleaned

    # Hostname checks
    if not allow_private:
        if hostname in _BLOCKED_EXACT_HOSTS or any(hostname.endswith(sfx) for sfx in _BLOCKED_HOST_SUFFIXES):
            raise ValueError(f"禁止访问本地或内部主机名: {hostname}")
    elif hostname == "metadata.google.internal":
        raise ValueError(f"禁止访问云元数据主机名: {hostname}")

    if resolve_dns and not allow_private:
        try:
            ips = _resolve_host_ips(hostname, port)
        except OSError as exc:
            raise ValueError(f"主机解析失败 ({hostname}): {exc}") from exc
        if not ips:
            raise ValueError(f"主机未解析到有效 IP: {hostname}")
        for ip in ips:
            if _is_always_blocked_ip(ip):
                raise ValueError(f"主机 {hostname} 解析到被禁止的元数据/链路本地地址: {ip}")
            if _is_private_or_non_global_ip(ip):
                raise ValueError(f"主机 {hostname} 解析到被禁止的内网/环回地址: {ip}")

    return cleaned


def _origin_key(url: str) -> tuple[str, str, int]:
    p = urlparse(url)
    scheme = (p.scheme or "").lower()
    host = (p.hostname or "").lower().rstrip(".")
    port = p.port if p.port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, port)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler enforcing max hops, SSRF validation, and cross-host credential stripping."""

    def __init__(
        self,
        *,
        allow_private: bool = False,
        resolve_dns: bool = True,
        max_redirects: int = MAX_REDIRECTS,
    ) -> None:
        super().__init__()
        self.allow_private = allow_private
        self.resolve_dns = resolve_dns
        self.max_redirects = max_redirects
        self._hop_count = 0

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        self._hop_count += 1
        if self._hop_count > self.max_redirects:
            raise ValueError(f"重定向次数超过上限 ({self.max_redirects})")
        validate_http_url(newurl, allow_private=self.allow_private, resolve_dns=self.resolve_dns)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        if _origin_key(req.full_url) != _origin_key(newurl):
            for hdr_dict in (new_req.headers, new_req.unredirected_hdrs):
                for key in list(hdr_dict.keys()):
                    if key.lower() in _SENSITIVE_HEADERS:
                        hdr_dict.pop(key, None)
        return new_req


def read_bounded(resp: Any, max_bytes: int) -> bytes:
    """Read an HTTP response up to max_bytes, raising ValueError if exceeded."""
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = resp.read(_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"响应体大小超过上限 ({max_bytes} bytes)")
            chunks.append(chunk)
    except TypeError:
        # Compatibility with 0-argument mock responses in unit tests
        data = resp.read()
        if len(data) > max_bytes:
            raise ValueError(f"响应体大小超过上限 ({max_bytes} bytes)")
        return bytes(data)
    return b"".join(chunks)


def safe_urlopen(
    req: urllib.request.Request,
    *,
    timeout: float,
    max_bytes: int,
    allow_private: bool = False,
    resolve_dns: bool = True,
) -> tuple[bytes, dict[str, str]]:
    """Open an HTTP(S) Request with SSRF guards, safe redirects, and bounded read."""
    validate_http_url(req.full_url, allow_private=allow_private, resolve_dns=resolve_dns)
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(allow_private=allow_private, resolve_dns=resolve_dns)
    )
    with opener.open(req, timeout=timeout) as resp:
        data = read_bounded(resp, max_bytes)
        resp_headers = {str(k): str(v) for k, v in (resp.headers.items() if resp.headers else [])}
        return data, resp_headers
