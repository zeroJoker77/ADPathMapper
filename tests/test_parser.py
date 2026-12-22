import io
import json
import zipfile

import pytest

from app.adapters import bloodhound
from app.adapters.bloodhound import parse_upload


def _dump(obj) -> bytes:
    return json.dumps(obj).encode()


def _sharphound_files():
    users = {
        "data": [{
            "ObjectIdentifier": "S-1-5-21-1-1001",
            "Properties": {"name": "ALICE@CORP.LOCAL"},
            "PrimaryGroupSID": "S-1-5-21-1-513",
            "Aces": [{
                "PrincipalSID": "S-1-5-21-1-512", "PrincipalType": "Group",
                "RightName": "GenericAll", "IsInherited": False,
            }],
        }],
        "meta": {"type": "users", "count": 1, "version": 5},
    }
    groups = {
        "data": [{
            "ObjectIdentifier": "S-1-5-21-1-512",
            "Properties": {"name": "DOMAIN ADMINS@CORP.LOCAL"},
            "Members": [{"ObjectIdentifier": "S-1-5-21-1-1001", "ObjectType": "User"}],
        }],
        "meta": {"type": "groups", "count": 1, "version": 5},
    }
    computers = {
        "data": [{
            "ObjectIdentifier": "S-1-5-21-1-2001",
            "Properties": {"name": "WS1.CORP.LOCAL"},
            "Sessions": {"Results": [
                {"UserSID": "S-1-5-21-1-1001", "ComputerSID": "S-1-5-21-1-2001"}
            ], "Collected": True},
            "LocalAdmins": {"Results": [
                {"ObjectIdentifier": "S-1-5-21-1-512", "ObjectType": "Group"}
            ], "Collected": True},
        }],
        "meta": {"type": "computers", "count": 1, "version": 5},
    }
    return {"users.json": users, "groups.json": groups, "computers.json": computers}


def _edge_set(out):
    return {(e["source"], e["target"], e["type"]) for e in out["edges"]}


# ---- original behaviour ---------------------------------------------------
def test_normalized_json():
    payload = {"nodes": [{"id": "u1", "name": "alice", "type": "User"}],
               "edges": [{"source": "u1", "target": "g1", "type": "MemberOf"}]}
    out = parse_upload("sample.json", _dump(payload))
    assert len(out["nodes"]) == 2  # u1 + placeholder for g1
    assert len(out["edges"]) == 1


def test_bloodhound_data_shape():
    payload = {"data": [{"ObjectIdentifier": "S-1", "Properties": {"name": "alice"}, "type": "User"}],
               "meta": {"type": "users"}}
    out = parse_upload("users.json", _dump(payload))
    assert out["nodes"][0]["id"] == "S-1"


# ---- normalized format ----------------------------------------------------
def test_normalized_nodes_not_processed_twice():
    payload = {"nodes": [{"id": "u1", "name": "alice", "type": "User",
                          "properties": {"enabled": True}}],
               "edges": []}
    out = parse_upload("graph_computers.json", _dump(payload))
    # Explicit type wins over the file-name hint; properties are preserved.
    assert out["nodes"][0]["type"] == "User"
    assert out["nodes"][0]["properties"] == {"enabled": True}


def test_placeholder_nodes_and_warning():
    payload = {"nodes": [], "edges": [{"source": "a", "target": "b", "type": "AdminTo"}]}
    out = parse_upload("x.json", _dump(payload))
    assert {n["id"] for n in out["nodes"]} == {"a", "b"}
    assert any("placeholder" in w for w in out["warnings"])


def test_duplicate_edges_are_deduplicated():
    payload = {"edges": [{"source": "a", "target": "b", "type": "MemberOf"},
                         {"source": "a", "target": "b", "type": "MemberOf"},
                         {"source": "a", "target": "b", "type": "AdminTo"}]}
    out = parse_upload("x.json", _dump(payload))
    assert len(out["edges"]) == 2
    assert len({e["id"] for e in out["edges"]}) == 2


def test_edge_without_endpoint_is_reported():
    payload = {"nodes": [{"id": "a", "name": "a"}], "edges": [{"source": "a", "type": "X"}]}
    out = parse_upload("x.json", _dump(payload))
    assert out["edges"] == []
    assert any("skipped" in w for w in out["warnings"])


