# ADPathMapper

A lightweight, local, **read-only** Active Directory graph visualizer.
> Originally built in 2021; substantially rebuilt in 2026.
**Scope:** import exported data → parse entities and relationships → build a directed graph → visualize it and highlight relationship paths.

It does not connect to Active Directory, perform LDAP enumeration, scan hosts, exploit systems, execute payloads, or provide C2 functionality. It only reads files you give it.

## Features

- Import JSON files or ZIP archives containing JSON files.
- Best-effort support for BloodHound / SharpHound JSON (`data` + `meta`), **including the relationships embedded in entity files** (see below), standalone relationship records, and a simple normalized format.
- Interactive graph (Cytoscape.js): node types and colors, search, type filter, several layouts, node/edge details.
- Path search between two nodes (by ID **or exact name**), shortest paths first, with per-path isolation.
- Local FastAPI backend, no database. Cytoscape.js is vendored, so the UI works fully offline.

## Screenshot

![ADPathMapper screenshot](screenshot.png)
## Project structure

```
ADPathMapper/
├── app/
│   ├── main.py                 # FastAPI app factory, API routes, security middleware
│   ├── adapters/
│   │   └── bloodhound.py       # BloodHound/SharpHound/normalized JSON parser
│   ├── core/
│   │   └── graph_builder.py    # NetworkX graph + path search
│   └── models/
│       └── graph.py            # Pydantic schemas
├── frontend/
│   ├── index.html
│   ├── style.css
│   ├── graph.js
│   └── vendor/                 # Cytoscape.js (MIT) + its license
├── samples/
│   └── sample_graph.json       # synthetic demo data
├── tests/                      # pytest suite
├── .github/workflows/tests.yml # CI
├── pytest.ini
├── requirements.txt
└── requirements-dev.txt
```

## Requirements

- Python 3.10+

## Run on Windows

```powershell
cd ADPathMapper
py -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Run on Linux / macOS

```bash
cd ADPathMapper
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>.

## First run without a real BloodHound export

Import `samples/sample_graph.json` from the web interface. It contains synthetic demonstration data. Try source `alex@corp.local` and target `corp.local` to see two paths.

## Input compatibility

BloodHound export formats vary by edition and version, so this is a best-effort compatibility layer. Entity files look like:

```json
{
  "data": [
    {
      "ObjectIdentifier": "S-1-5-21-1-1001",
      "Properties": {"name": "ALICE@CORP.LOCAL"},
      "PrimaryGroupSID": "S-1-5-21-1-513"
    }
  ],
  "meta": {"type": "users", "version": 5}
}
```

The node type comes from `meta.type`, falling back to the file name (e.g. `20250101_users.json`) and finally to `Unknown`.

### Relationships extracted from entity files

| Entity field | Resulting edge |
|---|---|
| `Members` | member → group, `MemberOf` |
| `PrimaryGroupSID` | object → group, `MemberOf` |
| `Aces` | principal → object, edge named after `RightName` (`GenericAll`, `WriteDacl`, …) |
| `Sessions`, `PrivilegedSessions`, `RegistrySessions` | computer → user, `HasSession` |
| `LocalAdmins` / `RemoteDesktopUsers` / `DcomUsers` / `PSRemoteUsers` | principal → computer, `AdminTo` / `CanRDP` / `ExecuteDCOM` / `CanPSRemote` |
| `AllowedToDelegate`, `AllowedToAct`, `HasSIDHistory` | same-named edges |
| `ContainedBy`, `ChildObjects` | container → object, `Contains` |
| `Links` | GPO → OU/domain, `GPLink` |
| `Trusts` | domain → domain, `Trust` (direction in properties) |

Relationship endpoints that are not present in the imported files (for example well-known SIDs) are shown as placeholder nodes, and a warning is displayed. If entities import but no relationships are recognized, the warning panel says so; add a version-specific adapter for your BloodHound release if needed.

### Normalized JSON format

```json
{
  "nodes": [
    {"id": "u1", "name": "alice", "type": "User", "properties": {}}
  ],
  "edges": [
    {"id": "e1", "source": "u1", "target": "g1", "type": "MemberOf", "properties": {}}
  ]
}
```

## API

- `GET /api/health` — health check
- `POST /api/import` — upload `.json` or `.zip` as multipart field `file`
- `GET /api/graph` — current graph
- `GET /api/paths?source=<id|name>&target=<id|name>&limit=10&cutoff=8` — up to `limit` (1–50) simple directed paths with at most `cutoff` (1–20) hops, shortest first

Interactive API docs are available at `/docs`.

## Configuration

| Environment variable | Default | Purpose |
|---|---|---|
| `ADPM_MAX_UPLOAD_BYTES` | `262144000` (250 MB) | Maximum upload size |
| `ADPM_ALLOWED_HOSTS` | `127.0.0.1,localhost,[::1]` | Accepted `Host` header values (needed if you bind to another interface) |

## Important interpretation note

A graph path is only a chain of relationships represented in the imported dataset. It is not, by itself, proof that a path is exploitable, currently valid, or sufficient to compromise a privileged account. The application intentionally does not assign exploitability scores.

## Security and privacy

- The documented run command binds to `127.0.0.1`. Do not expose this server to an untrusted network; it has no authentication.
- Requests with an unexpected `Host` header (DNS rebinding) and cross-origin `POST`s are rejected.
- Responses carry a strict Content-Security-Policy; the UI loads no third-party resources.
- Uploads are size-limited, and ZIP archives are bounded by member count and extracted size.
- Imported data is held in process memory only and is never written to disk by the application.
- Treat BloodHound exports as sensitive security assessment data and never commit them to a repository.

## Development

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

## Third-party software

[Cytoscape.js](https://js.cytoscape.org/) 3.30.4 (MIT) is bundled in `frontend/vendor/`; its license is included alongside it.
