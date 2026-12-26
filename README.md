# ai-search-geo-mcp-server

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![MCP Registry](https://img.shields.io/badge/MCP%20Registry-io.github.bergvictor%2Fai--search--geo--mcp--server-blue)](https://registry.modelcontextprotocol.io/v0/servers?search=ai-search-geo-mcp-server)
[![CI](https://github.com/bergvictor/ai-search-geo-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/bergvictor/ai-search-geo-mcp-server/actions/workflows/ci.yml)

Standalone, MIT-licensed Model Context Protocol (MCP) server for auditing AI search and Generative Engine Optimization (GEO) readiness over `stdio`. No API keys, OAuth tokens, or accounts are required.

All tools are strictly read-only and inspect public endpoints (`/`, `/robots.txt`, `/llms.txt`, `/llms-full.txt`, and `/sitemap.xml`) without bypassing authentication, CAPTCHAs, or bot protection.

## Instant Hosted Cloud Access (Zero Local Setup)

Skip local `uvx`/Python setup — query live public datasets directly over hosted MCP, pay per call in Base USDC with no API key, or run bulk scheduled AI Search (GEO) & `llms.txt` domain audits with Card/PayPal:

| Access Mode | Pricing & Billing | Direct Live Endpoints |
| --- | --- | --- |
| **Free Preview Remote MCP** | **`$0`** (zero auth, zero install) | [`vimplement-tools.pages.dev/api/mcp`](https://vimplement-tools.pages.dev/api/mcp) — `15` zero-auth tools + `x402_bulk_data_query` |
| **Pure Pay-Per-Call x402 MCP / REST** | **`$0.005–$0.01 / call`** (Base USDC, no API key) | [`vimplement-tools.pages.dev/api/x402/mcp`](https://vimplement-tools.pages.dev/api/x402/mcp) · [`vimplement-tools.pages.dev/x402/`](https://vimplement-tools.pages.dev/x402/) — **25 PaidByBots-verified** Base USDC endpoints |
| **Managed Bulk API on Apify Store** | **`$2 / 1k`** (`$1–$4/1k` suite, Card/PayPal live) | [AI Search (GEO) & `llms.txt` Readiness Auditor](https://apify.com/vimplement/ai-search-geo-llms-txt-readiness-auditor) (Gold `$1.20/1k`, bulk concurrent domain audits, `$0` unreachable, cron schedules & CSV/JSON) |

## Tools

| Tool | Parameters | Purpose |
| --- | --- | --- |
| `audit_ai_search_readiness` | `domain_or_url` | Fetch homepage, `/robots.txt`, `/llms.txt`, `/llms-full.txt`, and `/sitemap.xml` concurrently; extract metadata, OpenGraph, and JSON-LD `@type`s; return weighted `0..100` score, grade (`A+`–`F`), detailed checks, prioritized recommendations, and warnings |
| `check_robots_ai_crawlers` | `domain_or_url` | Parse `/robots.txt` per RFC 9309 group matching across 12 major AI crawlers (rejecting HTML soft-404s); return per-bot status (`allowed`, `blocked`, `partially_blocked`, `default_allowed`), matched agent/rule, counts, sitemaps, and `Crawl-delay` |
| `inspect_llms_txt` | `domain_or_url` | Inspect `/llms.txt` and `/llms-full.txt` (rejecting HTML soft-404s); extract H1 title, blockquote summary, `##` sections, link counts, first 20 links, and `llmstxt.org` spec issues |
| `compare_domain_readiness` | `domains` | Audit up to 10 deduplicated domains concurrently (`Semaphore(3)`) with per-domain error isolation and return results ranked descending by score, plus average, top, and lowest domain |

Tracked AI crawlers (12): `GPTBot`, `OAI-SearchBot`, `ChatGPT-User`, `ClaudeBot`, `Claude-Web`, `anthropic-ai`, `PerplexityBot`, `Google-Extended`, `CCBot`, `Bytespider`, `Applebot-Extended`, `Meta-ExternalAgent`.

In `check_robots_ai_crawlers`, `partially_blocked` means root `/` is allowed while one or more subpath `Disallow` rules apply; it counts toward `allowed_count` for root crawlability.

## Scoring Breakdown

`audit_ai_search_readiness` computes a `0..100` score and maps it to grades: `A+` (90+), `A` (80–89), `B` (70–79), `C` (55–69), `D` (40–54), `F` (<40).

| Signal | Max Points | Rule |
| --- | ---: | --- |
| AI crawlers allowed on `/` | 30 | `round((allowed / 12) * 30)` (half-up) |
| Valid `/llms.txt` | 20 | Plain text/Markdown, non-empty, not an HTML soft-404 |
| Valid `/llms-full.txt` | 5 | Plain text/Markdown, non-empty, not an HTML soft-404 |
| Valid `/sitemap.xml` | 15 | XML `<urlset>` or `<sitemapindex>` with no DTD/ENTITY |
| Schema.org JSON-LD | 15 | At least one valid `@type` found in `application/ld+json` |
| Meta description | 5 | `<meta name="description">` with at least 15 characters |
| OpenGraph | 5 | `<meta property="og:title">` present |
| Canonical URL | 5 | `<link rel="canonical">` present |
| **Total** | **100** | |

## Local `stdio` vs Hosted Remote MCP, x402, Apify & Automation Packages

Use this free MIT server for interactive single-domain and small-batch (`<=10` domains) GEO audits in Claude or Cursor. When you need bulk agency audits across hundreds of prospect or client domains, unattended cron schedules, stateful `onlyNew` / score-regression alerting, bulk CSV/JSON exports, or Slack/Teams/CRM/n8n webhook alerts:

| Option | Pricing | What You Get |
| --- | --- | --- |
| **Local `stdio` MCP (this repo)** | `$0` (MIT, zero keys) | Interactive `robots.txt` (12 AI bots), `/llms.txt`, `/sitemap.xml` & Schema.org audits (`<=10` domains/call) inside Claude Desktop or Cursor |
| **Zero-Auth Instant Remote MCP & x402 Catalog (Base USDC)** | `$0` MCP preview · `$0.005–$0.01/call` Base USDC (`eip155:8453`, zero API key) | **15 live hosted tools** (Healthy on Glama & Official MCP Registry `v1.24.0`) at [vimplement-tools.pages.dev/api/mcp](https://vimplement-tools.pages.dev/api/mcp) ([Quickstart](https://vimplement-tools.pages.dev/mcp-server/)) covering SEC EDGAR, Federal Register, OpenFDA, CISA KEV, OFAC, SAM.gov, EU TED, ATS Jobs, Markets, Shopify & Brreg · **15 x402 endpoints** (OpenAPI 3.0.3): [x402 Docs](https://vimplement-tools.pages.dev/x402/) · [OpenAPI 3.0.3](https://vimplement-tools.pages.dev/api/x402/openapi.json) · [`/.well-known/x402`](https://vimplement-tools.pages.dev/.well-known/x402) |
| **Hosted Apify PPE Actor** | `$2 / 1,000` domains (Gold `$1.20/1k` · `$0.00005` start · `$5/mo` free credit, `$0` idle) | [AI Search (GEO) & `llms.txt` Readiness Auditor](https://apify.com/vimplement/ai-search-geo-llms-txt-readiness-auditor) — bulk concurrent domain audits (`$0` for unreachable sites), cron schedules, CSV/JSON datasets & webhooks |
| **Live Browser Checker, Guide & n8n** | `$0` (no signup / MIT JSON) | [Live AI Search (GEO) Checker](https://vimplement-tools.pages.dev/ai-search-checker/) · [Guide: AI Search (GEO) & `/llms.txt` Audit Checklist (2026)](https://vimplement-tools.pages.dev/guides/ai-search-geo-llms-txt-audit-checklist-2026/) · [n8n Workflow #04](https://vimplement-tools.pages.dev/n8n-templates/) |
| **Done-For-You 48-Hour Automation Packages** | `$499–$1,499` fixed (`$299` single-pipeline starter, `$0` retainer) | [Done-For-You 48-Hour n8n / Slack / CRM Automation Packages](https://vimplement-tools.pages.dev/automation-packages/) · [GEO quick setup (`$299`) into Slack, Teams, HubSpot, Clay, Sheets, or n8n](https://vimplement-tools.pages.dev/dfy-setup/?preset=geo) |

### Zero-Auth Instant Remote MCP (`15` Live Tools) & x402 Base USDC Pay-Per-Call

Alongside the hosted AI Search (GEO) Apify Actor above, you can connect directly to our hosted **15-tool Streamable HTTP Remote MCP** (Healthy on Glama & Official MCP Registry `v1.24.0`, zero API key required — see [MCP Server Quickstart](https://vimplement-tools.pages.dev/mcp-server/)):

```bash
claude mcp add --transport http vimplement-live https://vimplement-tools.pages.dev/api/mcp
```

Cursor / Claude Desktop `mcp.json`: `{"mcpServers": {"vimplement-live": {"url": "https://vimplement-tools.pages.dev/api/mcp"}}}`

Browse all **15 pay-per-call Base Mainnet USDC** (`eip155:8453`, `$0.005–$0.01/call`, zero API keys) companion endpoints at [vimplement-tools.pages.dev/x402/](https://vimplement-tools.pages.dev/x402/), [OpenAPI 3.0.3 Spec](https://vimplement-tools.pages.dev/api/x402/openapi.json), and [`/.well-known/x402`](https://vimplement-tools.pages.dev/.well-known/x402).

## Installation

Run directly with `uvx`:

```bash
uvx --from git+https://github.com/bergvictor/ai-search-geo-mcp-server ai-search-geo-mcp
```

Or install with `pip` inside a virtual environment (Python 3.10+):

```bash
python -m venv .venv
.venv/bin/pip install git+https://github.com/bergvictor/ai-search-geo-mcp-server.git
```

Or run with Docker:

```bash
docker run -i --rm ghcr.io/bergvictor/ai-search-geo-mcp-server:0.1.0
```

## Client Configuration

### Claude Desktop

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ai-search-geo": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/bergvictor/ai-search-geo-mcp-server", "ai-search-geo-mcp"]
    }
  }
}
```

### Cursor

Add to `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global):

```json
{
  "mcpServers": {
    "ai-search-geo": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/bergvictor/ai-search-geo-mcp-server", "ai-search-geo-mcp"]
    }
  }
}
```

### Docker (Claude Desktop / Cursor)

```json
{
  "mcpServers": {
    "ai-search-geo": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "ghcr.io/bergvictor/ai-search-geo-mcp-server:0.1.0"]
    }
  }
}
```

## Security and Read-Only Scope

- **Read-only only:** No authentication, write operations, or bypassing of paywalls, CAPTCHAs, or bot walls.
- **SSRF protection:** Rejects non-`http(s)` schemes, credentials, non-standard ports, `localhost`, `.local`/`.internal`/`.localdomain` hostnames, single-label hosts, raw non-public IP literals (private, loopback, link-local, reserved, multicast, unspecified, including IPv4-mapped IPv6), and domains resolving to non-public IPs. Every redirect hop is validated against the same guard (max 5 redirects).
- **XXE and DTD defense:** Rejects `/sitemap.xml` payloads containing `<!DOCTYPE` or `<!ENTITY` declarations (UTF-8/UTF-16/UTF-32) and uses regex tag counting instead of `xml.etree.ElementTree`.
- **Body size cap & retries:** Streams every response with a strict 2 MB decoded body limit (checking both `Content-Length` and streamed bytes), a 12-second timeout, and a single polite retry on HTTP `429` honoring `Retry-After` (capped at 3 seconds).

See [SECURITY.md](SECURITY.md) for vulnerability reporting.

## Development

```bash
git clone https://github.com/bergvictor/ai-search-geo-mcp-server.git
cd ai-search-geo-mcp-server
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -v
```

## Related Tools & Guides

- Free `/llms.txt` & `robots.txt` generator: [vimplement-tools.pages.dev/guides/llms-txt-generator](https://vimplement-tools.pages.dev/guides/llms-txt-generator/)
- B2B Lead Enrichment & RAG API suite overview: [vimplement-tools.pages.dev/b2b-lead-enrichment-rag-api](https://vimplement-tools.pages.dev/b2b-lead-enrichment-rag-api/)
- Done-For-You 48-Hour n8n / Slack / CRM Automation Packages (`$499–$1,499`): [vimplement-tools.pages.dev/automation-packages](https://vimplement-tools.pages.dev/automation-packages/)
- Zero-Auth 15-tool Remote MCP Quickstart & 22-tool hosted MCP toolkit (`v1.24.0` on Official MCP Registry & Glama): [vimplement-tools.pages.dev/mcp-server](https://vimplement-tools.pages.dev/mcp-server/) · [github.com/bergvictor/vimplement-mcp-toolkit](https://github.com/bergvictor/vimplement-mcp-toolkit)

## License

[MIT](LICENSE)
