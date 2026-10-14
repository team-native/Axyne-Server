# Axyne backend server

The backend starts with Python's standard library so the foundation can run in
a clean environment before selecting a production web framework or external
database. SQLite and local file storage are intentionally isolated behind
small interfaces so those adapters can be replaced in later implementation
units.

Run locally:

```bash
python3 -m server
```

Useful environment variables:

- `AXYNE_HOST` (default `127.0.0.1`)
- `AXYNE_PORT` (default `8080`)
- `AXYNE_DATABASE` (default `data/axyne.db`)
- `AXYNE_MAX_BODY_BYTES` (default `5242880`)

Foundation endpoints:

- `GET /healthz` — process health
- `GET /readyz` — database readiness
