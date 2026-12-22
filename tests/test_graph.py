import pytest

from app.core.graph_builder import build_graph, find_paths, resolve_node


def _data(edges, names=None):
    ids = {i for e in edges for i in e[:2]}
    names = names or {}
    return {
        "nodes": [{"id": i, "name": names.get(i, i), "type": "User", "properties": {}} for i in sorted(ids)],
        "edges": [
            {"id": f"e{n}", "source": s, "target": t, "type": ty, "properties": {}}
            for n, (s, t, ty) in enumerate(edges)
        ],
    }


def test_paths_are_returned_shortest_first():
    graph = build_graph(_data([
        ("a", "b", "X"), ("b", "d", "X"),              # a-b-d (2 hops)
        ("a", "c", "X"), ("c", "e", "X"), ("e", "d", "X"),  # a-c-e-d (3 hops)
    ]))
    result = find_paths(graph, "a", "d")
    assert [p["nodes"] for p in result["paths"]] == [["a", "b", "d"], ["a", "c", "e", "d"]]
    assert result["timed_out"] is False


def test_cutoff_limits_hops():
    graph = build_graph(_data([("a", "b", "X"), ("b", "c", "X"), ("c", "d", "X")]))
    assert find_paths(graph, "a", "d", cutoff=2)["paths"] == []
    assert len(find_paths(graph, "a", "d", cutoff=3)["paths"]) == 1


def test_limit_is_respected():
    edges = [("a", f"m{i}", "X") for i in range(5)] + [(f"m{i}", "z", "X") for i in range(5)]
    graph = build_graph(_data(edges))
    assert len(find_paths(graph, "a", "z", limit=3)["paths"]) == 3


def test_parallel_edges_are_reported_per_hop():
    graph = build_graph(_data([("a", "b", "AdminTo"), ("a", "b", "CanRDP")]))
    hop = find_paths(graph, "a", "b")["paths"][0]["hops"][0]
    assert sorted(e["type"] for e in hop) == ["AdminTo", "CanRDP"]


def test_edges_are_directed():
    graph = build_graph(_data([("a", "b", "X")]))
    assert find_paths(graph, "b", "a")["paths"] == []


def test_unknown_nodes_and_same_node_return_nothing():
    graph = build_graph(_data([("a", "b", "X")]))
    assert find_paths(graph, "a", "zzz")["paths"] == []
    assert find_paths(graph, "a", "a")["paths"] == []


def test_cycles_do_not_loop_forever():
    graph = build_graph(_data([("a", "b", "X"), ("b", "a", "X"), ("b", "c", "X")]))
    assert [p["nodes"] for p in find_paths(graph, "a", "c")["paths"]] == [["a", "b", "c"]]


def test_resolve_node_by_id_case_and_name():
    graph = build_graph(_data([("S-1-5-21-1", "b", "X")], names={"S-1-5-21-1": "Alice", "b": "Bob"}))
    assert resolve_node(graph, "S-1-5-21-1") == "S-1-5-21-1"
    assert resolve_node(graph, "s-1-5-21-1") == "S-1-5-21-1"
    assert resolve_node(graph, "  alice ") == "S-1-5-21-1"
    with pytest.raises(LookupError):
        resolve_node(graph, "nobody")


def test_resolve_node_rejects_ambiguous_names():
    graph = build_graph(_data([("x1", "x2", "X")], names={"x1": "Same", "x2": "same"}))
    with pytest.raises(ValueError, match="matches 2 nodes"):
        resolve_node(graph, "same")
