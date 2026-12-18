from __future__ import annotations

import asyncio
import json
import socket
from typing import Callable

import httpx
import pytest

from ai_search_geo_mcp import server

PUBLIC_IP = "93.184.216.34"


def _patch_network(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    dns_map: dict[str, str] | None = None,
    default_ip: str = PUBLIC_IP,
) -> None:
    def fake_getaddrinfo(host: str, port: int, *args, **kwargs):
        ip = (dns_map or {}).get(host.lower(), default_ip)
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
        return [(family, socket.SOCK_STREAM, 6, "", sockaddr)]

    def fake_client(timeout: float = server.REQUEST_TIMEOUT) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            headers={"User-Agent": server.USER_AGENT},
            timeout=timeout,
            follow_redirects=False,
        )

    monkeypatch.setattr(server.socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(server, "_client", fake_client)


def test_robots_rfc9309_wildcard_exact_grouped_and_comments(monkeypatch: pytest.MonkeyPatch) -> None:
    robots = """
    # Global rules
    User-agent: *
    Disallow: /admin/ # inline comment
    Crawl-delay: 2.5

    User-agent: GPTBot
    User-agent: claudebot
    Disallow: /

    User-agent: PerplexityBot
    Allow: /

    Sitemap: https://example.com/sitemap.xml
    Sitemap: https://example.com/sitemap.xml
    Sitemap: https://example.com/news-sitemap.xml
    """

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/robots.txt"
        return httpx.Response(200, text=robots, headers={"content-type": "text/plain; charset=utf-8"})

    _patch_network(monkeypatch, handler)
    data = json.loads(asyncio.run(server.check_robots_ai_crawlers("example.com")))

    assert data["domain"] == "example.com"
    assert data["exists"] is True
    assert data["is_valid_plain_text"] is True
    assert data["status_code"] == 200
    assert data["crawl_delay"] == 2.5
    assert data["sitemaps"] == ["https://example.com/sitemap.xml", "https://example.com/news-sitemap.xml"]
    assert data["crawlers"]["GPTBot"] == {"status": "blocked", "matched_agent": "gptbot", "rule": "Disallow: /"}
    assert data["crawlers"]["ClaudeBot"] == {"status": "blocked", "matched_agent": "claudebot", "rule": "Disallow: /"}
    assert data["crawlers"]["PerplexityBot"] == {"status": "allowed", "matched_agent": "perplexitybot", "rule": "Allow: /"}
    assert data["crawlers"]["CCBot"] == {"status": "partially_blocked", "matched_agent": "*", "rule": "Disallow: /admin/"}
    assert data["blocked_count"] == 2
    assert data["allowed_count"] == 10


def test_robots_longest_prefix_and_tie_goes_to_allow(monkeypatch: pytest.MonkeyPatch) -> None:
    robots = """
    User-agent: GPTBot
    Disallow: /
    Allow: /

    User-agent: ClaudeBot
    Allow: /
    Disallow: /*

    User-agent: PerplexityBot
    Disallow: /
    Allow: /$

    User-agent: CCBot
    Disallow: /
    Allow: /public/

    User-agent: Bytespider
    Disallow:
    """

    _patch_network(monkeypatch, lambda req: httpx.Response(200, text=robots, headers={"content-type": "text/plain"}))
    data = json.loads(asyncio.run(server.check_robots_ai_crawlers("https://example.com/some/path")))

    assert data["crawlers"]["GPTBot"]["status"] == "allowed"
    assert data["crawlers"]["GPTBot"]["rule"] == "Allow: /"
    assert data["crawlers"]["ClaudeBot"]["status"] == "blocked"
    assert data["crawlers"]["ClaudeBot"]["rule"] == "Disallow: /*"
    assert data["crawlers"]["PerplexityBot"]["status"] == "allowed"
    assert data["crawlers"]["PerplexityBot"]["rule"] == "Allow: /$"
    assert data["crawlers"]["CCBot"]["status"] == "blocked"
    assert data["crawlers"]["Bytespider"]["status"] == "allowed"
    assert data["crawlers"]["Bytespider"]["rule"] == "Disallow:"
    assert data["crawlers"]["Google-Extended"] == {"status": "default_allowed", "matched_agent": None, "rule": None}
    assert data["blocked_count"] == 2
    assert data["allowed_count"] == 10


@pytest.mark.parametrize(
    ("status", "body", "ct"),
    [
        (200, "<!DOCTYPE html><html><body>Not found</body></html>", "text/html"),
        (200, "<html><body>SPA fallback</body></html>", "text/plain"),
        (404, "Not found", "text/plain"),
    ],
)
def test_robots_html_soft_404_and_404(monkeypatch: pytest.MonkeyPatch, status: int, body: str, ct: str) -> None:
    _patch_network(monkeypatch, lambda req: httpx.Response(status, text=body, headers={"content-type": ct}))
    data = json.loads(asyncio.run(server.check_robots_ai_crawlers("example.com")))

    assert data["exists"] is False
    assert data["is_valid_plain_text"] is False
    assert data["status_code"] == status
    assert data["allowed_count"] == 12
    assert data["blocked_count"] == 0
    assert all(c["status"] == "default_allowed" for c in data["crawlers"].values())


def test_llms_txt_valid_and_spec_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    links = "\n".join(f"- [Doc {i}](https://example.com/docs/{i})" for i in range(25))
    llms_body = (
        "# Acme Docs\n\n"
        "> Developer platform for instant widgets.\n"
        "> Built for teams.\n\n"
        "```markdown\n"
        "# Fake Heading Inside Fence\n"
        "## Fake Section\n"
        "[Ignored](https://example.com/ignored)\n"
        "```\n\n"
        "## Getting Started\n"
        "![Logo](https://example.com/logo.png)\n"
        "[Jump](#top)\n"
        f"{links}\n\n"
        "## API Reference\n"
        "- [REST](https://example.com/api)\n"
    )
    llms_full = "# Acme Full Docs\n\n## Overview\n[Home](https://example.com)\n"

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/llms.txt":
            return httpx.Response(200, text=llms_body, headers={"content-type": "text/markdown"})
        return httpx.Response(200, text=llms_full, headers={"content-type": "text/plain"})

    _patch_network(monkeypatch, handler)
    data = json.loads(asyncio.run(server.inspect_llms_txt("example.com")))

    assert data["domain"] == "example.com"
    assert data["issues"] == []
    info = data["llms_txt"]
    assert info["exists"] is True
    assert info["is_valid_plain_text"] is True
    assert info["h1_title"] == "Acme Docs"
    assert info["blockquote_summary"] == "Developer platform for instant widgets. Built for teams."
    assert info["sections"] == ["Getting Started", "API Reference"]
    assert info["link_count"] == 26
    assert len(info["sample_links"]) == 20
    assert info["sample_links"][0] == {"label": "Doc 0", "url": "https://example.com/docs/0"}
    assert data["llms_full_txt"]["exists"] is True
    assert data["llms_full_txt"]["h1_title"] == "Acme Full Docs"


def test_llms_txt_html_soft_404_and_spec_issues(monkeypatch: pytest.MonkeyPatch) -> None:
    def soft404_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<!doctype html><html><title>404</title></html>", headers={"content-type": "text/plain"})

    _patch_network(monkeypatch, soft404_handler)
    data = json.loads(asyncio.run(server.inspect_llms_txt("example.com")))
    assert data["llms_txt"]["exists"] is False
    assert data["llms_txt"]["is_valid_plain_text"] is False
    assert "html_soft_404" in data["issues"]
    assert "llms_full_html_soft_404" in data["issues"]

    def bare_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/llms.txt":
            return httpx.Response(200, text="Just plain notes.", headers={"content-type": "text/plain"})
        return httpx.Response(404)

    _patch_network(monkeypatch, bare_handler)
    bare = json.loads(asyncio.run(server.inspect_llms_txt("example.com")))
    assert bare["llms_txt"]["exists"] is True
    assert {"missing_h1", "missing_blockquote_summary", "no_links", "missing_sections", "very_short_llms_txt"}.issubset(
        set(bare["issues"])
    )


def test_extract_meta_description_variants() -> None:
    assert server.extract_meta_description('<meta name="description" content="Standard description here">') == "Standard description here"
    assert server.extract_meta_description('<meta content="Webflow content first" name="description"/>') == "Webflow content first"
    assert server.extract_meta_description("<meta content='Single &amp; quoted' NAME='description'>") == "Single & quoted"
    ignored = (
        '<meta property="og:description" content="OG desc">'
        '<meta name="twitter:description" content="Twitter desc">'
        '<meta data-name="description" content="Data attr desc">'
    )
    assert server.extract_meta_description(ignored) == ""
    assert server.extract_meta_description(ignored + '<meta content="Real desc" name="description">') == "Real desc"


def test_json_ld_single_list_graph_and_malformed() -> None:
    html_doc = """
    <html><head>
      <script type="application/ld+json">{"@type": "Organization", "name": "Acme"}</script>
      <script type="application/ld+json; charset=utf-8">[{"@type": ["Product", "SoftwareApplication"]}]</script>
      <script type="application/ld+json">{"@graph": [{"@type": "WebSite"}, {"@type": "FAQPage"}]}</script>
      <script type="application/ld+json">{broken json</script>
      <script data-type="application/ld+json">{"@type": "IgnoredType"}</script>
    </head></html>
    """
    signals = server._extract_homepage_signals(html_doc)
    assert signals["schema_types"] == ["FAQPage", "Organization", "Product", "SoftwareApplication", "WebSite"]
    assert signals["json_ld_blocks"] == 4


def test_sitemap_urlset_index_and_dtd_xxe_rejection() -> None:
    urlset = server._FetchResult(
        url="https://example.com/sitemap.xml",
        final_url="https://example.com/sitemap.xml",
        status_code=200,
        body=b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.com/</loc></url><url><loc>https://example.com/a</loc></url></urlset>',
    )
    info, warn = server._parse_sitemap(urlset)
    assert info["exists"] is True and info["kind"] == "urlset" and info["url_count"] == 2 and warn is None

    index = server._FetchResult(
        url="https://example.com/sitemap.xml",
        final_url="https://example.com/sitemap.xml",
        status_code=200,
        body=b"<sm:sitemapindex><sm:sitemap><sm:loc>https://example.com/s1.xml</sm:loc></sm:sitemap></sm:sitemapindex>",
    )
    idx_info, idx_warn = server._parse_sitemap(index)
    assert idx_info["exists"] is True and idx_info["kind"] == "sitemapindex" and idx_info["sitemap_count"] == 1 and idx_warn is None

    for payload in (
        b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><urlset/>',
        '<?xml version="1.0"?><!DOCTYPE urlset><urlset/>'.encode("utf-16"),
        '<!ENTITY x "y"><urlset/>'.encode("utf-16-be"),
    ):
        bad = server._FetchResult(
            url="https://example.com/sitemap.xml",
            final_url="https://example.com/sitemap.xml",
            status_code=200,
            body=payload,
        )
        bad_info, bad_warn = server._parse_sitemap(bad)
        assert bad_info["exists"] is False
        assert bad_info["rejected_dtd"] is True
        assert bad_warn and "DOCTYPE or ENTITY" in bad_warn


def test_audit_scoring_grades_and_recommendations(monkeypatch: pytest.MonkeyPatch) -> None:
    full_html = """
    <html><head>
      <title>Acme &amp; Co</title>
      <meta content="Acme builds reliable developer infrastructure tools." name="description">
      <meta content="Acme" property="og:title">
      <meta property="og:description" content="OG summary">
      <meta property="og:image" content="https://example.com/og.png">
      <link href="https://example.com/" rel="canonical">
      <script type="application/ld+json">{"@type": "Organization"}</script>
    </head><body><h1>Build <span>faster</span></h1></body></html>
    """
    routes = {
        "/": httpx.Response(200, text=full_html, headers={"content-type": "text/html"}),
        "/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n", headers={"content-type": "text/plain"}),
        "/llms.txt": httpx.Response(200, text="# Acme\n> Dev tools platform.\n## Docs\n[Guide](https://example.com/docs)\n", headers={"content-type": "text/markdown"}),
        "/llms-full.txt": httpx.Response(200, text="# Acme Full\nExtended documentation text.\n", headers={"content-type": "text/markdown"}),
        "/sitemap.xml": httpx.Response(200, text="<urlset><url><loc>https://example.com/</loc></url></urlset>", headers={"content-type": "application/xml"}),
    }
    _patch_network(monkeypatch, lambda req: routes[req.url.path])
    perfect = json.loads(asyncio.run(server.audit_ai_search_readiness("example.com")))
    assert perfect["score"] == 100
    assert perfect["grade"] == "A+"
    assert perfect["recommendations"] == []
    assert perfect["checks"]["homepage"]["title"] == "Acme & Co"
    assert perfect["checks"]["homepage"]["h1"] == "Build faster"
    assert perfect["checks"]["homepage"]["canonical"]["url"] == "https://example.com/"

    # Failing site with short meta desc (<15 chars) and all bots blocked
    bad_routes = {
        "/": httpx.Response(200, text='<meta name="description" content="Too short">', headers={"content-type": "text/html"}),
        "/robots.txt": httpx.Response(200, text="User-agent: *\nDisallow: /\n", headers={"content-type": "text/plain"}),
    }
    _patch_network(monkeypatch, lambda req: bad_routes.get(req.url.path, httpx.Response(404)))
    poor = json.loads(asyncio.run(server.audit_ai_search_readiness("example.com")))
    assert poor["score"] == 0
    assert poor["grade"] == "F"
    assert poor["checks"]["homepage"]["meta_description"]["passed"] is False
    codes = [r["code"] for r in poor["recommendations"]]
    assert "blocked_ai_crawlers" in codes and "missing_llms_txt" in codes and "missing_meta_description" in codes

    assert [(s, server._grade(s)) for s in (90, 80, 70, 55, 40, 39)] == [
        (90, "A+"), (80, "A"), (70, "B"), (55, "C"), (40, "D"), (39, "F")
    ]


