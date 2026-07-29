"""Unit tests for the pure helpers and async plumbing of the 2c8 MCP server.

These tests exercise the logic that does not require a live backend: value
coercion, localization, OpenAPI parsing, path resolution, business scoring,
response serialization, the shared HTTP client and the parallelized process
graph loader (with the network calls stubbed out).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os

import httpx
import pytest

import server


# --------------------------------------------------------------------------- #
# Value coercion / text helpers
# --------------------------------------------------------------------------- #


def test_coerce_query_value_scalars_and_collections():
    assert server._coerce_query_value(True) == "true"
    assert server._coerce_query_value(False) == "false"
    assert server._coerce_query_value(5) == "5"
    assert server._coerce_query_value([1, 2, 3]) == "1,2,3"
    assert server._coerce_query_value(("a", "b")) == "a,b"
    assert server._coerce_query_value([True, "x"]) == "true,x"


def test_normalize_text():
    assert server._normalize_text(None) == ""
    assert server._normalize_text("  Hello   World  ") == "hello world"


def test_dedupe_preserving_order():
    assert server._dedupe_preserving_order(["a", "b", "a", "c", "b"]) == ["a", "b", "c"]


def test_looks_like_uuid():
    assert server._looks_like_uuid("12345678-1234-5678-1234-567812345678")
    assert not server._looks_like_uuid("not-a-uuid")
    assert not server._looks_like_uuid("")


def test_as_int():
    assert server._as_int("5") == 5
    assert server._as_int(None) == 0
    assert server._as_int("nope") == 0
    assert server._as_int(None, 7) == 7
    assert server._as_int(3.9) == 3


def test_localized_text():
    assert server._localized_text("not-a-dict") is None
    assert server._localized_text({}) is None

    english_only = {"en": {"title": "Hello", "translated": False}}
    assert server._localized_text(english_only) == "Hello"
    # No translated entry for a German preference falls back to the first entry.
    assert server._localized_text(english_only, "de") == "Hello"

    bilingual = {
        "en": {"title": "Hello", "translated": False},
        "de": {"title": "Hallo", "translated": True},
    }
    assert server._localized_text(bilingual) == "Hello"
    assert server._localized_text(bilingual, "de") == "Hallo"


# --------------------------------------------------------------------------- #
# URL / header construction (environment dependent)
# --------------------------------------------------------------------------- #


def test_backend_base_url_variants(monkeypatch):
    monkeypatch.delenv("TWO_C8_BASE_URL", raising=False)
    assert server._backend_base_url() == "https://developer.2c8.com/mt-backend"

    monkeypatch.setenv("TWO_C8_BASE_URL", "https://x.2c8.com")
    assert server._backend_base_url() == "https://x.2c8.com/mt-backend"

    monkeypatch.setenv("TWO_C8_BASE_URL", "https://x.2c8.com/")
    assert server._backend_base_url() == "https://x.2c8.com/mt-backend"

    monkeypatch.setenv("TWO_C8_BASE_URL", "https://x.2c8.com/api/v1")
    assert server._backend_base_url() == "https://x.2c8.com/mt-backend"

    monkeypatch.setenv("TWO_C8_BASE_URL", "https://x.2c8.com/mt-backend")
    assert server._backend_base_url() == "https://x.2c8.com/mt-backend"


def test_build_api_url_and_openapi_url(monkeypatch):
    monkeypatch.setenv("TWO_C8_BASE_URL", "https://x.2c8.com")
    assert server._build_api_url("/foo") == "https://x.2c8.com/mt-backend/foo"
    assert server._build_api_url("foo") == "https://x.2c8.com/mt-backend/foo"
    assert server._openapi_url() == "https://x.2c8.com/mt-backend/api/v1/openapi.yaml"


def test_build_headers(monkeypatch):
    monkeypatch.delenv("TWO_C8_API_KEY", raising=False)
    assert server._build_headers() == {"Accept": "application/json"}

    monkeypatch.setenv("TWO_C8_API_KEY", "  secret-key  ")
    headers = server._build_headers()
    assert headers["x-api-key"] == "secret-key"
    assert headers["Accept"] == "application/json"


# --------------------------------------------------------------------------- #
# OpenAPI schema parsing
# --------------------------------------------------------------------------- #


SCHEMA = {
    "paths": {
        "/a": {"get": {"operationId": "opA", "tags": ["T2"], "summary": "s"}},
        "/b": {"get": {"operationId": "opB", "tags": ["T1"]}},
        "/c": {"post": {"operationId": "opC"}},
    }
}


def test_iter_get_operations_skips_non_get_and_sorts():
    ops = server._iter_get_operations(SCHEMA)
    assert [op["operation_id"] for op in ops] == ["opB", "opA"]  # sorted by tag then path


def test_find_operation():
    assert server._find_operation(SCHEMA, "opA")["path"] == "/a"
    with pytest.raises(ValueError):
        server._find_operation(SCHEMA, "does-not-exist")


def test_collect_parameters():
    path_item = {
        "parameters": [
            {"name": "repositoryId", "in": "path", "required": True, "schema": {"type": "string"}}
        ]
    }
    operation = {
        "parameters": [
            {"name": "projection", "in": "query", "schema": {"type": "string", "enum": ["ALL"]}}
        ]
    }
    params = server._collect_parameters(path_item, operation)
    assert params[0] == {
        "name": "repositoryId",
        "in": "path",
        "required": True,
        "description": "",
        "type": "string",
        "format": None,
        "enum": None,
        "default": None,
    }
    assert params[1]["name"] == "projection"
    assert params[1]["required"] is False
    assert params[1]["enum"] == ["ALL"]


def test_resolve_path_encodes_and_requires_params():
    operation = {
        "path": "/repositories/{repositoryId}/models/{modelId}",
        "parameters": [
            {"name": "repositoryId", "in": "path", "required": True},
            {"name": "modelId", "in": "path", "required": True},
        ],
    }
    resolved = server._resolve_path(operation, {"repositoryId": "r 1", "modelId": "m1"})
    assert resolved == "/repositories/r%201/models/m1"

    with pytest.raises(ValueError):
        server._resolve_path(operation, {"repositoryId": "r1"})


# --------------------------------------------------------------------------- #
# Business helpers
# --------------------------------------------------------------------------- #


def test_guess_business_domains():
    assert server._guess_business_domains("supplier purchase procure") == ["procurement"]
    assert server._guess_business_domains("nothing relevant here") == []


def test_process_title_fallbacks():
    assert server._process_title({"titles": {"en": {"title": "Order", "translated": False}}}) == "Order"
    assert server._process_title({"alternativeId": "OP"}) == "OP"
    assert server._process_title({"uuid": "u1"}) == "u1"
    # No title/alternativeId/uuid must never return None (sort keys stay strings).
    assert server._process_title({}) == ""


def test_score_process_model():
    model = {
        "titles": {"en": {"title": "Create Supplier", "translated": False}},
        "alternativeId": "CS",
        "prefix": "P",
    }
    score, kw = server._score_process_model(model, query="Create Supplier", domain=None, preferred_language="en")
    assert score == 12 and kw == []

    score, _ = server._score_process_model(model, query="supplier", domain=None, preferred_language="en")
    assert score == 7

    score, kw = server._score_process_model(model, query=None, domain="procurement", preferred_language="en")
    assert kw == ["supplier"] and score == 3

    score, _ = server._score_process_model(model, query=None, domain=None, preferred_language="en")
    assert score == 1

    score, _ = server._score_process_model(model, query="unrelated", domain=None, preferred_language="en")
    assert score == 0


# --------------------------------------------------------------------------- #
# Response serialization & JSON extraction
# --------------------------------------------------------------------------- #


def _response(content_type: str, **kwargs) -> httpx.Response:
    request = httpx.Request("GET", "https://x.2c8.com/mt-backend/thing")
    return httpx.Response(200, headers={"content-type": content_type}, request=request, **kwargs)


def test_serialize_response_json():
    out = server._serialize_response(_response("application/json", json={"a": 1}))
    assert out["ok"] is True
    assert out["status_code"] == 200
    assert out["content_type"] == "application/json"
    assert out["data"] == {"a": 1}


def test_serialize_response_text_truncation():
    out = server._serialize_response(_response("text/plain", text="hello"))
    assert out["text"] == "hello"
    assert out["truncated"] is False

    out = server._serialize_response(_response("text/plain", text="x" * 20), max_text_chars=5)
    assert out["text"] == "xxxxx"
    assert out["truncated"] is True


def test_serialize_response_json_truncation():
    big = '{"items": [' + ",".join(["0"] * 1000) + "]}"

    # Without a limit the full data object comes through (internal-call behavior).
    out = server._serialize_response(_response("application/json", text=big))
    assert "data" in out and "data_truncated" not in out

    # With a limit the body is replaced by a bounded preview.
    out = server._serialize_response(
        _response("application/json", text=big), max_json_chars=50, max_text_chars=10
    )
    assert out["data_truncated"] is True
    assert out["data_size_chars"] == len(big)
    assert "data" not in out
    assert out["text"] == big[:10]
    assert out["truncated"] is True


def test_serialize_response_binary():
    payload = b"\x00\x01\x02"
    out = server._serialize_response(_response("application/octet-stream", content=payload))
    assert out["binary_length"] == 3
    assert "base64" not in out

    out = server._serialize_response(
        _response("application/octet-stream", content=payload), include_binary_base64=True
    )
    assert out["base64"] == base64.b64encode(payload).decode("ascii")


def test_require_json_result():
    assert server._require_json_result({"result": {"ok": True, "data": {"x": 1}}}, "ctx") == {"x": 1}

    with pytest.raises(RuntimeError) as excinfo:
        server._require_json_result(
            {"result": {"ok": False, "status_code": 401, "data": {"message": "nope"}}}, "ctx"
        )
    assert "401" in str(excinfo.value) and "nope" in str(excinfo.value)

    with pytest.raises(RuntimeError):
        server._require_json_result({"result": {"ok": True}}, "ctx")


# --------------------------------------------------------------------------- #
# Local .env loader
# --------------------------------------------------------------------------- #


def test_load_local_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text(
        'ENV_TEST_KEY="abc"\n# a comment\nENV_TEST_WRAPPED=part1\npart2\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV_TEST_KEY", raising=False)
    monkeypatch.delenv("ENV_TEST_WRAPPED", raising=False)

    server._load_local_env()

    assert os.environ["ENV_TEST_KEY"] == "abc"
    assert os.environ["ENV_TEST_WRAPPED"] == "part1part2"


def test_load_local_env_warns_on_continuation(tmp_path, monkeypatch, caplog):
    env_file = tmp_path / ".env"
    env_file.write_text("ENV_WARN_KEY=part1\npart2\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV_WARN_KEY", raising=False)

    with caplog.at_level(logging.WARNING, logger="2c8-mcp"):
        server._load_local_env()

    assert os.environ["ENV_WARN_KEY"] == "part1part2"
    assert "continuation" in caplog.text.lower()


# --------------------------------------------------------------------------- #
# OpenAPI schema cache (lock + TTL, network stubbed)
# --------------------------------------------------------------------------- #


def test_openapi_schema_caches_and_respects_ttl(monkeypatch):
    calls = {"n": 0}
    yaml_body = "paths:\n  /a:\n    get:\n      operationId: opA\n"

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, headers={"content-type": "application/yaml"}, text=yaml_body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def fake_get_client():
        return client

    fake_now = {"t": 100.0}
    monkeypatch.setattr(server, "_get_http_client", fake_get_client)
    monkeypatch.setattr(server, "_OPENAPI_CACHE", None)
    monkeypatch.setattr(server, "_OPENAPI_CACHE_AT", None)
    monkeypatch.setattr(server, "_OPENAPI_CACHE_TTL", 1000.0)
    monkeypatch.setattr(server.time, "monotonic", lambda: fake_now["t"])

    async def _run():
        first = await server._get_openapi_schema()
        second = await server._get_openapi_schema()  # within TTL → served from cache
        assert first == second
        assert calls["n"] == 1

        fake_now["t"] = 100.0 + 2000.0  # advance past the TTL → refetch
        await server._get_openapi_schema()
        assert calls["n"] == 2

        await client.aclose()

    asyncio.run(_run())


# --------------------------------------------------------------------------- #
# Shared HTTP client
# --------------------------------------------------------------------------- #


def test_get_http_client_is_singleton():
    async def _run():
        server._HTTP_CLIENT = None
        first = await server._get_http_client()
        second = await server._get_http_client()
        assert first is second
        await first.aclose()
        # A closed client is transparently replaced on the next request.
        third = await server._get_http_client()
        assert third is not first
        await third.aclose()
        server._HTTP_CLIENT = None

    asyncio.run(_run())


# --------------------------------------------------------------------------- #
# Parallelized process graph loader (network stubbed)
# --------------------------------------------------------------------------- #


def test_load_process_graph_parallel(monkeypatch):
    model = {
        "uuid": "m1",
        "titles": {"en": {"title": "Order Process", "translated": False}},
        "alternativeId": "OP",
        "prefix": "P1",
    }
    pages = {
        "getDescriptions": [{"content": {"en": {"text": "A description", "translated": False}}}],
        "listVertices": [
            {"uuid": "v1", "titles": {"en": {"title": "Start", "translated": False}}, "x": 0, "y": 0, "symbol": {"uuid": "s1"}},
            {"uuid": "v2", "titles": {"en": {"title": "Do Work", "translated": False}}, "x": 0, "y": 10, "symbol": {"uuid": "s1"}},
        ],
        "getEdges": [
            {"uuid": "e1", "fromVertex": "v1", "toVertex": "v2", "edgeType": "FLOW", "labels": {}},
        ],
    }
    symbols = {"s1": {"uuid": "s1", "objectType": "ACTIVITY", "titles": {}}}

    async def fake_execute(operation_id, *, path_params=None, query_params=None, include_binary_base64=False):
        if operation_id == "getModel":
            return {"result": {"ok": True, "data": model}}
        if operation_id == "getSymbol":
            return {"result": {"ok": True, "data": symbols[path_params["symbolId"]]}}
        raise AssertionError(f"unexpected operation {operation_id}")

    async def fake_paginate(operation_id, *, path_params=None, query_params=None, max_items=500, page_size=100):
        return {"data": pages[operation_id]}

    monkeypatch.setattr(server, "_execute_get_operation", fake_execute)
    monkeypatch.setattr(server, "_paginate_get_operation", fake_paginate)

    graph = asyncio.run(server._load_process_graph("r1", "m1"))

    assert graph["descriptions"] == ["A description"]
    assert len(graph["transitions"]) == 1
    transition = graph["transitions"][0]
    assert transition["from"] == "Start" and transition["to"] == "Do Work"
    assert graph["ascii_flow"].startswith("Order Process")
    assert any(activity["title"] == "Start" for activity in graph["ordered_activities"])
