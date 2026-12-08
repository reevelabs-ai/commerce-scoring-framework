"""REST channel — a dependency-free WSGI app over ``ScoringService``.

Runs on the stdlib server (``csf serve``) for development, or under any WSGI
server in production (``gunicorn 'commerce_scoring.channels.rest:create_app()'``).

Routes (JSON in, JSON out)::

    GET    /v1/health
    GET    /v1/metrics
    POST   /v1/score/dimensions                  stateless, bare dimension bags
    POST   /v1/score/documents                   stateless, item + enrichment documents
    GET    /v1/catalogs
    POST   /v1/catalogs                          {catalog_id?, schema, scoring, metrics}
    GET    /v1/catalogs/{id}
    DELETE /v1/catalogs/{id}
    POST   /v1/catalogs/{id}/items               [item documents]
    POST   /v1/catalogs/{id}/enrichments         {documents: [...], review_state?, batch_label?}
    POST   /v1/catalogs/{id}/review              {state, activity_id?, item_ids?}
    POST   /v1/catalogs/{id}/score               {metrics?, phases?, post_view?, options?}
    GET    /v1/catalogs/{id}/runs/{run_id}

Errors are ``{"error": {"code", "message", "details"?}}`` with the status of the
``CSFError`` raised by the service. The app adds no authentication: deploy it
behind your gateway / auth proxy.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Callable, Iterable, List, Optional, Tuple

from .. import __version__
from ..service import CSFError, NotFoundError, ScoringService, ValidationError

log = logging.getLogger(__name__)

_STATUS = {200: "200 OK", 201: "201 Created", 204: "204 No Content", 400: "400 Bad Request",
           404: "404 Not Found", 405: "405 Method Not Allowed", 409: "409 Conflict",
           413: "413 Payload Too Large", 415: "415 Unsupported Media Type",
           500: "500 Internal Server Error"}

Handler = Callable[..., Tuple[int, object]]


class PayloadTooLarge(CSFError):
    code = "payload_too_large"
    status = 413


class RestApp:
    """WSGI callable. Routing table maps (method, path regex) -> service call."""

    def __init__(self, service: Optional[ScoringService] = None, *,
                 max_body_bytes: int = 20 * 1024 * 1024):
        self.service = service or ScoringService()
        self.max_body = max_body_bytes
        s = self.service
        seg = r"([A-Za-z0-9._\-]{1,128})"
        self.routes: List[Tuple[str, "re.Pattern[str]", Handler]] = [
            ("GET", re.compile(r"/v1/health"), lambda b: (200, {"status": "ok",
                                                                 "version": __version__})),
            ("GET", re.compile(r"/v1/metrics"), lambda b: (200, {"metrics": s.list_metrics()})),
            ("POST", re.compile(r"/v1/score/dimensions"), lambda b: (200, s.score_dimensions(b))),
            ("POST", re.compile(r"/v1/score/documents"), lambda b: (200, s.score_documents(b))),
            ("GET", re.compile(r"/v1/catalogs"), lambda b: (200, {"catalogs": s.list_catalogs()})),
            ("POST", re.compile(r"/v1/catalogs"), lambda b: (201, s.create_catalog(b))),
            ("GET", re.compile(rf"/v1/catalogs/{seg}"),
             lambda b, c: (200, s.describe_catalog(c))),
            ("DELETE", re.compile(rf"/v1/catalogs/{seg}"), self._delete),
            ("POST", re.compile(rf"/v1/catalogs/{seg}/items"),
             lambda b, c: (201, s.add_items(c, b))),
            ("POST", re.compile(rf"/v1/catalogs/{seg}/enrichments"), self._enrichments),
            ("POST", re.compile(rf"/v1/catalogs/{seg}/review"),
             lambda b, c: (200, s.review(c, b))),
            ("POST", re.compile(rf"/v1/catalogs/{seg}/score"),
             lambda b, c: (200, s.score_catalog(c, b))),
            ("GET", re.compile(rf"/v1/catalogs/{seg}/runs/{seg}"),
             lambda b, c, r: (200, s.get_run(c, r))),
        ]

    def _delete(self, body, cid):
        self.service.delete_catalog(cid)
        return 204, None

    def _enrichments(self, body, cid):
        if isinstance(body, list):
            body = {"documents": body}
        if not isinstance(body, dict):
            raise ValidationError("body must be a list or {documents: [...]}")
        return 200, self.service.add_enrichments(
            cid, body.get("documents"), review_state=body.get("review_state", "PROPOSED"),
            batch_label=str(body.get("batch_label", "enrichment")))

    # ------------------------------------------------------------------ WSGI
    def __call__(self, environ, start_response) -> Iterable[bytes]:
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/").rstrip("/") or "/"
        try:
            status, payload = self.dispatch(method, path, environ)
        except CSFError as e:
            status, payload = e.status, e.to_dict()
        except Exception:                                  # never leak internals
            log.exception("unhandled error on %s %s", method, path)
            status, payload = 500, {"error": {"code": "internal_error",
                                              "message": "internal server error"}}
        body = b"" if payload is None else json.dumps(payload, default=str).encode()
        headers = [("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
        start_response(_STATUS.get(status, f"{status} Error"), headers)
        return [body]

    def dispatch(self, method: str, path: str, environ) -> Tuple[int, object]:
        allowed = []
        for m, rx, handler in self.routes:
            match = rx.fullmatch(path)
            if not match:
                continue
            if m != method:
                allowed.append(m)
                continue
            body = self._body(environ) if method in ("POST", "PUT", "PATCH") else None
            return handler(body, *match.groups())
        if allowed:
            raise _MethodNotAllowed(f"{method} not allowed; use {sorted(set(allowed))}")
        raise NotFoundError(f"no route for {path}")

    def _body(self, environ):
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            raise ValidationError("invalid Content-Length") from None
        if length > self.max_body:
            raise PayloadTooLarge(f"body exceeds {self.max_body} bytes")
        ctype = (environ.get("CONTENT_TYPE") or "application/json").split(";")[0].strip()
        if length and ctype not in ("application/json", ""):
            raise _UnsupportedMedia("Content-Type must be application/json")
        raw = environ["wsgi.input"].read(length) if length else b""
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (ValueError, UnicodeDecodeError) as e:
            raise ValidationError(f"invalid JSON body: {e}") from None


class _MethodNotAllowed(CSFError):
    code = "method_not_allowed"
    status = 405


class _UnsupportedMedia(CSFError):
    code = "unsupported_media_type"
    status = 415


def create_app(service: Optional[ScoringService] = None, **kw) -> RestApp:
    return RestApp(service, **kw)


def serve(host: str = "127.0.0.1", port: int = 8080,
          service: Optional[ScoringService] = None) -> None:  # pragma: no cover - blocking
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer, make_server

    class _Threaded(ThreadingMixIn, WSGIServer):
        daemon_threads = True

    app = create_app(service)
    with make_server(host, port, app, server_class=_Threaded) as httpd:
        print(f"csf REST API on http://{host}:{port}/v1  (Ctrl-C to stop)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