def test_compare_domain_readiness_ranking_dedupe_cap_and_partial_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    empty = json.loads(asyncio.run(server.compare_domain_readiness([])))
    assert "error" in empty

    def handler(req: httpx.Request) -> httpx.Response:
        host = req.url.host
        if host == "fail.example.com":
            return httpx.Response(503)
        if host == "top.example.com":
            if req.url.path == "/":
                return httpx.Response(200, text='<script type="application/ld+json">{"@type":"Organization"}</script>')
            if req.url.path == "/llms.txt":
                return httpx.Response(200, text="# Top\n> Great site for docs.\n## Docs\n[A](https://top.example.com/a)\n")
            if req.url.path == "/sitemap.xml":
                return httpx.Response(200, text="<urlset><url/></urlset>")
            if req.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\nAllow: /\n")
            return httpx.Response(404)
        if host == "low.example.com":
            if req.url.path == "/robots.txt":
                return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
            return httpx.Response(404)
        return httpx.Response(200, text="<html></html>") if req.url.path == "/" else httpx.Response(404)

    _patch_network(monkeypatch, handler)
    inputs = [
        "low.example.com",
        "top.example.com",
        "https://TOP.EXAMPLE.COM/pricing",  # duplicate
        "fail.example.com",
        *[f"d{i}.example.com" for i in range(10)],  # causes 3 dropped beyond cap of 10
    ]
    data = json.loads(asyncio.run(server.compare_domain_readiness(inputs)))

    assert data["count"] == 10
    assert any("Dropped 3 domain(s)" in w for w in data["warnings"])
    assert data["results"][0]["domain"] == "top.example.com"
    assert data["results"][0]["rank"] == 1
    assert data["results"][0]["score"] == 80
    assert data["results"][0]["has_llms_txt"] is True
    assert data["top_domain"] == "top.example.com"
    assert data["lowest_domain"] == "low.example.com"
    failed = [r for r in data["results"] if r["error"] is not None]
    assert len(failed) == 1 and failed[0]["domain"] == "fail.example.com" and failed[0]["rank"] is None
    scored = [r for r in data["results"] if r["error"] is None]
    assert data["avg_score"] == round(sum(r["score"] for r in scored) / len(scored), 1)


