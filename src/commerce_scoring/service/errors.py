"""Channel-neutral errors. Every channel maps ``CSFError`` to its own idiom
(an exit code for the CLI, an HTTP status + JSON body for REST)."""
from __future__ import annotations

from typing import Any, Optional


class CSFError(Exception):
    code = "internal_error"
    status = 500

    def __init__(self, message: str, *, details: Optional[Any] = None):
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict:
        body = {"code": self.code, "message": self.message}
        if self.details is not None:
            body["details"] = self.details
        return {"error": body}


class ValidationError(CSFError):
    code = "invalid_request"
    status = 400


class NotFoundError(CSFError):
    code = "not_found"
    status = 404


class ConflictError(CSFError):
    code = "conflict"
    status = 409