def test_node_without_id_gets_deterministic_id():
    payload = {"nodes": [{"type": "User", "properties": {"foo": 1}}]}
    first = parse_upload("x.json", _dump(payload))["nodes"][0]["id"]
    second = parse_upload("x.json", _dump(payload))["nodes"][0]["id"]
    assert first == second and first.startswith("node-") and len(first) == 21


# ---- SharpHound-style relationships ----------------------------------------
def test_sharphound_relationships_from_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, doc in _sharphound_files().items():
            zf.writestr(name, json.dumps(doc))
        zf.writestr("readme.txt", "ignored")
    out = parse_upload("export.zip", buf.getvalue())

    assert sorted(out["source_files"]) == ["computers.json", "groups.json", "users.json"]
    edges = _edge_set(out)
    alice, da, ws1, domain_users = (
        "S-1-5-21-1-1001", "S-1-5-21-1-512", "S-1-5-21-1-2001", "S-1-5-21-1-513",
    )
    assert (alice, da, "MemberOf") in edges          # Members
    assert (alice, domain_users, "MemberOf") in edges  # PrimaryGroupSID
    assert (da, alice, "GenericAll") in edges        # Aces
    assert (ws1, alice, "HasSession") in edges       # Sessions
    assert (da, ws1, "AdminTo") in edges             # LocalAdmins

    types = {n["id"]: n["type"] for n in out["nodes"]}
    assert types[alice] == "User" and types[da] == "Group" and types[ws1] == "Computer"
    assert types[domain_users] == "Group"  # placeholder typed from the reference


def test_type_from_meta_beats_filename():
    payload = {"data": [{"ObjectIdentifier": "S-1", "Properties": {"name": "x"}}],
               "meta": {"type": "computers"}}
    out = parse_upload("whatever.json", _dump(payload))
    assert out["nodes"][0]["type"] == "Computer"


def test_type_from_filename_with_timestamp_prefix():
    payload = {"data": [{"ObjectIdentifier": "S-1", "Properties": {"name": "x"}}]}
    out = parse_upload("20250101120000_groups.json", _dump(payload))
    assert out["nodes"][0]["type"] == "Group"


def test_sids_are_normalized_to_uppercase():
    payload = {"data": [{"ObjectIdentifier": "s-1-5-21-1-1001", "Properties": {"name": "x"},
                         "PrimaryGroupSID": "s-1-5-21-1-513"}]}
    out = parse_upload("users.json", _dump(payload))
    assert out["nodes"][0]["id"] == "S-1-5-21-1-1001"
    assert out["edges"][0]["target"] == "S-1-5-21-1-513"


# ---- error handling and limits ---------------------------------------------
def test_invalid_json_raises():
    with pytest.raises(ValueError, match="Could not parse JSON"):
        parse_upload("bad.json", b"{not json")


def test_invalid_zip_raises():
    with pytest.raises(ValueError, match="not a valid ZIP"):
        parse_upload("bad.zip", b"definitely not a zip")


def test_unexpected_top_level_type_does_not_crash():
    out = parse_upload("n.json", b"5")
    assert out["nodes"] == []
    assert any("No recognizable entities" in w for w in out["warnings"])


def test_zip_skips_unparsable_and_oversized_members(monkeypatch):
    monkeypatch.setattr(bloodhound, "MAX_MEMBER_BYTES", 200)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ok.json", json.dumps({"nodes": [{"id": "a", "name": "a"}]}))
        zf.writestr("broken.json", "{oops")
        zf.writestr("big.json", json.dumps({"nodes": [{"id": str(i)} for i in range(100)]}))
    out = parse_upload("x.zip", buf.getvalue())
    assert out["source_files"] == ["ok.json"]
    assert any("broken.json" in w for w in out["warnings"])
    assert any("oversized" in w for w in out["warnings"])


def test_zip_member_count_limit(monkeypatch):
    monkeypatch.setattr(bloodhound, "MAX_ZIP_MEMBERS", 2)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(3):
            zf.writestr(f"f{i}.json", "{}")
    with pytest.raises(ValueError, match="too many"):
        parse_upload("x.zip", buf.getvalue())


def test_utf8_bom_is_accepted():
    raw = b"\xef\xbb\xbf" + _dump({"nodes": [{"id": "a", "name": "a"}]})
    assert len(parse_upload("x.json", raw)["nodes"]) == 1
