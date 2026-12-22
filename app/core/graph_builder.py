"""Graph construction and path search on top of NetworkX."""
from __future__ import annotations

import time
from typing import Any

import networkx as nx


def build_graph(data: dict[str, Any]) -> nx.MultiDiGraph:
    """Build a directed multigraph from parsed import data.

    Parallel edges of different types between the same two nodes are kept;
    each edge is keyed by its unique ``id``.
    """
    graph = nx.MultiDiGraph()
    for node in data.get("nodes", []):
        attrs = {k: v for k, v in node.items() if k != "id"}
        graph.add_node(node["id"], **attrs)
    for edge in data.get("edges", []):
        graph.add_edge(
            edge["source"],
            edge["target"],
            key=edge["id"],
            id=edge["id"],
            type=edge.get("type", "Related"),
            properties=edge.get("properties", {}),
        )
    return graph


def resolve_node(graph: nx.MultiDiGraph, ref: str) -> str:
    """Resolve a user-supplied reference to a node id.

    Accepts an exact node id, an id differing only by case (SIDs/GUIDs are
    upper-cased on import) or a unique, case-insensitive node name.

    Raises ``LookupError`` if nothing matches and ``ValueError`` if the name
    is ambiguous.
    """
    ref = (ref or "").strip()
    if ref in graph:
        return ref
    if ref.upper() in graph:
        return ref.upper()
    lowered = ref.lower()
    matches = [
        node_id
        for node_id, attrs in graph.nodes(data=True)
        if str(attrs.get("name", "")).lower() == lowered
    ]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(
            f"'{ref}' matches {len(matches)} nodes; use the node ID instead."
        )
    raise LookupError(f"Node not found: {ref}")


def _simple_view(graph: nx.MultiDiGraph) -> nx.DiGraph:
    """Collapse parallel edges once and cache the result on the graph."""
    simple = graph.graph.get("_simple")
    if simple is None:
        simple = nx.DiGraph()
        simple.add_nodes_from(graph.nodes)
        simple.add_edges_from({(u, v) for u, v in graph.edges() if u != v})
        graph.graph["_simple"] = simple
    return simple


def _describe_path(graph: nx.MultiDiGraph, path: list[str]) -> dict[str, Any]:
    hops = []
    for u, v in zip(path, path[1:]):
        parallel = graph.get_edge_data(u, v) or {}
        hops.append(
            [{"id": d["id"], "type": d.get("type", "Related")} for d in parallel.values()]
        )
    return {"nodes": path, "hops": hops}


def find_paths(
    graph: nx.MultiDiGraph,
    source: str,
    target: str,
    limit: int = 10,
    cutoff: int = 8,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Return up to ``limit`` simple directed paths, shortest first.

    ``cutoff`` is the maximum number of hops. The search stops after
    ``timeout`` seconds and reports ``timed_out`` in that case.
    """
    result: dict[str, Any] = {"paths": [], "timed_out": False}
    if source == target or source not in graph or target not in graph:
        return result

    simple = _simple_view(graph)
    deadline = time.monotonic() + timeout
    try:
        for path in nx.shortest_simple_paths(simple, source, target):
            if len(path) - 1 > cutoff:
                break
            result["paths"].append(_describe_path(graph, path))
            if len(result["paths"]) >= limit:
                break
            if time.monotonic() > deadline:
                result["timed_out"] = True
                break
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        pass
    return result
