"""Best-effort, read-only parser for BloodHound / SharpHound JSON exports.

Supported inputs:

* ZIP archives containing one or more JSON files
* BloodHound / SharpHound entity files shaped like ``{"data": [...], "meta": {...}}``.
  Relationships embedded in the entities are extracted: ``Members``, ``Aces``,
  ``PrimaryGroupSID``, ``Sessions``, ``LocalAdmins``, ``RemoteDesktopUsers``,
  ``DcomUsers``, ``PSRemoteUsers``, ``AllowedToDelegate``, ``AllowedToAct``,
  ``ContainedBy``, ``ChildObjects``, ``Links``, ``Trusts`` and ``HasSIDHistory``.
* Standalone relationship records (``source``/``target``, ``StartNode``/``EndNode``,
  or nested object references)
* Generic normalized JSON with top-level ``nodes`` and ``edges`` arrays

BloodHound schemas differ between releases; unknown properties are retained.
This module only parses files that are handed to it. It never connects to a
domain.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from pathlib import PurePosixPath
from typing import Any, Iterator

# Resource limits (protect against oversized / malicious archives).
MAX_MEMBER_BYTES = 100 * 1024 * 1024
MAX_TOTAL_BYTES = 500 * 1024 * 1024
MAX_ZIP_MEMBERS = 1000

TYPE_ALIASES = {
    "user": "User", "users": "User",
    "group": "Group", "groups": "Group",
    "computer": "Computer", "computers": "Computer",
    "domain": "Domain", "domains": "Domain",
    "ou": "OU", "ous": "OU",
    "gpo": "GPO", "gpos": "GPO",
    "container": "Container", "containers": "Container",
}

_FILENAME_TYPE_RE = re.compile(
    r"(?:^|[_\-\s.])(users?|groups?|computers?|domains?|ous?|gpos?|containers?)$"
)
_ID_RE = re.compile(
    r"^(?:S-1-[\d-]+|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})$", re.IGNORECASE
)
_CORE_KEYS = {
    "id", "objectidentifier", "objectid", "object_id", "name", "type", "kind",
    "objecttype", "label", "displayname", "properties",
}

# Entity list fields -> edge type (record principal/member -> this object).
_LOCAL_GROUP_EDGES = {
    "LocalAdmins": "AdminTo",
    "RemoteDesktopUsers": "CanRDP",
    "DcomUsers": "ExecuteDCOM",
    "PSRemoteUsers": "CanPSRemote",
}
_SESSION_KEYS = ("Sessions", "PrivilegedSessions", "RegistrySessions")
_TRUST_DIRECTIONS = {0: "Disabled", 1: "Inbound", 2: "Outbound", 3: "Bidirectional"}


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _first(d: Any, *keys: str, default: Any = None) -> Any:
    """Return the first non-empty value for any key (case-insensitive)."""
    if not isinstance(d, dict):
        return default
    for key in keys:
        value = d.get(key)
        if value not in (None, ""):
            return value
    lowered = {str(k).lower(): v for k, v in d.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value not in (None, ""):
            return value
    return default


def _nid(value: Any) -> str:
    """Normalize an object identifier (SIDs and GUIDs are upper-cased)."""
    if value is None:
        return ""
    text = str(value).strip()
    return text.upper() if _ID_RE.match(text) else text


def _norm_type(value: Any, fallback: str = "Unknown") -> str:
    if not isinstance(value, str) or not value.strip():
        return fallback
    text = value.strip().replace("_", " ")
    alias = TYPE_ALIASES.get(text.lower())
    return alias or text[:1].upper() + text[1:]


def _type_from_filename(name: str) -> str | None:
    stem = PurePosixPath(name.replace("\\", "/")).stem.lower()
    match = _FILENAME_TYPE_RE.search(stem)
    return TYPE_ALIASES.get(match.group(1)) if match else None


def _ref(value: Any) -> tuple[Any, str | None]:
    """Split an object reference into ``(id, type)``.

    References are either plain ids or objects such as
    ``{"ObjectIdentifier": "...", "ObjectType": "Group"}``.
    """
    if isinstance(value, dict):
        rid = _first(
            value, "ObjectIdentifier", "ObjectID", "id", "PrincipalSID",
            "UserSID", "ComputerSID", "GUID",
        )
        rtype = _first(value, "ObjectType", "PrincipalType", "Kind", "type")
        return rid, rtype if isinstance(rtype, str) else None
    if value is None or isinstance(value, (bool, list)):
        return None, None
    return value, None


def _results(value: Any) -> list[Any]:
    """Return list items from either ``[...]`` or ``{"Results": [...]}``."""
    if isinstance(value, dict):
        value = _first(value, "Results")
    return [item for item in value if item is not None] if isinstance(value, list) else []


def _identity(obj: dict, fallback_type: str = "Unknown"):
    props = _first(obj, "Properties")
    if not isinstance(props, dict):
        props = {}
    oid = _first(obj, "ObjectIdentifier", "ObjectId", "object_id", "id")
    if oid is None:
        oid = _first(props, "objectid", "objectsid", "objectguid", "distinguishedname")
    name = _first(props, "name", "samaccountname", "displayname", "distinguishedname")
    if name is None:
        name = _first(obj, "name", "label", "displayName")
    typ = _norm_type(_first(obj, "type", "Kind", "ObjectType"), fallback_type)

    if oid is None:
        if name is not None:
            oid = name
        else:
            # Deterministic (unlike the built-in hash(), which is salted per process).
            blob = json.dumps(obj, sort_keys=True, default=str).encode("utf-8")
            oid = "node-" + hashlib.sha1(blob).hexdigest()[:16]
    oid = _nid(oid)
    name = str(name) if name is not None else oid

    if not props:
        props = {
            k: v for k, v in obj.items()
            if k.lower() not in _CORE_KEYS and not isinstance(v, (dict, list))
        }
    return oid, name, typ, props


def _edge_from_record(rec: dict) -> dict | None:
    src, src_type = _ref(_first(rec, "source", "StartNode", "start", "from"))
    dst, dst_type = _ref(_first(rec, "target", "EndNode", "end", "to"))
    if src is None or dst is None:
        return None
    rel = _first(rec, "relationship", "edge_type", "type", default="Related")
    props = _first(rec, "properties", "Properties")
    return {
        "source": src, "target": dst,
        "type": str(rel).replace("_", "").strip() or "Related",
        "properties": props if isinstance(props, dict) else {},
        "source_type": src_type, "target_type": dst_type,
    }


def _entity_relationships(oid: str, rec: dict) -> Iterator[tuple]:
    """Yield ``(source, target, type, source_type, target_type, props)`` tuples
    for relationships embedded in a SharpHound/BloodHound entity record."""
    for ref in _results(_first(rec, "Members")):
        rid, rtype = _ref(ref)
        if rid:
            yield rid, oid, "MemberOf", rtype, None, {}

    primary = _first(rec, "PrimaryGroupSID")
    if primary:
        yield oid, primary, "MemberOf", None, "Group", {}

    for ace in _results(_first(rec, "Aces")):
        if not isinstance(ace, dict):
            continue
        principal = _first(ace, "PrincipalSID", "PrincipalId", "ObjectIdentifier")
        right = _first(ace, "RightName", "Right")
        if principal and right:
            yield (
                principal, oid, str(right), _first(ace, "PrincipalType"), None,
                {"inherited": bool(_first(ace, "IsInherited", default=False))},
            )

    for key in _SESSION_KEYS:
        for sess in _results(_first(rec, key)):
            user = _first(sess, "UserSID")
            if user:
                computer = _first(sess, "ComputerSID", default=oid)
                yield computer, user, "HasSession", "Computer", "User", {}

    for key, edge_type in _LOCAL_GROUP_EDGES.items():
        for ref in _results(_first(rec, key)):
            rid, rtype = _ref(ref)
            if rid:
                yield rid, oid, edge_type, rtype, "Computer", {}

    for ref in _results(_first(rec, "AllowedToDelegate")):
        rid, rtype = _ref(ref)
        if rid:
            yield oid, rid, "AllowedToDelegate", None, rtype, {}

    for ref in _results(_first(rec, "AllowedToAct")):
        rid, rtype = _ref(ref)
        if rid:
            yield rid, oid, "AllowedToAct", rtype, None, {}

    for ref in _results(_first(rec, "HasSIDHistory")):
        rid, rtype = _ref(ref)
        if rid:
            yield oid, rid, "HasSIDHistory", None, rtype, {}

    parent, parent_type = _ref(_first(rec, "ContainedBy"))
    if parent:
        yield parent, oid, "Contains", parent_type, None, {}

    for ref in _results(_first(rec, "ChildObjects")):
        rid, rtype = _ref(ref)
        if rid:
            yield oid, rid, "Contains", None, rtype, {}

    for link in _results(_first(rec, "Links")):
        gpo = _first(link, "GUID", "ObjectIdentifier")
        if gpo:
            yield (
                gpo, oid, "GPLink", "GPO", None,
                {"enforced": bool(_first(link, "IsEnforced", default=False))},
            )

    for trust in _results(_first(rec, "Trusts")):
        other = _first(trust, "TargetDomainSid", "TargetDomainSID")
        if other:
            direction = _first(trust, "TrustDirection")
            yield (
                oid, other, "Trust", "Domain", "Domain",
                {
                    "direction": _TRUST_DIRECTIONS.get(direction, direction),
                    "transitive": _first(trust, "IsTransitive"),
                    "type": _first(trust, "TrustType"),
                },
            )


# --------------------------------------------------------------------------- #
# Input loading
# --------------------------------------------------------------------------- #
def _decode_json(data: bytes) -> Any:
    return json.loads(data.decode("utf-8-sig"))


def _load_documents(filename: str, raw: bytes):
    docs: list[tuple[str, Any]] = []
    source_files: list[str] = []
    warnings: list[str] = []

    if filename.lower().endswith(".zip") or raw[:2] == b"PK":
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            raise ValueError("The uploaded file is not a valid ZIP archive.") from None
        with zf:
            members = [
                i for i in zf.infolist()
                if not i.is_dir()
                and i.filename.lower().endswith(".json")
                and "__MACOSX" not in i.filename
                and not PurePosixPath(i.filename).name.startswith("._")
            ]
            if len(members) > MAX_ZIP_MEMBERS:
                raise ValueError(
                    f"The archive contains too many JSON files (limit {MAX_ZIP_MEMBERS})."
                )
            total = 0
            for info in members:
                if info.file_size > MAX_MEMBER_BYTES:
                    warnings.append(f"Skipped oversized file: {info.filename}")
                    continue
                if total + info.file_size > MAX_TOTAL_BYTES:
                    warnings.append(
                        f"Skipped {info.filename}: total extracted size limit reached."
                    )
                    continue
                try:
                    with zf.open(info) as fh:
                        # Read at most limit+1 bytes: the declared size can be forged.
                        data = fh.read(MAX_MEMBER_BYTES + 1)
                    if len(data) > MAX_MEMBER_BYTES:
                        warnings.append(f"Skipped oversized file: {info.filename}")
                        continue
                    total += len(data)
                    docs.append((info.filename, _decode_json(data)))
                    source_files.append(info.filename)
                except Exception as exc:  # noqa: BLE001 - report and continue
                    warnings.append(f"Could not parse {info.filename}: {exc}")
    else:
        try:
            docs.append((filename, _decode_json(raw)))
            source_files.append(filename)
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"Could not parse JSON: {exc}") from None
    return docs, source_files, warnings


# --------------------------------------------------------------------------- #
# Graph assembly
# --------------------------------------------------------------------------- #
class _GraphBuilder:
    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self.edges: list[dict] = []
        self.skipped_edges = 0
        self._edge_keys: set[tuple[str, str, str]] = set()
        self._type_hints: dict[str, str] = {}

    def add_node(self, oid: str, name: str, typ: str, props: dict) -> None:
        existing = self.nodes.get(oid)
        if existing:
            if typ == "Unknown":
                typ = existing["type"]
            if name == oid:
                name = existing["name"]
            props = {**existing["properties"], **props}
        self.nodes[oid] = {"id": oid, "name": name, "type": typ, "properties": props}

    def add_edge(self, src, dst, typ, props=None, src_type=None, dst_type=None) -> None:
        src, dst = _nid(src), _nid(dst)
        if not src or not dst:
            self.skipped_edges += 1
            return
        typ = str(typ).strip() or "Related"
        key = (src, dst, typ)
        if key in self._edge_keys:
            return
        self._edge_keys.add(key)
        self.edges.append({
            "id": f"e{len(self.edges)}", "source": src, "target": dst,
            "type": typ, "properties": props or {},
        })
        for node_id, node_type in ((src, src_type), (dst, dst_type)):
            if node_type:
                self._type_hints.setdefault(node_id, _norm_type(node_type))

    def add_entity(self, rec: dict, fallback_type: str) -> None:
        oid, name, typ, props = _identity(rec, fallback_type)
        self.add_node(oid, name, typ, props)
        for src, dst, etype, stype, dtype, eprops in _entity_relationships(oid, rec):
            self.add_edge(src, dst, etype, eprops, stype, dtype)

    def add_edge_record(self, rec: dict) -> bool:
        edge = _edge_from_record(rec)
        if not edge:
            return False
        self.add_edge(
            edge["source"], edge["target"], edge["type"], edge["properties"],
            edge["source_type"], edge["target_type"],
        )
        return True

    def ingest(self, doc_name: str, payload: Any) -> None:
        meta_type = None
        if isinstance(payload, dict):
            meta = _first(payload, "meta")
            declared = _first(meta, "type")
            if isinstance(declared, str):
                meta_type = TYPE_ALIASES.get(declared.strip().lower())

            nodes = _first(payload, "nodes")
            if isinstance(nodes, list):
                for rec in nodes:
                    if isinstance(rec, dict):
                        self.add_entity(rec, "Unknown")
            edges = _first(payload, "edges")
            if isinstance(edges, list):
                for rec in edges:
                    if not (isinstance(rec, dict) and self.add_edge_record(rec)):
                        self.skipped_edges += 1

        fallback = meta_type or _type_from_filename(doc_name) or "Unknown"
        for rec in _entity_records(payload):
            if not isinstance(rec, dict):
                continue
            if not self.add_edge_record(rec):
                self.add_entity(rec, fallback)

    def finish(self) -> list[str]:
        """Create placeholder nodes for dangling endpoints; return warnings."""
        warnings: list[str] = []
        for node in self.nodes.values():
            hint = self._type_hints.get(node["id"])
            if node["type"] == "Unknown" and hint:
                node["type"] = hint

        placeholders = 0
        for edge in self.edges:
            for endpoint in (edge["source"], edge["target"]):
                if endpoint not in self.nodes:
                    self.nodes[endpoint] = {
                        "id": endpoint, "name": endpoint,
                        "type": self._type_hints.get(endpoint, "Unknown"),
                        "properties": {},
                    }
                    placeholders += 1
        if placeholders:
            warnings.append(
                f"{placeholders} relationship endpoint(s) refer to objects that are not "
                "in the imported entity files (e.g. well-known SIDs or files that were "
                "not included). They are shown as placeholder nodes."
            )
        if self.skipped_edges:
            warnings.append(
                f"{self.skipped_edges} relationship record(s) were skipped because "
                "their source or target was missing."
            )
        return warnings


def _entity_records(payload: Any) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "results"):
            value = _first(payload, key)
            if isinstance(value, list):
                return value
        if isinstance(_first(payload, "nodes"), list) or isinstance(_first(payload, "edges"), list):
            return []  # normalized format, handled separately
        # A single object may itself be a record.
        if _first(payload, "ObjectIdentifier", "source", "StartNode") is not None:
            return [payload]
    return []


def parse_upload(filename: str, raw: bytes) -> dict[str, Any]:
    """Parse an uploaded ``.json`` / ``.zip`` into ``{nodes, edges, source_files, warnings}``.

    Raises ``ValueError`` for unusable input.
    """
    docs, source_files, warnings = _load_documents(filename, raw)

    builder = _GraphBuilder()
    for doc_name, payload in docs:
        builder.ingest(doc_name, payload)
    warnings.extend(builder.finish())

    if not builder.nodes:
        warnings.append(
            "No recognizable entities were found. Check that the input is a "
            "BloodHound/SharpHound JSON export or normalized JSON."
        )
    elif not builder.edges:
        warnings.append(
            "Entities were imported, but no relationships were recognized. "
            "The graph will show isolated nodes."
        )
    return {
        "nodes": list(builder.nodes.values()),
        "edges": builder.edges,
        "source_files": source_files,
        "warnings": warnings,
    }
