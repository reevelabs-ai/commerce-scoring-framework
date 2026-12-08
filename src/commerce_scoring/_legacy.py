"""Import-path shims for the pre-2.1 score names (pss, pas, pps, ehs).

``commerce_scoring.algorithms.pss`` and friends still import, warn once, and
forward every attribute to the renamed module, translating old identifiers
(``PSSEngine`` -> ``RVIEngine``, ``estimate_pss_pre`` -> ``estimate_rvi_pre``,
``enrichment_headroom_score`` -> ``expected_visibility_gain``, ...).
Removed in the next major version.
"""
from __future__ import annotations

import importlib
import re
import warnings

_PHRASES = (
    ("ProductAnswerabilityResult", "QuestionAnswerabilityResult"),
    ("ProductAnswerabilityAPI", "QuestionAnswerabilityAPI"),
    ("enrichment_headroom_score", "expected_visibility_gain"),
    ("persuasion_score", "persuasion_cue_coverage"),
)
_TOKENS = (
    (re.compile(r"(?<![A-Z])PSS(?![a-z])"), "RVI"),
    (re.compile(r"(?<![A-Z])PAS(?![a-zS])"), "QAI"),
    (re.compile(r"(?<![A-Z])PPS(?![a-z])"), "PCC"),
    (re.compile(r"(?<![A-Z])EHS(?![a-z])"), "EVG"),
    (re.compile(r"(?<![a-z])pss(?![a-z])"), "rvi"),
    (re.compile(r"(?<![a-z])pas(?![a-z])"), "qai"),
    (re.compile(r"(?<![a-z])pps(?![a-z])"), "pcc"),
    (re.compile(r"(?<![a-z])ehs(?![a-z])"), "evg"),
)


def translate(name: str) -> str:
    """Map a pre-2.1 identifier to its current spelling."""
    for old, new in _PHRASES:
        name = name.replace(old, new)
    for rx, new in _TOKENS:
        name = rx.sub(new, name)
    return name


def install(old_module: str, new_module: str, namespace: dict) -> None:
    """Turn ``namespace`` (the shim module's globals) into a forwarding alias."""
    warnings.warn(f"{old_module} is deprecated; import {new_module} instead",
                  DeprecationWarning, stacklevel=3)
    target = importlib.import_module(new_module)

    def __getattr__(name: str):
        try:
            return getattr(target, translate(name))
        except AttributeError:
            raise AttributeError(f"module {old_module!r} has no attribute {name!r}") from None

    def __dir__():
        return sorted(set(dir(target)))

    namespace["__getattr__"] = __getattr__
    namespace["__dir__"] = __dir__
