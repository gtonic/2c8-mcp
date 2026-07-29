"""2c8 MCP Server - wraps the 2c8 MT backend REST API using FastMCP."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx
import yaml
from fastmcp import FastMCP

logger = logging.getLogger("2c8-mcp")


def _load_local_env() -> None:
    """Load a local .env file without overriding already exported variables.

    This parser is intentionally tolerant and joins continuation lines onto the
    previous key. That makes it resilient to accidentally wrapped API keys.
    """

    candidates = [Path.cwd() / ".env", Path(__file__).resolve().with_name(".env")]
    env_path = next((candidate for candidate in candidates if candidate.exists()), None)
    if env_path is None:
        return

    current_key: str | None = None
    parsed: dict[str, str] = {}

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if "=" in stripped:
            key, value = stripped.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
                value = value[1:-1]
            parsed[key] = value
            current_key = key
            continue

        if current_key is not None:
            logger.warning(
                "Joining continuation line onto %r while parsing %s; keep each "
                "value on a single physical line to avoid corrupted values.",
                current_key,
                env_path,
            )
            parsed[current_key] += stripped

    for key, value in parsed.items():
        os.environ.setdefault(key, value)


_load_local_env()

mcp = FastMCP(
    name="2c8 MCP Server",
    instructions=(
        "This MCP server exposes the documented read/query surface of the 2c8 "
        "MT backend REST API. For business-oriented usage, start with "
        "find_business_processes or get_business_process_overview. For raw API "
        "usage, start with list_queryable_data_domains or list_api_operations, "
        "then call call_api_get with the chosen operationId."
    ),
)

_OPENAPI_CACHE: dict[str, Any] | None = None
_OPENAPI_CACHE_AT: float | None = None
_OPENAPI_CACHE_LOCK = asyncio.Lock()
_OPENAPI_CACHE_TTL = float(os.environ.get("TWO_C8_OPENAPI_CACHE_TTL", "3600"))
_HTTP_TIMEOUT = 30
_HTTP_CLIENT: httpx.AsyncClient | None = None
_HTTP_CLIENT_LOCK = asyncio.Lock()
_SYMBOL_FETCH_CONCURRENCY = 8
# Ceiling for the raw call_api_get passthrough so a single huge response cannot
# blow up the client context. Internal calls stay unbounded (max_json_chars=None).
_MAX_JSON_CHARS = 200_000
_DEFAULT_BUSINESS_REPOSITORY = "IFS CLOUD"
_PRIMARY_FLOW_EDGE_TYPES = {"IS_FOLLOWED_BY", "FLOW"}
_IFS_DOMAIN_KEYWORDS: dict[str, list[str]] = {
    "procurement": [
        "supplier",
        "purchase",
        "procure",
        "pricing",
        "invoice",
        "receipt",
        "consignment",
        "qualified supplier",
    ],
    "finance": [
        "invoice",
        "payment",
        "ledger",
        "tax",
        "cash",
        "reconciliation",
        "accounting",
        "financial",
    ],
    "warehouse": [
        "warehouse",
        "inventory",
        "stock",
        "receipt",
        "shipment",
        "delivery",
        "pick",
        "pack",
    ],
    "planning": [
        "planning",
        "forecast",
        "demand",
        "supply",
        "distribution",
        "multi-site",
        "planned",
        "schedule",
    ],
    "customer-management": [
        "customer",
        "sales",
        "order",
        "quote",
        "crm",
        "contract",
        "service request",
    ],
    "service-maintenance": [
        "service",
        "maintenance",
        "equipment",
        "work order",
        "technician",
        "repair",
        "gis",
    ],
    "quality": [
        "quality",
        "inspection",
        "qualified supplier",
        "deviation",
        "compliance",
    ],
    "manufacturing": [
        "manufacturing",
        "production",
        "shop order",
        "routing",
        "operation",
        "bill of material",
    ],
}


def _backend_base_url() -> str:
    """Normalize the configured backend URL to the MT backend root."""

    base_url = os.environ.get("TWO_C8_BASE_URL", "https://developer.2c8.com").rstrip("/")
    if base_url.endswith("/api/v1"):
        base_url = base_url[: -len("/api/v1")]
    if not base_url.endswith("/mt-backend"):
        base_url = f"{base_url}/mt-backend"
    return base_url


def _openapi_url() -> str:
    return f"{_backend_base_url()}/api/v1/openapi.yaml"


def _build_api_url(path: str) -> str:
    return f"{_backend_base_url()}{path if path.startswith('/') else '/' + path}"


def _build_headers() -> dict[str, str]:
    """Build HTTP headers for 2c8 API requests."""

    headers: dict[str, str] = {"Accept": "application/json"}
    api_key = os.environ.get("TWO_C8_API_KEY", "").strip()
    if api_key:
        headers["x-api-key"] = api_key
    return headers


def _coerce_query_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(_coerce_query_value(item) for item in value)
    return str(value)


def _localized_text(mapping: Any, preferred_language: str = "en") -> str | None:
    if not isinstance(mapping, dict):
        return None

    entries: list[tuple[bool, str]] = []
    for value in mapping.values():
        if not isinstance(value, dict):
            continue
        text = value.get("title") or value.get("text")
        if isinstance(text, str) and text.strip():
            entries.append((bool(value.get("translated")), text.strip()))

    if not entries:
        return None

    if preferred_language.lower().startswith("de"):
        translated = next((text for is_translated, text in entries if is_translated), None)
        return translated or entries[0][1]

    untranslated = next((text for is_translated, text in entries if not is_translated), None)
    return untranslated or entries[0][1]


def _normalize_text(value: str | None) -> str:
    return " ".join((value or "").lower().split())


def _dedupe_preserving_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _looks_like_uuid(value: str) -> bool:
    try:
        UUID(str(value))
    except (TypeError, ValueError):
        return False
    return True


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _collect_parameters(path_item: dict[str, Any], operation: dict[str, Any]) -> list[dict[str, Any]]:
    parameters = []
    for parameter in path_item.get("parameters", []) + operation.get("parameters", []):
        parameters.append(
            {
                "name": parameter.get("name"),
                "in": parameter.get("in"),
                "required": bool(parameter.get("required", False)),
                "description": parameter.get("description", ""),
                "type": parameter.get("schema", {}).get("type", "string"),
                "format": parameter.get("schema", {}).get("format"),
                "enum": parameter.get("schema", {}).get("enum"),
                "default": parameter.get("schema", {}).get("default"),
            }
        )
    return parameters


def _iter_get_operations(schema: dict[str, Any]) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []
    for path, path_item in schema.get("paths", {}).items():
        operation = path_item.get("get")
        if operation is None:
            continue
        operations.append(
            {
                "operation_id": operation.get("operationId"),
                "summary": operation.get("summary", ""),
                "description": operation.get("description", ""),
                "path": path,
                "method": "GET",
                "tags": operation.get("tags", []),
                "parameters": _collect_parameters(path_item, operation),
            }
        )

    operations.sort(key=lambda item: (item["tags"][0] if item["tags"] else "", item["path"]))
    return operations


def _find_operation(schema: dict[str, Any], operation_id: str) -> dict[str, Any]:
    for operation in _iter_get_operations(schema):
        if operation["operation_id"] == operation_id:
            return operation
    raise ValueError(f"Unknown GET operationId: {operation_id}")


def _resolve_path(operation: dict[str, Any], path_params: dict[str, Any] | None) -> str:
    path = operation["path"]
    params = path_params or {}
    missing = [
        parameter["name"]
        for parameter in operation["parameters"]
        if parameter["in"] == "path" and parameter["required"] and parameter["name"] not in params
    ]
    if missing:
        missing_values = ", ".join(sorted(missing))
        raise ValueError(f"Missing required path parameters: {missing_values}")

    for name, value in params.items():
        path = path.replace(f"{{{name}}}", quote(str(value), safe=""))

    return path


def _serialize_response(
    response: httpx.Response,
    *,
    include_binary_base64: bool = False,
    max_text_chars: int = 12000,
    max_json_chars: int | None = None,
) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
    payload: dict[str, Any] = {
        "ok": response.is_success,
        "status_code": response.status_code,
        "content_type": content_type or None,
        "url": str(response.request.url),
    }

    if "json" in content_type:
        raw = response.text
        if max_json_chars is not None and len(raw) > max_json_chars:
            # Return a bounded preview instead of a multi-megabyte JSON body.
            payload["data_truncated"] = True
            payload["data_size_chars"] = len(raw)
            payload["text"] = raw[:max_text_chars]
            payload["truncated"] = True
        else:
            try:
                payload["data"] = response.json()
            except ValueError:
                payload["text"] = raw[:max_text_chars]
    elif content_type.startswith("text/") or "xml" in content_type or "yaml" in content_type:
        text = response.text
        payload["text"] = text[:max_text_chars]
        payload["truncated"] = len(text) > max_text_chars
    else:
        payload["binary_length"] = len(response.content)
        if include_binary_base64:
            payload["base64"] = base64.b64encode(response.content).decode("ascii")

    return payload


async def _get_http_client() -> httpx.AsyncClient:
    """Return a lazily-created, shared AsyncClient so connections are reused."""

    global _HTTP_CLIENT
    if _HTTP_CLIENT is None or _HTTP_CLIENT.is_closed:
        async with _HTTP_CLIENT_LOCK:
            if _HTTP_CLIENT is None or _HTTP_CLIENT.is_closed:
                _HTTP_CLIENT = httpx.AsyncClient(timeout=_HTTP_TIMEOUT)
    return _HTTP_CLIENT


async def _request(
    method: str,
    path: str,
    *,
    query_params: dict[str, Any] | None = None,
    include_binary_base64: bool = False,
    max_json_chars: int | None = None,
) -> dict[str, Any]:
    sanitized_query = {
        key: _coerce_query_value(value)
        for key, value in (query_params or {}).items()
        if value is not None
    }

    client = await _get_http_client()
    response = await client.request(
        method=method,
        url=_build_api_url(path),
        headers=_build_headers(),
        params=sanitized_query,
    )
    return _serialize_response(
        response,
        include_binary_base64=include_binary_base64,
        max_json_chars=max_json_chars,
    )


def _openapi_cache_valid() -> bool:
    if _OPENAPI_CACHE is None:
        return False
    if _OPENAPI_CACHE_TTL <= 0:
        return True
    if _OPENAPI_CACHE_AT is None:
        return False
    return (time.monotonic() - _OPENAPI_CACHE_AT) < _OPENAPI_CACHE_TTL


async def _get_openapi_schema() -> dict[str, Any]:
    global _OPENAPI_CACHE, _OPENAPI_CACHE_AT
    if _openapi_cache_valid():
        return _OPENAPI_CACHE
    async with _OPENAPI_CACHE_LOCK:
        # Re-check under the lock so concurrent first callers fetch only once.
        if _openapi_cache_valid():
            return _OPENAPI_CACHE
        client = await _get_http_client()
        response = await client.get(
            _openapi_url(),
            headers={"Accept": "application/yaml, text/yaml, text/plain"},
        )
        response.raise_for_status()
        _OPENAPI_CACHE = yaml.safe_load(response.text)
        _OPENAPI_CACHE_AT = time.monotonic()
    return _OPENAPI_CACHE


async def _execute_get_operation(
    operation_id: str,
    *,
    path_params: dict[str, Any] | None = None,
    query_params: dict[str, Any] | None = None,
    include_binary_base64: bool = False,
    max_json_chars: int | None = None,
) -> dict[str, Any]:
    schema = await _get_openapi_schema()
    operation = _find_operation(schema, operation_id)
    path = _resolve_path(operation, path_params)
    result = await _request(
        "GET",
        path,
        query_params=query_params,
        include_binary_base64=include_binary_base64,
        max_json_chars=max_json_chars,
    )
    return {
        "operation": {
            "operation_id": operation["operation_id"],
            "summary": operation["summary"],
            "path": operation["path"],
            "tags": operation["tags"],
        },
        "result": result,
    }


def _require_json_result(payload: dict[str, Any], context: str) -> Any:
    result = payload.get("result", {})
    if not result.get("ok"):
        detail = ""
        if isinstance(result.get("data"), dict):
            detail = str(result["data"].get("message") or result["data"].get("error") or "")
        elif isinstance(result.get("text"), str):
            detail = result["text"]
        message = f"{context} failed with status {result.get('status_code')}"
        if detail:
            message = f"{message}: {detail}"
        raise RuntimeError(message)
    if "data" not in result:
        raise RuntimeError(f"{context} did not return a JSON body")
    return result["data"]


async def _paginate_get_operation(
    operation_id: str,
    *,
    path_params: dict[str, Any] | None = None,
    query_params: dict[str, Any] | None = None,
    max_items: int = 500,
    page_size: int = 100,
) -> dict[str, Any]:
    collected: list[Any] = []
    total: int | None = None
    next_start_at = _as_int((query_params or {}).get("startAt"), 0)

    while len(collected) < max_items:
        page_query = dict(query_params or {})
        page_query["startAt"] = next_start_at
        page_query["maxResults"] = min(page_size, max_items - len(collected))
        payload = await _execute_get_operation(
            operation_id,
            path_params=path_params,
            query_params=page_query,
        )
        page = _require_json_result(payload, operation_id)
        items = page.get("data", [])
        if not isinstance(items, list):
            raise RuntimeError(f"{operation_id} did not return a paged list payload")
        collected.extend(items)
        total = _as_int(page.get("total"), len(collected))
        if not items or len(collected) >= total:
            break
        next_start_at += len(items)

    return {
        "startAt": 0,
        "maxResults": min(page_size, max_items),
        "total": total if total is not None else len(collected),
        "data": collected[:max_items],
    }


async def _resolve_repository(repository: str | None = None) -> dict[str, Any]:
    repositories = _require_json_result(
        await _execute_get_operation(
            "getRepositories",
            query_params={"maxResults": 200, "projection": "ALL"},
        ),
        "getRepositories",
    ).get("data", [])

    if not repositories:
        raise RuntimeError("No repositories are available for the configured API key")

    if repository is None:
        default_match = next((item for item in repositories if item.get("name") == _DEFAULT_BUSINESS_REPOSITORY), None)
        return default_match or repositories[0]

    needle = _normalize_text(repository)
    exact_match = next(
        (
            item
            for item in repositories
            if str(item.get("uuid")) == repository or _normalize_text(item.get("name")) == needle
        ),
        None,
    )
    if exact_match is not None:
        return exact_match

    partial_match = next(
        (item for item in repositories if needle and needle in _normalize_text(item.get("name"))),
        None,
    )
    if partial_match is not None:
        return partial_match

    raise ValueError(f"Repository not found: {repository}")


def _process_title(model: dict[str, Any], preferred_language: str = "en") -> str:
    return (
        _localized_text(model.get("titles"), preferred_language)
        or model.get("alternativeId")
        or model.get("uuid")
        or ""
    )


def _process_text_blob(model: dict[str, Any], preferred_language: str = "en") -> str:
    parts = [
        _process_title(model, preferred_language),
        str(model.get("alternativeId") or ""),
        str(model.get("prefix") or ""),
    ]
    return _normalize_text(" ".join(part for part in parts if part))


def _guess_business_domains(text: str) -> list[str]:
    blob = _normalize_text(text)
    scored: list[tuple[int, str]] = []
    for domain, keywords in _IFS_DOMAIN_KEYWORDS.items():
        score = sum(1 for keyword in keywords if keyword in blob)
        if score > 0:
            scored.append((score, domain))
    scored.sort(key=lambda item: (-item[0], item[1]))
    if not scored:
        return []
    top_score = scored[0][0]
    return [domain for score, domain in scored if score == top_score]


async def _list_process_models(repository_id: str, max_items: int = 400) -> list[dict[str, Any]]:
    models = await _paginate_get_operation(
        "getModels",
        path_params={"repositoryId": repository_id},
        query_params={"projection": "ALL"},
        max_items=max_items,
        page_size=100,
    )
    return [model for model in models.get("data", []) if model.get("modelType") == "PROCESS_MODEL"]


def _score_process_model(
    model: dict[str, Any],
    *,
    query: str | None,
    domain: str | None,
    preferred_language: str,
) -> tuple[int, list[str]]:
    title = _process_title(model, preferred_language)
    blob = _process_text_blob(model, preferred_language)
    matched_keywords: list[str] = []
    score = 0

    if query:
        normalized_query = _normalize_text(query)
        if normalized_query == _normalize_text(title) or normalized_query == _normalize_text(model.get("alternativeId")):
            score += 12
        elif normalized_query in blob:
            score += 7
        elif all(token in blob for token in normalized_query.split()):
            score += 5
        else:
            return 0, []

    if domain:
        for keyword in _IFS_DOMAIN_KEYWORDS[domain]:
            if keyword in blob:
                matched_keywords.append(keyword)
        if matched_keywords:
            score += len(matched_keywords) * 2 + 1
        elif query is None:
            return 0, []

    if not query and not domain:
        score = 1

    return score, _dedupe_preserving_order(matched_keywords)


async def _resolve_process_model(
    repository_id: str,
    process: str,
    preferred_language: str = "en",
) -> dict[str, Any]:
    if _looks_like_uuid(process):
        payload = await _execute_get_operation(
            "getModel",
            path_params={"repositoryId": repository_id, "modelId": process},
            query_params={"projection": "ALL"},
        )
        result = payload.get("result", {})
        if result.get("ok") and isinstance(result.get("data"), dict):
            return result["data"]

    process_models = await _list_process_models(repository_id)
    needle = _normalize_text(process)

    exact = next(
        (
            model
            for model in process_models
            if _normalize_text(_process_title(model, preferred_language)) == needle
            or _normalize_text(model.get("alternativeId")) == needle
            or _normalize_text(model.get("prefix")) == needle
        ),
        None,
    )
    if exact is not None:
        return exact

    ranked = []
    for model in process_models:
        score, _ = _score_process_model(model, query=process, domain=None, preferred_language=preferred_language)
        if score > 0:
            ranked.append((score, model))
    ranked.sort(key=lambda item: (-item[0], _process_title(item[1], preferred_language)))

    if ranked:
        return ranked[0][1]

    raise ValueError(f"Process model not found: {process}")


async def _load_process_graph(
    repository_id: str,
    model_id: str,
    preferred_language: str = "en",
) -> dict[str, Any]:
    # The model plus its descriptions, vertices and edges are independent reads,
    # so fetch them concurrently over the shared HTTP client.
    model_payload, descriptions, vertices, edges = await asyncio.gather(
        _execute_get_operation(
            "getModel",
            path_params={"repositoryId": repository_id, "modelId": model_id},
            query_params={"projection": "ALL"},
        ),
        _paginate_get_operation(
            "getDescriptions",
            path_params={"repositoryId": repository_id, "modelId": model_id},
            query_params={"projection": "ALL"},
            max_items=50,
            page_size=50,
        ),
        _paginate_get_operation(
            "listVertices",
            path_params={"repositoryId": repository_id, "modelId": model_id},
            query_params={"projection": "ALL"},
            max_items=500,
            page_size=200,
        ),
        _paginate_get_operation(
            "getEdges",
            path_params={"repositoryId": repository_id, "modelId": model_id},
            query_params={"projection": "ALL"},
            max_items=500,
            page_size=200,
        ),
    )
    model = _require_json_result(model_payload, "getModel")

    symbol_ids = sorted(
        {
            vertex["symbol"]["uuid"]
            for vertex in vertices.get("data", [])
            if isinstance(vertex.get("symbol"), dict) and vertex["symbol"].get("uuid")
        }
    )

    # Symbols are fetched one-by-one by the backend; run them concurrently with a
    # bounded semaphore so large models don't serialize N round-trips.
    semaphore = asyncio.Semaphore(_SYMBOL_FETCH_CONCURRENCY)

    async def _load_symbol(symbol_id: str) -> tuple[str, dict[str, Any]] | None:
        async with semaphore:
            payload = await _execute_get_operation(
                "getSymbol",
                path_params={"repositoryId": repository_id, "symbolId": symbol_id},
                query_params={"projection": "ALL"},
            )
        result = payload.get("result", {})
        if result.get("ok") and isinstance(result.get("data"), dict):
            return symbol_id, result["data"]
        return None

    fetched_symbols = await asyncio.gather(
        *(_load_symbol(symbol_id) for symbol_id in symbol_ids)
    )
    symbols: dict[str, Any] = {
        symbol_id: data
        for symbol_id, data in (item for item in fetched_symbols if item is not None)
    }

    description_texts = [
        _localized_text(item.get("content"), preferred_language)
        for item in descriptions.get("data", [])
    ]
    description_texts = [text for text in description_texts if text]
    process_title = _process_title(model, preferred_language)

    node_map: dict[str, dict[str, Any]] = {}
    for vertex in vertices.get("data", []):
        symbol = symbols.get(vertex.get("symbol", {}).get("uuid"), {})
        title = (
            _localized_text(vertex.get("titles"), preferred_language)
            or _localized_text(symbol.get("titles"), preferred_language)
            or symbol.get("alternativeSymbol")
            or vertex.get("uuid")
        )
        node_map[vertex["uuid"]] = {
            "uuid": vertex["uuid"],
            "title": title,
            "x": vertex.get("x"),
            "y": vertex.get("y"),
            "symbol_id": vertex.get("symbol", {}).get("uuid"),
            "symbol_type": symbol.get("objectType") or symbol.get("alternativeSymbol"),
        }

    outgoing_primary: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_map}
    incoming_primary: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_map}
    outgoing_support: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_map}
    incoming_support: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_map}
    transitions: list[dict[str, Any]] = []

    for edge in edges.get("data", []):
        from_uuid = edge.get("fromVertex")
        to_uuid = edge.get("toVertex")
        if from_uuid not in node_map or to_uuid not in node_map:
            continue
        transition = {
            "uuid": edge.get("uuid"),
            "from_uuid": from_uuid,
            "from": node_map[from_uuid]["title"],
            "to_uuid": to_uuid,
            "to": node_map[to_uuid]["title"],
            "edge_type": edge.get("edgeType"),
            "condition": _localized_text(edge.get("labels"), preferred_language),
        }
        transitions.append(transition)
        if transition["edge_type"] in _PRIMARY_FLOW_EDGE_TYPES:
            outgoing_primary[from_uuid].append(transition)
            incoming_primary[to_uuid].append(transition)
        else:
            outgoing_support[from_uuid].append(transition)
            incoming_support[to_uuid].append(transition)

    def node_sort_key(node: dict[str, Any]) -> tuple[int, int, str]:
        return (_as_int(node.get("y"), 0), _as_int(node.get("x"), 0), node["title"])

    for node in node_map.values():
        title = node["title"]
        symbol_type = str(node.get("symbol_type") or "")
        if (
            title == process_title
            and not incoming_primary[node["uuid"]]
            and not outgoing_primary[node["uuid"]]
            and not incoming_support[node["uuid"]]
            and not outgoing_support[node["uuid"]]
        ):
            node_type = "header"
        elif title.lower().startswith("about "):
            node_type = "note"
        elif symbol_type.endswith("_OBJECT"):
            node_type = "business_object"
        elif title.endswith("?") or len(outgoing_primary[node["uuid"]]) > 1:
            node_type = "decision"
        elif not outgoing_primary[node["uuid"]] and incoming_primary[node["uuid"]]:
            node_type = "end"
        elif not incoming_primary[node["uuid"]] and outgoing_primary[node["uuid"]]:
            node_type = "start"
        else:
            node_type = "step"
        node["node_type"] = node_type

    ordered_nodes = sorted(node_map.values(), key=node_sort_key)
    inputs = [
        node["title"]
        for node in ordered_nodes
        if node["node_type"] == "business_object" and not incoming_primary[node["uuid"]]
    ]
    outputs = [
        node["title"]
        for node in ordered_nodes
        if node["node_type"] in {"business_object", "end"}
        and incoming_primary[node["uuid"]]
        and not outgoing_primary[node["uuid"]]
    ]
    notes = [node["title"] for node in ordered_nodes if node["node_type"] == "note"]
    ordered_activities = [
        {
            "title": node["title"],
            "node_type": node["node_type"],
            "x": node["x"],
            "y": node["y"],
        }
        for node in ordered_nodes
        if node["node_type"] not in {"header", "note", "business_object"}
    ]

    decision_points = []
    for node in ordered_nodes:
        if node["node_type"] != "decision":
            continue
        branches = sorted(outgoing_primary[node["uuid"]], key=lambda item: node_sort_key(node_map[item["to_uuid"]]))
        decision_points.append(
            {
                "title": node["title"],
                "branches": [
                    {
                        "condition": branch["condition"],
                        "to": branch["to"],
                        "edge_type": branch["edge_type"],
                    }
                    for branch in branches
                ],
            }
        )

    ascii_lines = [
        process_title,
    ]
    if inputs:
        ascii_lines.append("Inputs:")
        ascii_lines.extend(f"  {title}" for title in inputs)
    ascii_lines.append("Activities:")
    ascii_lines.extend(f"  {index}. {item['title']} [{item['node_type']}]" for index, item in enumerate(ordered_activities, start=1))
    if decision_points:
        ascii_lines.append("Decisions:")
        for decision in decision_points:
            ascii_lines.append(f"  {decision['title']}")
            for branch in decision["branches"]:
                condition = branch["condition"] or "default"
                ascii_lines.append(f"    {condition} -> {branch['to']}")
    if outputs:
        ascii_lines.append("Outcomes:")
        ascii_lines.extend(f"  {title}" for title in outputs)

    process_domains = _guess_business_domains(
        " ".join(
            [
                _process_title(model, preferred_language),
                *notes,
                *inputs,
                *outputs,
                *(item["title"] for item in ordered_activities),
            ]
        )
    )

    return {
        "model": model,
        "descriptions": description_texts,
        "inputs": _dedupe_preserving_order(inputs),
        "outputs": _dedupe_preserving_order(outputs),
        "informational_context": notes,
        "ordered_activities": ordered_activities,
        "decision_points": decision_points,
        "nodes": ordered_nodes,
        "transitions": transitions,
        "guessed_domains": process_domains,
        "ascii_flow": "\n".join(ascii_lines),
    }


def _repository_reference(repository: dict[str, Any]) -> dict[str, Any]:
    return {
        "uuid": repository.get("uuid"),
        "name": repository.get("name"),
        "status": repository.get("status"),
        "draft": repository.get("draft"),
    }


def _process_reference(model: dict[str, Any], preferred_language: str = "en") -> dict[str, Any]:
    title = _process_title(model, preferred_language)
    return {
        "uuid": model.get("uuid"),
        "title": title,
        "alternative_id": model.get("alternativeId"),
        "prefix": model.get("prefix"),
        "model_type": model.get("modelType"),
        "workflow_state": model.get("workflowState"),
        "guessed_domains": _guess_business_domains(title),
    }


@mcp.tool
async def get_versions() -> dict[str, Any]:
    """Retrieve MT backend version information from GET /api/v1/versions."""

    return await _request("GET", "/api/v1/versions")


@mcp.tool
async def test_api_connection() -> dict[str, Any]:
    """Check backend reachability, OpenAPI discovery and protected repository access."""

    versions = await _request("GET", "/api/v1/versions")
    repositories = await _request("GET", "/api/v1/repositories", query_params={"maxResults": 1})
    return {
        "backend_base_url": _backend_base_url(),
        "openapi_url": _openapi_url(),
        "api_key_configured": bool(os.environ.get("TWO_C8_API_KEY", "").strip()),
        "versions": versions,
        "protected_read_check": repositories,
    }


@mcp.tool
async def list_queryable_data_domains() -> dict[str, Any]:
    """List the documented GET data domains exposed by the MT backend OpenAPI schema."""

    schema = await _get_openapi_schema()
    grouped: dict[str, list[str]] = {}

    for operation in _iter_get_operations(schema):
        tag = operation["tags"][0] if operation["tags"] else "Untagged"
        grouped.setdefault(tag, []).append(operation["operation_id"])

    domains = [
        {
            "tag": tag,
            "operation_count": len(operation_ids),
            "operation_ids": operation_ids,
        }
        for tag, operation_ids in sorted(grouped.items())
    ]
    return {
        "backend_base_url": _backend_base_url(),
        "domain_count": len(domains),
        "domains": domains,
    }


@mcp.tool
async def list_api_operations(
    tag: str | None = None,
    search: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """List supported GET operations, optionally filtered by tag or search text."""

    schema = await _get_openapi_schema()
    operations = _iter_get_operations(schema)

    if tag:
        operations = [
            operation
            for operation in operations
            if tag.lower() in {item.lower() for item in operation["tags"]}
        ]

    if search:
        needle = search.lower()
        operations = [
            operation
            for operation in operations
            if needle in operation["operation_id"].lower()
            or needle in operation["summary"].lower()
            or needle in operation["path"].lower()
            or any(needle in item.lower() for item in operation["tags"])
        ]

    limited_operations = operations[: max(limit, 1)]
    return {
        "returned_operations": len(limited_operations),
        "total_matching_operations": len(operations),
        "operations": limited_operations,
    }


@mcp.tool
async def describe_api_operation(operation_id: str) -> dict[str, Any]:
    """Describe a documented GET operation by its OpenAPI operationId."""

    schema = await _get_openapi_schema()
    operation = _find_operation(schema, operation_id)
    return {
        "backend_base_url": _backend_base_url(),
        "operation": operation,
    }


@mcp.tool
async def list_business_domains() -> dict[str, Any]:
    """List the domain vocabulary used by the business-oriented process tools."""

    return {
        "default_repository": _DEFAULT_BUSINESS_REPOSITORY,
        "domains": [
            {"domain": domain, "keywords": keywords}
            for domain, keywords in sorted(_IFS_DOMAIN_KEYWORDS.items())
        ],
    }


@mcp.tool
async def find_business_processes(
    query: str | None = None,
    domain: str | None = None,
    repository: str | None = None,
    preferred_language: str = "en",
    limit: int = 10,
) -> dict[str, Any]:
    """Find process models in a business-oriented way using repository, domain and free-text search."""

    if domain and domain not in _IFS_DOMAIN_KEYWORDS:
        raise ValueError(f"Unknown domain '{domain}'. Use list_business_domains to inspect valid values.")

    resolved_repository = await _resolve_repository(repository)
    process_models = await _list_process_models(str(resolved_repository["uuid"]))
    ranked: list[tuple[int, dict[str, Any], list[str]]] = []

    for model in process_models:
        score, matched_keywords = _score_process_model(
            model,
            query=query,
            domain=domain,
            preferred_language=preferred_language,
        )
        if score <= 0:
            continue
        ranked.append((score, model, matched_keywords))

    ranked.sort(
        key=lambda item: (
            -item[0],
            _process_title(item[1], preferred_language),
        )
    )

    limited = ranked[: max(limit, 1)]
    return {
        "repository": _repository_reference(resolved_repository),
        "query": query,
        "domain": domain,
        "returned_processes": len(limited),
        "total_matching_processes": len(ranked),
        "processes": [
            {
                **_process_reference(model, preferred_language),
                "score": score,
                "matched_domain_keywords": matched_keywords,
            }
            for score, model, matched_keywords in limited
        ],
    }


@mcp.tool
async def get_business_process_overview(
    process: str,
    repository: str | None = None,
    preferred_language: str = "en",
) -> dict[str, Any]:
    """Return a business-facing overview of one process model, including inputs, activities and decisions."""

    resolved_repository = await _resolve_repository(repository)
    model = await _resolve_process_model(str(resolved_repository["uuid"]), process, preferred_language)
    graph = await _load_process_graph(str(resolved_repository["uuid"]), str(model["uuid"]), preferred_language)
    return {
        "repository": _repository_reference(resolved_repository),
        "process": _process_reference(model, preferred_language),
        "descriptions": graph["descriptions"],
        "guessed_domains": graph["guessed_domains"],
        "inputs": graph["inputs"],
        "outputs": graph["outputs"],
        "informational_context": graph["informational_context"],
        "activity_count": len(graph["ordered_activities"]),
        "activities": graph["ordered_activities"],
        "decision_points": graph["decision_points"],
    }


@mcp.tool
async def get_business_process_flow(
    process: str,
    repository: str | None = None,
    preferred_language: str = "en",
) -> dict[str, Any]:
    """Return a readable business flow for one process model, including transitions and an ASCII summary."""

    resolved_repository = await _resolve_repository(repository)
    model = await _resolve_process_model(str(resolved_repository["uuid"]), process, preferred_language)
    graph = await _load_process_graph(str(resolved_repository["uuid"]), str(model["uuid"]), preferred_language)
    return {
        "repository": _repository_reference(resolved_repository),
        "process": _process_reference(model, preferred_language),
        "descriptions": graph["descriptions"],
        "guessed_domains": graph["guessed_domains"],
        "ascii_flow": graph["ascii_flow"],
        "inputs": graph["inputs"],
        "outputs": graph["outputs"],
        "decision_points": graph["decision_points"],
        "transitions": graph["transitions"],
    }


@mcp.tool
async def call_api_get(
    operation_id: str,
    path_params: dict[str, Any] | None = None,
    query_params: dict[str, Any] | None = None,
    include_binary_base64: bool = False,
    max_json_chars: int = _MAX_JSON_CHARS,
) -> dict[str, Any]:
    """Call any documented GET operation by operationId with path/query parameters.

    JSON bodies larger than ``max_json_chars`` are returned as a bounded text
    preview (with ``data_truncated`` and ``data_size_chars``) instead of a full
    ``data`` object, so a single huge response cannot overflow the client.
    """

    return await _execute_get_operation(
        operation_id,
        path_params=path_params,
        query_params=query_params,
        include_binary_base64=include_binary_base64,
        max_json_chars=max_json_chars,
    )


if __name__ == "__main__":
    mcp.run()
