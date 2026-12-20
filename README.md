# Phlox helper

Builds a **photo graph** for the [Phlox](https://github.com/OluwatodimuAdegoke/phlox) Android app from the AI fingerprints [Immich](https://immich.app) already makes for smart search. It reads them from Immich's database with its own **read-only** login, never changes Immich, and only answers people with an Immich login (each sees only their own photos). About 100–150 MB of memory.

## Setup

You need Immich running with Docker (the official `docker-compose.yml`). The helper runs **on the same machine**, on Immich's Docker network.

1. Make a folder next to Immich's, e.g. `/opt/stacks/phlox-helper`, and put [`compose.yaml`](compose.yaml) in it (in Dockge or Portainer: a new stack; don't start it yet).
2. Copy [`.env.example`](.env.example) to `.env`. Check `IMMICH_DIR` (the folder with Immich's `docker-compose.yml`) and `IMMICH_NETWORK` (see `docker network ls`, usually `immich_default`).
3. In that folder, run [`setup.sh`](setup.sh) once:

   ```bash
   curl -fsSLO https://raw.githubusercontent.com/OluwatodimuAdegoke/phlox-helper/main/setup.sh
   sudo sh setup.sh
   ```

   It creates the read-only login `phlox_helper` through Immich's database container and saves its new random password in `.env`. It never reads Immich's own password. `sh setup.sh --print` shows the SQL first. Running it again is safe.
4. Start the stack (`docker compose up -d`).
5. In the Phlox app, Settings → graph helper shows whether it's working. It's found at Immich's address on port 2290.

## Updating

Dockge's "update", or `docker compose pull && docker compose up -d`. The tag in `compose.yaml` (`0.7`) gets fixes only; for a new version, change it. If the app says "run setup.sh again", do so with the new `setup.sh` and restart the helper.

## Removing

```bash
docker compose down -v
docker exec -it immich_postgres psql -U postgres -d immich -c "DROP OWNED BY phlox_helper; DROP ROLE phlox_helper;"
```

## Settings

In `.env`:

| Setting | Default | What it is |
|---|---|---|
| `IMMICH_DIR` | `/opt/stacks/immich` | Folder with Immich's compose file and `.env` |
| `IMMICH_NETWORK` | `immich_default` | Immich's Docker network |
| `DB_HOSTNAME` | `immich_postgres` | Immich's database container |
| `IMMICH_URL` | `http://immich_server:2283` | Immich's server, to check logins |
| `HELPER_PORT` | `2290` | Port the app talks to |
| `IMMICH_ML_URL` | `http://immich_machine_learning:3003` | Immich's AI service, for cluster names |
| `CLIP_MODEL` | `ViT-B-32__openai` | Immich's smart-search model |
| `CHECK_EVERY_MINUTES` | `5` | How often to look for new photos |

## Security

Plain http, like Immich: keep it off the public internet and reach it from outside through a VPN such as Tailscale. Everything except `/api/health` needs an Immich login.

## Development

```bash
python -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.lock
.venv/bin/pip install --no-deps -e . && .venv/bin/pip install pytest
.venv/bin/pytest
```

Push a tag `vX.Y.Z` to build and publish the image.

## License

MIT
