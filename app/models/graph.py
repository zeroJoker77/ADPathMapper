"""Pydantic schemas describing the data exchanged with the frontend."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class GraphNode(BaseModel):
    id: str
    name: str
    type: str = "Unknown"
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    type: str = "Related"
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphData(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    source_files: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ImportSummary(BaseModel):
    node_count: int
    edge_count: int
    source_files: list[str]
    warnings: list[str]


class PathEdge(BaseModel):
    id: str
    type: str


class GraphPath(BaseModel):
    nodes: list[str]
    # One entry per hop; each hop lists every parallel edge between the two nodes.
    hops: list[list[PathEdge]]


class PathsResponse(BaseModel):
    source: str
    target: str
    paths: list[GraphPath]
    count: int
    timed_out: bool = False
    note: str
