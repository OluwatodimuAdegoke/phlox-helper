# Phlox helper

The Phlox helper builds the photo graph for the [Phlox](https://github.com/OluwatodimuAdegoke/phlox) Android app.

[Immich](https://immich.app) already creates an AI fingerprint for every photo for its smart search. The helper reads these fingerprints from Immich's database and uses them to link similar photos into a graph. It uses its own database login, which can only read. It does not change anything in Immich. Only people with an Immich account on your server can use it, and each person only sees their own photos. It uses about 100–150 MB of memory.

## Setup

You need Immich running in Docker with the official `docker-compose.yml`. The helper must run on the same machine as Immich.

1. Create a folder for the helper, for example `/opt/stacks/phlox-helper`, and put [`compose.yaml`](compose.yaml) in it. If you use Dockge or Portainer, create a new stack with it, but don't start it yet.
2. Copy [`.env.example`](.env.example) to `.env` in the same folder. Check two settings:
   - `IMMICH_DIR`: the folder that has Immich's `docker-compose.yml`.
   - `IMMICH_NETWORK`: Immich's Docker network. Run `docker network ls` to find it. It is usually `immich_default`.
3. In the helper's folder, download and run [`setup.sh`](setup.sh):

   ```bash
   curl -fsSLO https://raw.githubusercontent.com/OluwatodimuAdegoke/phlox-helper/main/setup.sh
   sudo sh setup.sh
   ```

   This creates a database login called `phlox_helper` that can only read. It gives that login a random password and saves it in the helper's `.env`. It does not need or read Immich's database password. To see the SQL before running it, use `sh setup.sh --print`. You can run it again safely.
4. Start the stack with `docker compose up -d`, or with "start" in Dockge.
5. Open the Phlox app and go to Settings → graph helper to check that it works. The app finds the helper at your Immich address on port 2290.

## Updating

Use "update" in Dockge, or run `docker compose pull && docker compose up -d`. The version in `compose.yaml` (`0.7`) only gets bug fixes. To move to a new version, change it. If the app tells you to run `setup.sh` again, download the new `setup.sh`, run it, and restart the helper.

## Removing

```bash
docker compose down -v
docker exec -it immich_postgres psql -U postgres -d immich -c "DROP OWNED BY phlox_helper; DROP ROLE phlox_helper;"
```

## Settings

All settings are in `.env`:

| Setting | Default | What it is |
|---|---|---|
| `IMMICH_DIR` | `/opt/stacks/immich` | The folder with Immich's compose file and `.env` |
| `IMMICH_NETWORK` | `immich_default` | Immich's Docker network |
| `DB_HOSTNAME` | `immich_postgres` | Immich's database container |
| `IMMICH_URL` | `http://immich_server:2283` | Immich's server, used to check logins |
| `HELPER_PORT` | `2290` | The port the app connects to |
| `IMMICH_ML_URL` | `http://immich_machine_learning:3003` | Immich's machine learning service, used to name clusters |
| `CLIP_MODEL` | `ViT-B-32__openai` | Immich's smart search model |
| `CHECK_EVERY_MINUTES` | `5` | How often it checks for new photos |

## Security

The helper uses plain http, like Immich. Don't expose it to the internet. To use it away from home, use a VPN such as Tailscale. Every request except `/api/health` needs an Immich login.

## Development

```bash
python -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.lock
.venv/bin/pip install --no-deps -e . && .venv/bin/pip install pytest
.venv/bin/pytest
```

To publish a new image, push a tag like `v0.7.1`.

## License

MIT
