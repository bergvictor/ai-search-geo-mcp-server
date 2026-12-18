# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| 0.1.x   | Yes       |

## Scope and Protections

This server performs strictly read-only HTTP GET requests to public web endpoints (`/`, `/robots.txt`, `/llms.txt`, `/llms-full.txt`, and `/sitemap.xml`) for caller-supplied public domains or URLs. It requires no API keys or credentials, performs no write operations, and does not bypass authentication, paywalls, CAPTCHAs, or bot protection.

- **SSRF protection:** Targets must use `http` or `https` (bare domains default to `https`) with no credentials or non-standard ports. Hostnames matching `localhost`, `.localhost`, `.local`, `.internal`, or `.localdomain`, single-label hosts, raw IP literals in private/loopback/link-local/reserved/multicast/unspecified/non-global ranges (including IPv4-mapped IPv6), and domains whose DNS resolution returns any non-public IP address are rejected. Every redirect hop is validated against the same guard (max 5 redirects).
- **XXE and DTD defense:** `/sitemap.xml` responses are checked for `<!DOCTYPE` and `<!ENTITY` declarations (case-insensitive) across raw bytes and decoded UTF-8/UTF-16/UTF-32 text and inspected with lightweight regex counting rather than `xml.etree.ElementTree`.
- **Response size cap:** Every response is streamed with a strict 2 MB maximum decoded body size and aborted immediately if `Content-Length` or streamed bytes exceed the limit.
- **Rate-limit etiquette:** Requests use a 12-second timeout, a descriptive `User-Agent`, and at most one retry on HTTP `429` honoring `Retry-After` (capped at 3 seconds).

## Reporting a Vulnerability

If you discover a security vulnerability, please email victor.berg@vimplement.com with reproduction details instead of opening a public issue. Reports are acknowledged within 48 hours.
