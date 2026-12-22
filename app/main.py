"""FastAPI application for ADPathMapper (local, read-only AD graph visualizer)."""
from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import networkx as nx
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.adapters.bloodhound import parse_upload
from app.core.graph_builder import build_graph, find_paths, resolve_node
from app.models.graph import GraphData, ImportSummary, PathsResponse

logger = logging.getLogger("adpathmapper")

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

DEFAULT_MAX_UPLOAD_BYTES = 250 * 1024 * 1024
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)

PATH_NOTE = (
    "Paths represent relationships present in the imported graph; "
    "they are not proof of exploitability."
)


def _empty_data() -> dict[str, Any]:
    return {"nodes": [], "edges": [], "source_files": [], "warnings": []}


def _to_json(data: dict[str, Any]) -> bytes:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _host_only(host: str) -> str:
    """Strip the port from a Host header value (IPv6 aware)."""
    host = host.strip().lower()
    if host.startswith("["):
        return host.split("]")[0] + "]"
    return host.split(":")[0]


@dataclass
class AppState:
    data: dict[str, Any] = field(default_factory=_empty_data)
    graph: nx.MultiDiGraph | None = None
    graph_json: bytes = field(default_factory=lambda: _to_json(_empty_data()))
    lock: threading.Lock = field(default_factory=threading.Lock)


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    buf = bytearray()
    while chunk := await upload.read(1024 * 1024):
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(413, f"File exceeds the {limit // (1024 * 1024)} MB upload limit.")
    return bytes(buf)


def create_app(
    max_upload_bytes: int | None = None,
    allowed_hosts: list[str] | None = None,
) -> FastAPI:
    """Application factory (also used by the tests)."""
    if max_upload_bytes is None:
        max_upload_bytes = int(os.getenv("ADPM_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES))
    if allowed_hosts is None:
        env_hosts = os.getenv("ADPM_ALLOWED_HOSTS")
        allowed_hosts = (
            [h.strip() for h in env_hosts.split(",") if h.strip()]
            if env_hosts else list(DEFAULT_ALLOWED_HOSTS)
        )
    allowed = {_host_only(h) for h in allowed_hosts}

    app = FastAPI(
        title="ADPathMapper",
        version=__version__,
        description="Local, read-only Active Directory graph visualizer.",
    )
    state = AppState()
    app.state.adpm = state

    @app.middleware("http")
    async def security_guard(request: Request, call_next):
        # Reject unexpected Host headers (DNS-rebinding protection).
        host_header = request.headers.get("host", "")
        if _host_only(host_header) not in allowed:
            return PlainTextResponse(
                "Invalid Host header. Set ADPM_ALLOWED_HOSTS to allow other hosts.",
                status_code=400,
            )
        if request.method not in SAFE_METHODS:
            # Reject cross-origin state-changing requests (CSRF).
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc.lower() != host_header.strip().lower():
                return PlainTextResponse("Cross-origin request blocked.", status_code=403)
            length = request.headers.get("content-length")
            if length and length.isdigit() and int(length) > max_upload_bytes + 1024 * 1024:
                return PlainTextResponse("Request body too large.", status_code=413)

        response = await call_next(request)
        # Swagger UI / ReDoc load assets from a CDN and use inline scripts, so the
        # strict policy is applied to everything except the auto-generated docs pages.
        if not request.url.path.startswith(("/docs", "/redoc")):
            response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health():
        return {"status": "ok", "name": "ADPathMapper", "version": __version__}

    @app.post("/api/import", response_model=ImportSummary)
    async def import_file(file: UploadFile = File(...)):
        name = os.path.basename((file.filename or "upload.json").replace("\\", "/")) or "upload.json"
        if not name.lower().endswith((".json", ".zip")):
            raise HTTPException(400, "Only .json and .zip files are supported.")
        raw = await _read_limited(file, max_upload_bytes)
        try:
            data = await run_in_threadpool(parse_upload, name, raw)
            graph = await run_in_threadpool(build_graph, data)
            payload = await run_in_threadpool(_to_json, data)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except Exception:  # noqa: BLE001
            logger.exception("Unexpected error while importing %s", name)
            raise HTTPException(
                400, "The file could not be processed: unexpected structure."
            ) from None
        with state.lock:
            state.data, state.graph, state.graph_json = data, graph, payload
        return ImportSummary(
            node_count=len(data["nodes"]),
            edge_count=len(data["edges"]),
            source_files=data["source_files"],
            warnings=data["warnings"],
        )

    @app.get("/api/graph", response_model=GraphData)
    def get_graph():
        # Serialized once at import time; skips per-request validation of large graphs.
        return Response(content=state.graph_json, media_type="application/json")

    @app.get("/api/paths", response_model=PathsResponse)
    def paths(
        source: str = Query(..., min_length=1, max_length=512),
        target: str = Query(..., min_length=1, max_length=512),
        limit: int = Query(10, ge=1, le=50),
        cutoff: int = Query(8, ge=1, le=20),
    ):
        graph = state.graph
        if graph is None:
            raise HTTPException(400, "Import a file first.")
        try:
            src_id = resolve_node(graph, source)
            dst_id = resolve_node(graph, target)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if src_id == dst_id:
            raise HTTPException(400, "Source and target must be different nodes.")
        found = find_paths(graph, src_id, dst_id, limit=limit, cutoff=cutoff)
        return PathsResponse(
            source=src_id,
            target=dst_id,
            paths=found["paths"],
            count=len(found["paths"]),
            timed_out=found["timed_out"],
            note=PATH_NOTE,
        )

    # Must be registered last so it does not shadow the API routes.
    app.mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="frontend")
    return app


app = create_app()
