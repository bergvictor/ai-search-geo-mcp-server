from __future__ import annotations

import asyncio
from dataclasses import dataclass
import html
import ipaddress
import json
import math
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from ai_search_geo_mcp import __version__

USER_AGENT = f"ai-search-geo-mcp-server/{__version__} victor.berg@vimplement.com"
REQUEST_TIMEOUT = 12.0
MAX_RETRY_AFTER = 3.0
MAX_REDIRECTS = 5
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_COMPARE_DOMAINS = 10
MAX_SAMPLE_LINKS = 20
MAX_SECTIONS = 100
MIN_META_DESC_LEN = 15

AI_CRAWLERS: tuple[str, ...] = (
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "Claude-Web",
    "anthropic-ai",
    "PerplexityBot",
    "Google-Extended",
    "CCBot",
    "Bytespider",
    "Applebot-Extended",
    "Meta-ExternalAgent",
)

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain")
_HOST_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_NON_HTTP_SCHEME_RE = re.compile(r"^(?:javascript|data|file|mailto|ftp|gopher|ws|wss):", re.IGNORECASE)
_XML_ENCODING_RE = re.compile(rb'encoding=["\']([A-Za-z0-9._-]+)["\']', re.IGNORECASE)
_DTD_ENTITY_BYTES_RE = re.compile(rb"<!\s*(?:doctype|entity)\b", re.IGNORECASE)
_DTD_ENTITY_STR_RE = re.compile(r"<!\s*(?:doctype|entity)\b", re.IGNORECASE)
_HTML_SNIFF_RE = re.compile(r"^(?:<!doctype\s+html\b|<html\b|<head\b|<body\b)", re.IGNORECASE)