@pytest.mark.parametrize(
    "bad_target",
    [
        "",
        "   ",
        "ftp://example.com",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://user:pass@example.com",
        "https://example.com:8443",
        "localhost",
        "http://api.localhost",
        "printer.local",
        "metadata.internal",
        "intranet",
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "[::1]",
        "http://[::ffff:127.0.0.1]",
    ],
)
def test_ssrf_blocking_inputs(bad_target: str) -> None:
    res = json.loads(asyncio.run(server.check_robots_ai_crawlers(bad_target)))
    assert "error" in res


def test_ssrf_blocking_dns_private_and_redirect_hop(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        if req.url.host == "redir.example.com":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})
        if req.url.host == "redir-dns.example.com":
            return httpx.Response(301, headers={"location": "https://internal.example.com/robots.txt"})
        return httpx.Response(200, text="User-agent: *\nAllow: /\n")

    _patch_network(monkeypatch, handler, dns_map={"priv.example.com": "10.20.30.40", "internal.example.com": "192.168.1.5"})

    for host in ("priv.example.com", "redir.example.com", "redir-dns.example.com"):
        out = json.loads(asyncio.run(server.check_robots_ai_crawlers(host)))
        assert "error" in out and "Blocked" in out["error"]

    assert all("127.0.0.1" not in u and "internal.example.com" not in u for u in seen_urls)


