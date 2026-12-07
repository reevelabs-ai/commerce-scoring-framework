"""Make ``src/`` and ``tests/`` importable without installing the package,
and expose the synthetic ``examples/`` data as fixtures."""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXAMPLES = os.path.join(ROOT, "examples")
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)


def _example(name):
    with open(os.path.join(EXAMPLES, name), encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def examples_dir():
    return EXAMPLES


@pytest.fixture
def example_profile():
    return _example("profile.json")


@pytest.fixture
def example_items():
    return _example("items.json")


@pytest.fixture
def example_enrichments():
    return _example("enrichments.json")


@pytest.fixture
def example_pairs():
    return _example("pairs.json")
