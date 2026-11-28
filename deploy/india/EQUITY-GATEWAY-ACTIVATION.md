# India private Equity gateway — staged configuration (EI-7E D1-A)

**STAGED AND INACTIVE. Activation is NOT AUTHORIZED.** EI-7E D1-A prepared and
statically checked this configuration only. No container was built or started,
no Caddy was reloaded, no database was provisioned, and no behaviour below has
been verified on a running system. Governance: EI-7 Decision Register,
section 15 (EI7E-D01 to EI7E-D07B); design, section 25.

## What is staged

| File | Role | Read by the default deployment |
|---|---|---|
| `compose.equity.staged.yaml` | Opt-in overlay: the `india-equity-api` service, and the remount of the staged Caddyfile in `india-web` | No |
| `Caddyfile.equity.staged` | The active `Caddyfile` plus the five Equity GET routes, byte for byte otherwise | No |
| this file | Activation prerequisites, proposal and rollback | — |

`compose.yaml` and `Caddyfile` are unchanged. Compose reads the overlay only
when it is named with a second `--file`; nothing in this repository names it
(the systemd unit, the Windows wrapper and the runbooks use `compose.yaml`
alone). Selecting the overlay is the single switch that both starts the
Equity service and installs its routes, so neither can appear without the
other.

## Staged topology (EI7E-D03, EI7E-D04)

```text
browser ─SSH tunnel─▶ 127.0.0.1:8081 ─▶ india-web: Caddy :8080 (basic auth)
                                          │ /api/equity/... (five GET families)
                                          ▼ 127.0.0.1:8001, shared network namespace
                                        india-equity-api: northstar-equity-api
                                          │ read-only bind mount of the Equity directory
                                          ▼
                                        /equity/equity.sqlite3  (dedicated; not the Futures file)
```

- Listener: `--host 127.0.0.1 --port 8001`, explicit. Port 8001 is the E1
  default; the source shows no other listener on it in `india-web`'s namespace
  (Caddy listens on `:8080`, its admin endpoint is off). To be verified on the
  host.
- No published port, no network of its own, no `expose`, no host networking.
- Environment: only `NORTHSTAR_EQUITY_SQLITE_PATH=/equity/equity.sqlite3`. No
  Futures setting, no `NORTHSTAR_DATABASE`, no provider token, no `.env`
  inheritance.
- Storage: the host directory `NORTHSTAR_EQUITY_SQLITE_HOST_DIR` (required, no
  default) mounted read-only at `/equity`, never created by Compose. The
  directory is mounted, not the file, so SQLite sees a hot rollback journal
  beside the file and refuses the read.
- Gateway: one anchored `path_regexp` for the five families after `/api` is
  stripped, `GET` only, the existing basic authentication first, and
  `header_up -Authorization` so the credential never reaches the Equity API.
  Every other path keeps answering 404.

## Prerequisites before any activation (none is satisfied by D1-A)

1. A separate owner authorization for activation (D1 activation, then V1).
2. **EI7E-D05:** an approved, provisioned Equity database — provisioning
   authority, source authority and lineage, the initialization procedure,
   hot-journal recovery ownership, and acceptance evidence.
3. The database file at `<host directory>/equity.sqlite3`, readable by uid
   10001 (the image's `northstar` user), in rollback-journal mode (header bytes
   18 and 19 are 1 and 1), with no `-wal` or `-shm` file.
4. The read-only mount and the isolation from Futures storage verified.
5. An image containing `northstar-equity-api` (any build of this repository
   after E1; the currently deployed `northstar-api:india` predates it).
6. The Caddy image pinned and the staged Caddyfile validated with that version
   (`caddy validate`, `caddy adapt`); the web image currently uses the
   floating `caddy:2-alpine`.
7. Basic-authentication credentials provisioned through the existing `.env`
   mechanism (`NORTHSTAR_BASIC_AUTH_USER`, `NORTHSTAR_BASIC_AUTH_HASH`); the
   Equity routes reuse the India login unless the owner decides otherwise.
8. A regression plan for the Indian Futures dashboard and operations.

## Activation proposal — NOT AUTHORIZED, do not run

Every Compose command after activation must name both files, or the next
`docker compose up` recreates `india-web` with the plain Caddyfile and leaves
the Equity container behind.

```sh
# DEPLOYMENT MACHINE, under a future activation authorization only
cd /opt/northstar-india/northstar-api/deploy/india
export NORTHSTAR_EQUITY_SQLITE_HOST_DIR='<the approved, provisioned Equity directory>'
docker compose --file compose.yaml --file compose.equity.staged.yaml config --quiet
docker compose --file compose.yaml --file compose.equity.staged.yaml build india-equity-api
docker compose --file compose.yaml --file compose.equity.staged.yaml up -d india-web india-equity-api
```

## Verification owed on the host (V1)

- Unauthenticated and wrongly authenticated requests are refused before the API.
- The five families are proxied and every other path or method is 404, under
  the deployed Caddy version: encoded separators, double encoding, dot
  segments, case variants and trailing slashes included.
- The `Authorization` header does not reach the Equity process; no log records
  a credential, a path or a secret.
- The Equity process listens only on 127.0.0.1:8001 in `india-web`'s namespace;
  `india-operations` and `india-api` cannot connect; no host port exists.
- The mount is read-only and holds only the Equity directory; the database and
  its directory are unchanged after requests.
- Restart behaviour of `india-web` and `india-equity-api` (a recreated
  `india-web` takes the shared namespace with it).
- `/equity/health` answers READABLE only for the approved database.
- The Futures dashboard, its gateway rules and the daily operation are unchanged.

## Rollback proposal — NOT AUTHORIZED, do not run

Return `india-web` to the plain Caddyfile and remove the Equity container; the
Equity database directory, the Futures volume and the Caddy volumes are kept.

```sh
cd /opt/northstar-india/northstar-api/deploy/india
docker compose --file compose.yaml --file compose.equity.staged.yaml stop india-equity-api
docker compose --file compose.yaml --file compose.equity.staged.yaml rm --force india-equity-api
docker compose --file compose.yaml up -d india-web
```

## Known limitations

- The gateway pattern refuses a symbol made only of dots (`.`, `..`): such a
  segment is a path dot segment. Core accepts it as a `Symbol`; no NSE listing
  is named so. Every other canonical symbol, issuance identity, date and
  base64url strategy segment passes, and the API still validates each value.
- Static tests cannot show how the deployed Caddy normalizes or decodes paths;
  V1 must.
- Privacy is the deployment boundary; the Equity process has no
  authentication of its own.
