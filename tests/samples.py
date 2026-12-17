"""Synthetic fixtures for development only. Every call returns fresh objects."""
import json
from pathlib import Path

from shared.contracts import Catalog, Request, Response

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name):
    return json.loads((FIXTURES / f"synthetic_{name}.json").read_text(encoding="utf-8"))


def sample_catalog() -> Catalog:
    return _read("catalog")


def sample_request() -> Request:
    return _read("request")


def sample_response() -> Response:
    return _read("response")


def fixed_rank(catalog: Catalog, request: Request) -> Response:
    """Example reply for UI wiring with the street-call fixture."""
    return sample_response()
