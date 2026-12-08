# Security Policy

## Supported versions

| Version | Supported |
|---------|-----------|
| 2.x     | ✅        |
| < 2.0   | ❌        |

## Reporting a vulnerability

Please **do not** open a public issue. Use GitHub's
[private vulnerability reporting](https://github.com/reevelabs-ai/commerce-scoring-framework/security/advisories/new)
or email **reevelabs1@gmail.com**. We aim to acknowledge reports within
3 business days and to ship a fix or mitigation within 30 days.

## Deployment notes

* The bundled REST app (`csf serve`, `commerce_scoring.channels.rest`) has **no
  authentication or TLS**. It binds to `127.0.0.1` by default. In production run
  it under a WSGI server behind your API gateway / auth proxy.
* Request bodies are capped (20 MB by default, `max_body_bytes`) and record
  counts per request are capped (`ScoringService(max_items_per_request=...)`).
* Local-file ingestion (`load_files`) is deliberately **not** exposed over
  REST; network clients send documents instead.
* Unhandled errors return a generic 500 body; details go to the server log only.
* Catalog data is held in memory by default. Treat scoring reports as
  containing your catalog content.