def test_body_cap_content_length_and_streaming(monkeypatch: pytest.MonkeyPatch) -> None:
    def cl_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"ok", headers={"content-length": str(server.MAX_BODY_BYTES + 1)})

    _patch_network(monkeypatch, cl_handler)
    cl_res = json.loads(asyncio.run(server.check_robots_ai_crawlers("example.com")))
    assert "error" in cl_res and "2 MB" in cl_res["error"]

    class BigStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            chunk = b"a" * (512 * 1024)
            for _ in range(5):
                yield chunk

    _patch_network(monkeypatch, lambda req: httpx.Response(200, stream=BigStream()))
    stream_res = json.loads(asyncio.run(server.check_robots_ai_crawlers("example.com")))
    assert "error" in stream_res and "2 MB" in stream_res["error"]


def test_429_single_retry_and_404_no_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    calls: dict[str, int] = {"retry": 0, "always": 0, "404": 0}
    seen_ua: list[str] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    def handler(req: httpx.Request) -> httpx.Response:
        seen_ua.append(req.headers.get("user-agent", ""))
        if req.url.host == "retry.example.com":
            calls["retry"] += 1
            if calls["retry"] == 1:
                return httpx.Response(429, headers={"retry-after": "60"})
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if req.url.host == "always.example.com":
            calls["always"] += 1
            return httpx.Response(429)
        calls["404"] += 1
        return httpx.Response(404)

    monkeypatch.setattr(server.asyncio, "sleep", fake_sleep)
    _patch_network(monkeypatch, handler)

    ok = json.loads(asyncio.run(server.check_robots_ai_crawlers("retry.example.com")))
    assert ok["exists"] is True and calls["retry"] == 2
    assert sleeps[0] == server.MAX_RETRY_AFTER

    still = json.loads(asyncio.run(server.check_robots_ai_crawlers("always.example.com")))
    assert still["status_code"] == 429 and calls["always"] == 2
    assert sleeps[1] == 0.5

    missing = json.loads(asyncio.run(server.check_robots_ai_crawlers("missing.example.com")))
    assert missing["status_code"] == 404 and calls["404"] == 1
    assert all(ua == server.USER_AGENT for ua in seen_ua)