_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_META_NAME_DESC_RE = re.compile(r"""(?:^|[\s/])name\s*=\s*(?:"description"|'description')(?=[\s/>])""", re.IGNORECASE)
_META_OG_RE = re.compile(
    r"""(?:^|[\s/])(?:property|name)\s*=\s*(?:"(og:(?:title|description|image))"|'(og:(?:title|description|image))')(?=[\s/>])""",
    re.IGNORECASE,
)
_ATTR_CONTENT_RE = re.compile(r"""(?:^|[\s/])content\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_LINK_TAG_RE = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_ATTR_REL_RE = re.compile(r"""(?:^|[\s/])rel\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_ATTR_HREF_RE = re.compile(r"""(?:^|[\s/])href\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>([\s\S]*?)</script>", re.IGNORECASE)
_ATTR_TYPE_RE = re.compile(r"""(?:^|[\s/])type\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_TITLE_RE = re.compile(r"<title\b[^>]*>([\s\S]*?)</title>", re.IGNORECASE)
_H1_RE = re.compile(r"<h1\b[^>]*>([\s\S]*?)</h1>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_SITEMAP_ROOT_RE = re.compile(r"<(?:[A-Za-z_][\w.-]*:)?(urlset|sitemapindex)\b", re.IGNORECASE)
_SITEMAP_URL_RE = re.compile(r"<(?:[A-Za-z_][\w.-]*:)?url(?:\s|>|/)", re.IGNORECASE)
_SITEMAP_CHILD_RE = re.compile(r"<(?:[A-Za-z_][\w.-]*:)?sitemap(?:\s|>|/)", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"(?<!!)\[([^\]\r\n]+)\]\(([^)\s\r\n]+)\)")
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

mcp = MCPServer("ai-search-geo-mcp-server", version=__version__)


class _FetchError(Exception):
    pass


@dataclass(slots=True)
class _FetchResult:
    url: str
    final_url: str
    status_code: int | None = None
    content_type: str = ""
    encoding: str | None = None
    body: bytes = b""
    error: str | None = None
    blocked: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and self.status_code is not None and 200 <= self.status_code < 300


def _json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _num(val: Any) -> float | None:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        parsed = float(val)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _is_non_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_non_public_ip(ip.ipv4_mapped)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or not ip.is_global
    )


def _assert_public_host(host: str) -> None:
    if not host or host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise ValueError(f"Blocked non-public host: {host}.")

    try:
        literal_ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_non_public_ip(literal_ip):
            raise ValueError(f"Blocked non-public IP address: {host}.")
        return

    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError(f"Invalid host: {host}.") from exc

    if not _HOST_RE.match(ascii_host):
        raise ValueError(f"Invalid host: {host}.")

    try:
        infos = socket.getaddrinfo(ascii_host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Could not resolve host: {host}.") from exc

    if not infos:
        raise ValueError(f"Could not resolve host: {host}.")

    for info in infos:
        resolved_ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        if _is_non_public_ip(resolved_ip):
            raise ValueError(f"Blocked host resolving to non-public IP: {host}.")


def _normalize_http_url(raw: str) -> tuple[str, str]:
    text = raw.strip()
    if not text or any(ch.isspace() for ch in text):
        raise ValueError("Enter a valid public domain or http(s) URL.")

    parsed = urlparse(text)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("Only http and https URLs are supported.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Enter a valid public domain or http(s) URL.") from exc

    default_port = 443 if scheme == "https" else 80
    if parsed.username is not None or parsed.password is not None or (port is not None and port != default_port):
        raise ValueError("URLs must not include credentials or a custom port.")

    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        raise ValueError("Enter a valid public domain or http(s) URL.")

    netloc = f"[{host}]" if ":" in host else host
    normalized = urlunparse((scheme, netloc, parsed.path or "/", parsed.params, parsed.query, ""))
    return normalized, host


def _normalize_target(domain_or_url: str) -> tuple[str, str]:
    text = domain_or_url.strip()
    if not text or any(ch.isspace() for ch in text):
        raise ValueError("Enter a valid public domain or http(s) URL.")
    if "://" not in text:
        if _NON_HTTP_SCHEME_RE.match(text):
            raise ValueError("Only http and https URLs are supported.")
        text = f"https://{text}"
    normalized, host = _normalize_http_url(text)
    scheme = urlparse(normalized).scheme
    netloc = f"[{host}]" if ":" in host else host
    return f"{scheme}://{netloc}", host


async def _prepare_target(domain_or_url: str) -> tuple[str, str]:
    origin, host = _normalize_target(domain_or_url)
    await asyncio.to_thread(_assert_public_host, host)
    return origin, host


def _client(timeout: float = REQUEST_TIMEOUT) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
        follow_redirects=False,
    )


async def _stream_once_with_retry(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    host: str,
    max_bytes: int,
) -> tuple[int, httpx.Headers, str | None, str, bytes]:
    for attempt in range(2):
        retry_delay: float | None = None
        try:
            async with client.stream("GET", url, headers=headers) as resp:
                status = resp.status_code
                resp_headers = resp.headers
                encoding = resp.encoding
                request_url = str(resp.request.url)

                if status == 429 and attempt == 0:
                    retry_after = _num(resp_headers.get("retry-after"))
                    retry_delay = min(MAX_RETRY_AFTER, retry_after) if retry_after and retry_after > 0 else 0.5
                elif status in _REDIRECT_STATUSES or status >= 400:
                    return status, resp_headers, encoding, request_url, b""
                else:
                    content_length = _num(resp_headers.get("content-length"))
                    if content_length is not None and content_length > max_bytes:
                        raise _FetchError(f"Response from {host} exceeds the {max_bytes // (1024 * 1024)} MB limit.")

                    buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        if len(buf) + len(chunk) > max_bytes:
                            raise _FetchError(f"Response from {host} exceeds the {max_bytes // (1024 * 1024)} MB limit.")
                        buf.extend(chunk)
                    return status, resp_headers, encoding, request_url, bytes(buf)
        except httpx.TimeoutException as exc:
            raise _FetchError(f"Request to {host} timed out after {int(REQUEST_TIMEOUT)}s.") from exc
        except httpx.RequestError as exc:
            raise _FetchError(f"Network error contacting {host} ({type(exc).__name__}).") from exc

        if retry_delay is not None:
            await asyncio.sleep(retry_delay)

    raise _FetchError(f"{host} rate-limited the request (HTTP 429).")


async def _fetch_url(
    client: httpx.AsyncClient,
    url: str,
    verified_host: str,
    *,
    accept: str = "*/*",
    max_bytes: int = MAX_BODY_BYTES,
) -> _FetchResult:
    current_url = url
    current_host = verified_host
    verified_hosts = {verified_host}
    headers = {"Accept": accept}

    for _ in range(MAX_REDIRECTS + 1):
        try:
            status, resp_headers, encoding, request_url, body = await _stream_once_with_retry(
                client, current_url, headers, current_host, max_bytes
            )
        except _FetchError as exc:
            return _FetchResult(url=url, final_url=current_url, error=str(exc))

        if status in _REDIRECT_STATUSES and "location" in resp_headers:
            resolved_next = urljoin(request_url, resp_headers["location"])
            try:
                next_url, next_host = _normalize_http_url(resolved_next)
                if next_host not in verified_hosts:
                    await asyncio.to_thread(_assert_public_host, next_host)
                    verified_hosts.add(next_host)
            except ValueError as exc:
                return _FetchResult(url=url, final_url=current_url, error=str(exc), blocked=True)
            current_url = next_url
            current_host = next_host
            continue

        return _FetchResult(
            url=url,
            final_url=current_url,
            status_code=status,
            content_type=(resp_headers.get("content-type") or "").strip(),
            encoding=encoding,
            body=body,
        )

    return _FetchResult(url=url, final_url=current_url, error=f"Too many redirects while contacting {verified_host}.")


def _decode_text(raw: bytes, header_encoding: str | None) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    candidates = [enc for enc in (header_encoding, "utf-8", "latin-1") if enc]
    for enc in candidates:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def _decode_xml(raw: bytes, header_encoding: str | None) -> str:
    for prefix, enc in (
        (b"\xff\xfe\x00\x00", "utf-32"),
        (b"\x00\x00\xfe\xff", "utf-32"),
        (b"\x00\x00\x00<", "utf-32-be"),
        (b"<\x00\x00\x00", "utf-32-le"),
        (b"\xff\xfe", "utf-16"),
        (b"\xfe\xff", "utf-16"),
        (b"\x00<", "utf-16-be"),
        (b"<\x00", "utf-16-le"),
        (b"\xef\xbb\xbf", "utf-8-sig"),
    ):
        if raw.startswith(prefix):
            return raw.decode(enc, errors="replace")

    match = _XML_ENCODING_RE.search(raw[:256])
    declared = match.group(1).decode("ascii", errors="ignore") if match else None
    return _decode_text(raw, declared or header_encoding)


def _is_html_soft_404(content_type: str, stripped_text: str) -> bool:
    media_type = content_type.lower().split(";", 1)[0].strip()
    return "html" in media_type or bool(_HTML_SNIFF_RE.match(stripped_text))


def _matches_root(pattern: str) -> bool:
    if not pattern.startswith("/"):
        return False
    body = pattern[:-1] if pattern.endswith("$") else pattern
    # For the single-character path "/", a wildcard pattern matches iff its only literal char is "/".
    return body.replace("*", "") == "/"


def _default_crawlers() -> dict[str, dict[str, str | None]]:
    return {bot: {"status": "default_allowed", "matched_agent": None, "rule": None} for bot in AI_CRAWLERS}


def _parse_robots_result(res: _FetchResult, domain: str) -> dict[str, Any]:
    warnings: list[str] = []
    base = {
        "domain": domain,
        "robots_url": res.final_url if res.ok else res.url,
        "exists": False,
        "is_valid_plain_text": False,
        "status_code": res.status_code,
        "crawlers": _default_crawlers(),
        "allowed_count": len(AI_CRAWLERS),
        "blocked_count": 0,
        "sitemaps": [],
        "crawl_delay": None,
        "warnings": warnings,
    }
    if res.error:
        warnings.append(f"/robots.txt fetch failed: {res.error}")
        return base
    if not res.ok:
        if res.status_code in (401, 403, 429) or (res.status_code and res.status_code >= 500):
            warnings.append(f"/robots.txt returned HTTP {res.status_code}.")
        return base

    text = _decode_text(res.body, res.encoding).lstrip("\ufeff")
    stripped = text.strip()
    if _is_html_soft_404(res.content_type, stripped):
        warnings.append("/robots.txt returned HTML (soft-404) instead of plain text.")
        return base
    if not stripped:
        warnings.append("/robots.txt is empty.")
        base["exists"] = True
        base["is_valid_plain_text"] = True
        return base

    groups: dict[str, list[tuple[str, str]]] = {}
    crawl_delays: dict[str, float] = {}
    sitemaps: list[str] = []
    seen_sitemaps: set[str] = set()
    current_agents: list[str] = []
    saw_rule = False

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        k = key.strip().lower()
        v = value.strip()
        if k == "user-agent":
            if not v:
                continue
            if saw_rule:
                current_agents = []
                saw_rule = False
            ua = v.lower()
            groups.setdefault(ua, [])
            if ua not in current_agents:
                current_agents.append(ua)
        elif k in ("allow", "disallow") and current_agents:
            saw_rule = True
            for ua in current_agents:
                groups[ua].append((k, v))
        elif k == "crawl-delay" and current_agents:
            saw_rule = True
            delay = _num(v)
            if delay is not None and delay >= 0:
                for ua in current_agents:
                    crawl_delays.setdefault(ua, delay)
        elif k == "sitemap" and v.lower().startswith(("http://", "https://")):
            if v not in seen_sitemaps:
                seen_sitemaps.add(v)
                sitemaps.append(v)

    crawlers: dict[str, dict[str, str | None]] = {}
    blocked_count = 0
    for bot in AI_CRAWLERS:
        bot_key = bot.lower()
        if bot_key in groups:
            matched_agent: str | None = bot_key
            rules = groups[bot_key]
        elif "*" in groups:
            matched_agent = "*"
            rules = groups["*"]
        else:
            crawlers[bot] = {"status": "default_allowed", "matched_agent": None, "rule": None}
            continue

        best_len = -1
        best_kind: str | None = None
        best_val = ""
        subpath_disallow: str | None = None
        has_empty_disallow = False

        for kind, val in rules:
            if not val:
                if kind == "disallow":
                    has_empty_disallow = True
                continue
            if _matches_root(val):
                rule_len = len(val.encode("utf-8"))
                if rule_len > best_len or (rule_len == best_len and kind == "allow"):
                    best_len = rule_len
                    best_kind = kind
                    best_val = val
            elif kind == "disallow" and subpath_disallow is None:
                subpath_disallow = val

        if best_kind == "disallow":
            blocked_count += 1
            crawlers[bot] = {"status": "blocked", "matched_agent": matched_agent, "rule": f"Disallow: {best_val}"}
        elif subpath_disallow is not None:
            crawlers[bot] = {
                "status": "partially_blocked",
                "matched_agent": matched_agent,
                "rule": f"Disallow: {subpath_disallow}",
            }
        else:
            rule_str = f"Allow: {best_val}" if best_kind == "allow" else ("Disallow:" if has_empty_disallow else None)
            crawlers[bot] = {"status": "allowed", "matched_agent": matched_agent, "rule": rule_str}

    base.update({
        "exists": True,
        "is_valid_plain_text": True,
        "crawlers": crawlers,
        "allowed_count": len(AI_CRAWLERS) - blocked_count,
        "blocked_count": blocked_count,
        "sitemaps": sitemaps,
        "crawl_delay": crawl_delays.get("*"),
    })
    return base


def _parse_llms_file(res: _FetchResult) -> tuple[dict[str, Any], str | None]:
    info: dict[str, Any] = {
        "url": res.final_url if res.ok else res.url,
        "exists": False,
        "is_valid_plain_text": False,
        "status_code": res.status_code,
        "byte_length": len(res.body) if res.ok else 0,
        "line_count": 0,
        "h1_title": None,
        "blockquote_summary": None,
        "sections": [],
        "link_count": 0,
        "sample_links": [],
    }
    if res.error:
        return info, "fetch_error"
    if not res.ok:
        return info, "missing"

    text = _decode_text(res.body, res.encoding).lstrip("\ufeff")
    stripped = text.strip()
    if _is_html_soft_404(res.content_type, stripped):
        return info, "html_soft_404"
    if not stripped:
        return info, "empty"

    lines = text.splitlines()
    h1_title: str | None = None
    quote_lines: list[str] = []
    collecting_quote = False
    sections: list[str] = []
    seen_sections: set[str] = set()
    sample_links: list[dict[str, str]] = []
    link_count = 0
    in_fence = False

    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            collecting_quote = False
            continue
        if in_fence:
            continue

        if h1_title is None and line.startswith("# ") and not line.startswith("## "):
            title = line[2:].strip().rstrip("#").strip()
            if title:
                h1_title = title
                collecting_quote = False
                continue

        if line.startswith(">"):
            if not quote_lines:
                collecting_quote = True
            if collecting_quote:
                part = line[1:].strip()
                if part:
                    quote_lines.append(part)
        elif collecting_quote:
            collecting_quote = False

        if line.startswith("## ") and not line.startswith("### "):
            heading = line[3:].strip().rstrip("#").strip()
            if heading and heading not in seen_sections and len(sections) < MAX_SECTIONS:
                seen_sections.add(heading)
                sections.append(heading)

        for match in _MD_LINK_RE.finditer(line):
            url = match.group(2).strip()
            if url.startswith("#"):
                continue
            link_count += 1
            if len(sample_links) < MAX_SAMPLE_LINKS:
                sample_links.append({"label": match.group(1).strip(), "url": url})

    info.update({
        "exists": True,
        "is_valid_plain_text": True,
        "byte_length": len(res.body),
        "line_count": len(lines),
        "h1_title": h1_title,
        "blockquote_summary": " ".join(quote_lines) if quote_lines else None,
        "sections": sections,
        "link_count": link_count,
        "sample_links": sample_links,
    })
    return info, ("very_short" if len(stripped) < 25 else None)


def _llms_issues(
    llms: dict[str, Any],
    llms_state: str | None,
    llms_full: dict[str, Any],
    llms_full_state: str | None,
) -> list[str]:
    issues: list[str] = []
    if llms_state == "html_soft_404":
        issues.append("html_soft_404")
    elif llms_state == "empty":
        issues.append("empty_llms_txt")
    elif llms_state == "fetch_error":
        issues.append("fetch_error")
    elif llms_state == "missing":
        issues.append("missing_llms_txt")
    else:
        if not llms["h1_title"]:
            issues.append("missing_h1")
        if not llms["blockquote_summary"]:
            issues.append("missing_blockquote_summary")
        if llms["link_count"] == 0:
            issues.append("no_links")
        if not llms["sections"]:
            issues.append("missing_sections")
        if llms_state == "very_short":
            issues.append("very_short_llms_txt")

    if llms_full_state == "html_soft_404":
        issues.append("llms_full_html_soft_404")
    elif llms_full["exists"] and not llms_full["h1_title"]:
        issues.append("llms_full_missing_h1")
    return issues


def _attr_val(pattern: re.Pattern[str], tag: str) -> str:
    match = pattern.search(tag)
    if not match:
        return ""
    raw = match.group(1) if match.group(1) is not None else match.group(2)
    return html.unescape(raw).strip()


def extract_meta_description(html_text: str) -> str:
    for match in _META_TAG_RE.finditer(html_text):
        tag = match.group(0)
        if not _META_NAME_DESC_RE.search(tag):
            continue
        val = _attr_val(_ATTR_CONTENT_RE, tag)
        if val:
            return val
    return ""


def _extract_homepage_signals(html_text: str) -> dict[str, Any]:
    title_m = _TITLE_RE.search(html_text)
    title = _WS_RE.sub(" ", html.unescape(title_m.group(1))).strip() if title_m else ""

    h1_m = _H1_RE.search(html_text)
    h1 = _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", h1_m.group(1)))).strip() if h1_m else ""

    og: dict[str, str | None] = {"title": None, "description": None, "image": None}
    for match in _META_TAG_RE.finditer(html_text):
        tag = match.group(0)
        og_m = _META_OG_RE.search(tag)
        if not og_m:
            continue
        prop = (og_m.group(1) or og_m.group(2)).lower().split(":", 1)[1]
        if og[prop] is None:
            val = _attr_val(_ATTR_CONTENT_RE, tag)
            if val:
                og[prop] = val

    canonical: str | None = None
    for match in _LINK_TAG_RE.finditer(html_text):
        tag = match.group(0)
        rel = _attr_val(_ATTR_REL_RE, tag).lower().split()
        if "canonical" in rel:
            href = _attr_val(_ATTR_HREF_RE, tag)
            if href:
                canonical = href
                break

    schema_types: set[str] = set()
    blocks_found = 0

    def collect_types(node: Any) -> None:
        if isinstance(node, dict):
            raw_type = node.get("@type")
            if isinstance(raw_type, str) and raw_type.strip():
                schema_types.add(raw_type.strip())
            elif isinstance(raw_type, list):
                for item in raw_type:
                    if isinstance(item, str) and item.strip():
                        schema_types.add(item.strip())
            for value in node.values():
                if isinstance(value, (dict, list)):
                    collect_types(value)
        elif isinstance(node, list):
            for item in node:
                collect_types(item)

    for match in _SCRIPT_TAG_RE.finditer(html_text):
        script_type = _attr_val(_ATTR_TYPE_RE, match.group(1)).lower().split(";", 1)[0].strip()
        if script_type != "application/ld+json":
            continue
        blocks_found += 1
        try:
            payload = json.loads(match.group(2).strip())
        except ValueError:
            continue
        collect_types(payload)

    return {
        "title": title or None,
        "h1": h1 or None,
        "meta_description": extract_meta_description(html_text),
        "open_graph": og,
        "canonical": canonical,
        "schema_types": sorted(schema_types),
        "json_ld_blocks": blocks_found,
    }


def _parse_sitemap(res: _FetchResult) -> tuple[dict[str, Any], str | None]:
    info: dict[str, Any] = {
        "exists": False,
        "status_code": res.status_code,
        "kind": None,
        "url_count": 0,
        "sitemap_count": 0,
        "rejected_dtd": False,
    }
    if res.error:
        return info, f"/sitemap.xml fetch failed: {res.error}"
    if not res.ok:
        return info, None

    if _DTD_ENTITY_BYTES_RE.search(res.body):
        info["rejected_dtd"] = True
        return info, "Rejected /sitemap.xml containing DOCTYPE or ENTITY declarations."
    text = _decode_xml(res.body, res.encoding)
    if _DTD_ENTITY_STR_RE.search(text):
        info["rejected_dtd"] = True
        return info, "Rejected /sitemap.xml containing DOCTYPE or ENTITY declarations."

    root_m = _SITEMAP_ROOT_RE.search(text)
    if not root_m:
        return info, "/sitemap.xml did not contain a valid <urlset> or <sitemapindex> root element."

    kind = root_m.group(1).lower()
    info.update({
        "exists": True,
        "kind": kind,
        "url_count": len(_SITEMAP_URL_RE.findall(text)) if kind == "urlset" else 0,
        "sitemap_count": len(_SITEMAP_CHILD_RE.findall(text)) if kind == "sitemapindex" else 0,
    })
    return info, None


def _grade(score: int) -> str:
    if score >= 90:
        return "A+"
    if score >= 80:
        return "A"
    if score >= 70:
        return "B"
    if score >= 55:
        return "C"
    if score >= 40:
        return "D"
    return "F"


async def _gather_fetches(client: httpx.AsyncClient, specs: list[tuple[str, str]], host: str) -> list[_FetchResult]:
    raw_results = await asyncio.gather(
        *(_fetch_url(client, url, host, accept=accept) for url, accept in specs),
        return_exceptions=True,
    )
    out: list[_FetchResult] = []
    for (url, _), item in zip(specs, raw_results):
        if isinstance(item, _FetchResult):
            out.append(item)
        else:
            out.append(_FetchResult(url=url, final_url=url, error=str(item)))
    return out


async def _audit_prepared(client: httpx.AsyncClient, origin: str, domain: str) -> dict[str, Any]:
    specs = [
        (f"{origin}/", "text/html, application/xhtml+xml;q=0.9, */*;q=0.1"),
        (f"{origin}/robots.txt", "text/plain, */*;q=0.1"),
        (f"{origin}/llms.txt", "text/markdown, text/plain;q=0.9, */*;q=0.1"),
        (f"{origin}/llms-full.txt", "text/markdown, text/plain;q=0.9, */*;q=0.1"),
        (f"{origin}/sitemap.xml", "application/xml, text/xml;q=0.9, */*;q=0.1"),
    ]
    home, robots, llms, llms_full, sitemap = await _gather_fetches(client, specs, domain)

    for res in (home, robots, llms, llms_full, sitemap):
        if res.blocked:
            return {"error": res.error or f"Blocked redirect while contacting {domain}."}

    if not home.ok and not robots.ok:
        if home.error:
            return {"error": f"Could not reach {domain}: {home.error}"}
        return {"error": f"Could not reach {domain} (HTTP {home.status_code or 'unknown'})."}

    warnings: list[str] = []
    if home.error:
        warnings.append(f"Homepage fetch failed: {home.error}")
    elif not home.ok:
        warnings.append(f"Homepage returned HTTP {home.status_code}.")

    robots_data = _parse_robots_result(robots, domain)
    warnings.extend(robots_data["warnings"])
    blocked_bots = [bot for bot in AI_CRAWLERS if robots_data["crawlers"][bot]["status"] == "blocked"]

    llms_info, llms_state = _parse_llms_file(llms)
    llms_full_info, llms_full_state = _parse_llms_file(llms_full)
    llms_issues = _llms_issues(llms_info, llms_state, llms_full_info, llms_full_state)
    if llms.error:
        warnings.append(f"/llms.txt fetch failed: {llms.error}")
    elif llms_state == "html_soft_404":
        warnings.append("/llms.txt returned HTML (soft-404) instead of plain text.")
    if llms_full.error:
        warnings.append(f"/llms-full.txt fetch failed: {llms_full.error}")
    elif llms_full_state == "html_soft_404":
        warnings.append("/llms-full.txt returned HTML (soft-404) instead of plain text.")

    sitemap_info, sitemap_warning = _parse_sitemap(sitemap)
    if sitemap_warning:
        warnings.append(sitemap_warning)

    html_text = _decode_text(home.body, home.encoding) if home.ok else ""
    signals = _extract_homepage_signals(html_text)
    meta_desc = signals["meta_description"]
    has_meta_desc = len(meta_desc) >= MIN_META_DESC_LEN
    has_og = bool(signals["open_graph"]["title"])
    has_canonical = bool(signals["canonical"])
    has_llms_txt = bool(llms_info["exists"])
    has_llms_full_txt = bool(llms_full_info["exists"])
    has_sitemap = bool(sitemap_info["exists"])
    schema_types: list[str] = signals["schema_types"]

    # Half-up rounding matches JS Math.round((allowed / 12) * 30).
    total_bots = len(AI_CRAWLERS)
    crawler_points = (robots_data["allowed_count"] * 30 + total_bots // 2) // total_bots
    score = min(
        100,
        crawler_points
        + (20 if has_llms_txt else 0)
        + (5 if has_llms_full_txt else 0)
        + (15 if has_sitemap else 0)
        + (15 if schema_types else 0)
        + (5 if has_meta_desc else 0)
        + (5 if has_og else 0)
        + (5 if has_canonical else 0),
    )

    recs: list[dict[str, str]] = []
    if blocked_bots:
        sample = ", ".join(blocked_bots[:5])
        extra = f" (+{len(blocked_bots) - 5} more)" if len(blocked_bots) > 5 else ""
        recs.append({
            "severity": "high",
            "code": "blocked_ai_crawlers",
            "message": f"{len(blocked_bots)} AI crawler(s) are blocked on / ({sample}{extra}).",
            "fix": "Allow desired AI search crawlers (e.g. OAI-SearchBot, ChatGPT-User, ClaudeBot, PerplexityBot) in /robots.txt.",
        })
    if not has_llms_txt:
        reason = "returns an HTML soft-404" if llms_state == "html_soft_404" else "is missing"
        recs.append({
            "severity": "high",
            "code": "missing_llms_txt",
            "message": f"/llms.txt {reason}.",
            "fix": "Publish a plain-text Markdown /llms.txt with an H1 title, short blockquote summary, and links to key pages.",
        })
    if not has_sitemap:
        declared = robots_data["sitemaps"]
        hint = f" (robots.txt declares {declared[0]})" if declared else ""
        recs.append({
            "severity": "medium",
            "code": "missing_sitemap",
            "message": f"No valid XML sitemap found at /sitemap.xml{hint}.",
            "fix": "Serve a valid <urlset> or <sitemapindex> at /sitemap.xml and declare it in /robots.txt.",
        })
    if home.ok and not schema_types:
        recs.append({
            "severity": "medium",
            "code": "missing_json_ld",
            "message": "No Schema.org JSON-LD @type declarations found on the homepage.",
            "fix": "Add an application/ld+json script block describing your Organization, WebSite, Product, or SoftwareApplication.",
        })
    if not has_llms_full_txt:
        recs.append({
            "severity": "low",
            "code": "missing_llms_full_txt",
            "message": "/llms-full.txt is not published.",
            "fix": "Optionally publish /llms-full.txt with expanded Markdown documentation for single-fetch ingestion.",
        })
    if has_llms_txt and llms_issues:
        recs.append({
            "severity": "low",
            "code": "llms_txt_spec_issues",
            "message": f"/llms.txt has llmstxt.org format issue(s): {', '.join(llms_issues)}.",
            "fix": "Include a single `# Title`, a `> summary` blockquote, `## Section` headings, and Markdown links.",
        })
    if home.ok:
        if not has_meta_desc:
            recs.append({
                "severity": "low",
                "code": "missing_meta_description",
                "message": "Homepage lacks a <meta name='description'> of at least 15 characters.",
                "fix": "Add a concise <meta name='description' content='...'> summarizing what the site offers.",
            })
        if not has_og:
            recs.append({
                "severity": "low",
                "code": "missing_open_graph",
                "message": "Homepage is missing an og:title meta tag.",
                "fix": "Add og:title, og:description, and og:image OpenGraph meta tags.",
            })
        if not has_canonical:
            recs.append({
                "severity": "low",
                "code": "missing_canonical",
                "message": "Homepage is missing a <link rel='canonical'> tag.",
                "fix": f"Add <link rel='canonical' href='{home.final_url}'> to clarify the preferred URL.",
            })
        if not signals["title"]:
            recs.append({
                "severity": "low",
                "code": "missing_title",
                "message": "Homepage is missing a <title> element.",
                "fix": "Add a descriptive <title> tag inside <head>.",
            })
        if not signals["h1"]:
            recs.append({
                "severity": "low",
                "code": "missing_h1",
                "message": "Homepage has no <h1> heading.",
                "fix": "Include a clear primary <h1> heading summarizing the page.",
            })

    return {
        "domain": domain,
        "url": home.final_url if home.ok else origin,
        "score": score,
        "grade": _grade(score),
        "checks": {
            "ai_crawlers": {
                "points": crawler_points,
                "max_points": 30,
                "robots_exists": robots_data["exists"],
                "robots_status_code": robots_data["status_code"],
                "allowed_count": robots_data["allowed_count"],
                "blocked_count": robots_data["blocked_count"],
                "blocked_bots": blocked_bots,
                "crawlers": robots_data["crawlers"],
                "sitemaps": robots_data["sitemaps"],
                "crawl_delay": robots_data["crawl_delay"],
            },
            "llms_txt": {
                "points": 20 if has_llms_txt else 0,
                "max_points": 20,
                "exists": has_llms_txt,
                "status_code": llms_info["status_code"],
                "byte_length": llms_info["byte_length"],
                "h1_title": llms_info["h1_title"],
                "link_count": llms_info["link_count"],
                "sections_count": len(llms_info["sections"]),
                "issues": llms_issues,
            },
            "llms_full_txt": {
                "points": 5 if has_llms_full_txt else 0,
                "max_points": 5,
                "exists": has_llms_full_txt,
                "status_code": llms_full_info["status_code"],
                "byte_length": llms_full_info["byte_length"],
                "link_count": llms_full_info["link_count"],
            },
            "sitemap": {
                "points": 15 if has_sitemap else 0,
                "max_points": 15,
                "exists": has_sitemap,
                "status_code": sitemap_info["status_code"],
                "kind": sitemap_info["kind"],
                "url_count": sitemap_info["url_count"],
                "sitemap_count": sitemap_info["sitemap_count"],
                "rejected_dtd": sitemap_info["rejected_dtd"],
            },
            "schema_json_ld": {
                "points": 15 if schema_types else 0,
                "max_points": 15,
                "count": len(schema_types),
                "types": schema_types,
                "blocks_found": signals["json_ld_blocks"],
            },
            "homepage": {
                "status_code": home.status_code,
                "title": signals["title"],
                "h1": signals["h1"],
                "meta_description": {
                    "points": 5 if has_meta_desc else 0,
                    "max_points": 5,
                    "passed": has_meta_desc,
                    "length": len(meta_desc),
                    "value": meta_desc or None,
                },
                "open_graph": {
                    "points": 5 if has_og else 0,
                    "max_points": 5,
                    "passed": has_og,
                    **signals["open_graph"],
                },
                "canonical": {
                    "points": 5 if has_canonical else 0,
                    "max_points": 5,
                    "passed": has_canonical,
                    "url": signals["canonical"],
                },
            },
        },
        "recommendations": recs,
        "warnings": warnings,
    }


@mcp.tool(annotations=READ_ONLY)
async def audit_ai_search_readiness(domain_or_url: str) -> str:
    """Audit a public site's AI search (GEO) readiness across homepage metadata, robots.txt, llms.txt, and sitemap.xml."""
    try:
        origin, domain = await _prepare_target(domain_or_url)
    except ValueError as exc:
        return _json({"error": str(exc)})

    async with _client() as client:
        return _json(await _audit_prepared(client, origin, domain))


@mcp.tool(annotations=READ_ONLY)
async def check_robots_ai_crawlers(domain_or_url: str) -> str:
    """Parse a domain's /robots.txt per RFC 9309 across 12 major AI crawlers, sitemaps, and Crawl-delay."""
    try:
        origin, domain = await _prepare_target(domain_or_url)
    except ValueError as exc:
        return _json({"error": str(exc)})

    async with _client() as client:
        res = await _fetch_url(client, f"{origin}/robots.txt", domain, accept="text/plain, */*;q=0.1")

    if res.blocked or res.error:
        return _json({"error": res.error or f"Failed to fetch /robots.txt for {domain}."})

    return _json(_parse_robots_result(res, domain))


@mcp.tool(annotations=READ_ONLY)
async def inspect_llms_txt(domain_or_url: str) -> str:
    """Inspect a domain's /llms.txt and /llms-full.txt files for llmstxt.org structure and HTML soft-404s."""
    try:
        origin, domain = await _prepare_target(domain_or_url)
    except ValueError as exc:
        return _json({"error": str(exc)})

    specs = [
        (f"{origin}/llms.txt", "text/markdown, text/plain;q=0.9, */*;q=0.1"),
        (f"{origin}/llms-full.txt", "text/markdown, text/plain;q=0.9, */*;q=0.1"),
    ]
    async with _client() as client:
        llms_res, llms_full_res = await _gather_fetches(client, specs, domain)

    for res in (llms_res, llms_full_res):
        if res.blocked:
            return _json({"error": res.error or f"Blocked redirect while contacting {domain}."})

    llms_info, llms_state = _parse_llms_file(llms_res)
    llms_full_info, llms_full_state = _parse_llms_file(llms_full_res)
    warnings: list[str] = []
    if llms_res.error:
        warnings.append(f"/llms.txt fetch failed: {llms_res.error}")
    if llms_full_res.error:
        warnings.append(f"/llms-full.txt fetch failed: {llms_full_res.error}")
    if llms_res.error and llms_full_res.error:
        return _json({"error": llms_res.error})

    return _json({
        "domain": domain,
        "llms_txt": llms_info,
        "llms_full_txt": llms_full_info,
        "issues": _llms_issues(llms_info, llms_state, llms_full_info, llms_full_state),
        "warnings": warnings,
    })


@mcp.tool(annotations=READ_ONLY)
async def compare_domain_readiness(domains: list[str]) -> str:
    """Audit and rank up to 10 public domains concurrently by AI search (GEO) readiness score."""
    if not isinstance(domains, list) or not domains:
        return _json({"error": "Provide a non-empty list of domains or URLs to compare."})

    warnings: list[str] = []
    entries: list[tuple[str, str | None, str | None]] = []  # (label/domain, origin, syntax_error)
    seen: set[str] = set()

    for raw in domains:
        text = str(raw).strip() if raw is not None else ""
        if not text:
            warnings.append("Skipped empty domain entry.")
            continue
        try:
            origin, host = _normalize_target(text)
        except ValueError as exc:
            key = text.lower()
            if key not in seen:
                seen.add(key)
                entries.append((text, None, str(exc)))
            continue
        if host not in seen:
            seen.add(host)
            entries.append((host, origin, None))

    if not entries:
        return _json({"error": "Provide at least one non-empty domain or URL to compare."})

    if len(entries) > MAX_COMPARE_DOMAINS:
        dropped = [item[0] for item in entries[MAX_COMPARE_DOMAINS:]]
        entries = entries[:MAX_COMPARE_DOMAINS]
        warnings.append(f"Dropped {len(dropped)} domain(s) exceeding the max of {MAX_COMPARE_DOMAINS}: {', '.join(dropped)}.")

    sem = asyncio.Semaphore(3)

    def error_row(domain: str, msg: str) -> dict[str, Any]:
        return {
            "rank": None,
            "domain": domain,
            "score": None,
            "grade": None,
            "has_llms_txt": False,
            "has_robots_txt": False,
            "has_sitemap": False,
            "blocked_bots_count": None,
            "json_ld_count": None,
            "error": msg,
        }

    async with _client() as client:
        async def run_one(domain: str, origin: str | None, syntax_err: str | None) -> dict[str, Any]:
            if syntax_err or origin is None:
                return error_row(domain, syntax_err or "Invalid domain.")
            async with sem:
                try:
                    await asyncio.to_thread(_assert_public_host, domain)
                    audit = await _audit_prepared(client, origin, domain)
                except ValueError as exc:
                    return error_row(domain, str(exc))
                if "error" in audit:
                    return error_row(domain, audit["error"])
                checks = audit["checks"]
                return {
                    "rank": None,
                    "domain": domain,
                    "score": audit["score"],
                    "grade": audit["grade"],
                    "has_llms_txt": checks["llms_txt"]["exists"],
                    "has_robots_txt": checks["ai_crawlers"]["robots_exists"],
                    "has_sitemap": checks["sitemap"]["exists"],
                    "blocked_bots_count": checks["ai_crawlers"]["blocked_count"],
                    "json_ld_count": checks["schema_json_ld"]["count"],
                    "error": None,
                }

        rows = list(await asyncio.gather(*(run_one(d, o, e) for d, o, e in entries)))

    scored = sorted((r for r in rows if r["error"] is None), key=lambda r: (-r["score"], r["domain"]))
    for idx, row in enumerate(scored, start=1):
        row["rank"] = idx
    failed = [r for r in rows if r["error"] is not None]
    results = scored + failed

    scores = [r["score"] for r in scored]
    return _json({
        "count": len(results),
        "results": results,
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
        "top_domain": scored[0]["domain"] if scored else None,
        "lowest_domain": scored[-1]["domain"] if scored else None,
        "warnings": warnings,
    })


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
