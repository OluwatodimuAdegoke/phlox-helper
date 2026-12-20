# Phlox helper

A small companion for [Immich](https://immich.app) that builds a **photo graph**: photos linked to the ones that look like them, grouped into clusters, ready for the [Phlox](https://github.com/OluwatodimuAdegoke/phlox) Android app to draw.

Immich already gives every photo an AI fingerprint (the CLIP embedding it uses for smart search). Immich's API doesn't hand those out, so the helper reads them from Immich's database, **read-only**, and serves the graph.

- **Never changes Immich.** It reads a few columns of three tables (`asset`, `asset_exif`, `smart_search`) with its own read-only database login. Immich's own files and containers stay untouched, and Immich updates as usual.
- **Only for people with an Immich login on your server.** No web page, no accounts of its own: every request is checked with Immich, and each person sees only their own photos.
- **Light.** About 100–150 MB of memory. It checks for new photos every few minutes and rebuilds only when something changed.

## Setup

You need Immich running with Docker (the official `docker-compose.yml`), and the helper runs **on the same machine as Immich**:

- it joins Immich's Docker network to reach Immich's database, which (rightly) isn't open to the rest of your network,
- `setup.sh` sets up its database login through Immich's database container,
- the Phlox app finds the helper at Immich's address.

Running it on another machine isn't supported: it would mean opening Immich's database to your network. The helper is small (about 100–150 MB of memory), so even a Raspberry Pi running Immich has room for it.

1. Make a folder for the helper next to Immich's, for example `/opt/stacks/phlox-helper`, and put [`compose.yaml`](compose.yaml) in it. With [Dockge](https://github.com/louislam/dockge) or Portainer: make a new stack and paste it in, but don't start it yet.
2. Copy [`.env.example`](.env.example) to `.env` in the same folder. The defaults fit a standard Immich install; check these two:
   - `IMMICH_DIR`: the folder with Immich's `docker-compose.yml` and `.env`.
   - `IMMICH_NETWORK`: Immich's Docker network. `docker network ls` shows it; it's usually `<immich folder name>_default`, e.g. `immich_default`.
3. In a terminal on that machine, in the helper's folder, get [`setup.sh`](setup.sh) and run it once:

   ```bash
   cd /opt/stacks/phlox-helper
   curl -fsSLO https://raw.githubusercontent.com/OluwatodimuAdegoke/phlox-helper/main/setup.sh
   sudo sh setup.sh
   ```

   (`sudo` because Dockge's folders belong to root. Without Dockge, if the folder is yours, `sh setup.sh` is enough.)
4. Start the stack (`docker compose up -d`, or "start" in Dockge).
5. Open the Phlox app: it finds the helper at the same address as Immich, on port 2290. Settings → graph helper shows whether it's working, any problem, and a "rebuild graph now" button. Your graph builds the first time the app asks.

To check from a computer: `curl http://<your server>:2290/api/health` answers `{"ok":true,…}` when the helper can read Immich's database.

### What setup.sh does

It runs a few SQL lines inside Immich's database container (`docker exec`), where Postgres trusts it, so **it needs no password**, and Immich's password is never read or stored anywhere. It:

- creates a database login `phlox_helper` if there isn't one,
- lets it **read** only the columns it uses in `asset`, `asset_exif` and `smart_search` (ids, dates, owner, type, visibility, place and fingerprint), nothing else, and makes it read-only,
- gives it a random password and puts that in the helper's `.env` (readable by its owner only).

Running it again is safe: it keeps the helper's own password (not Immich's, which it never reads) and refreshes what the login may read. The helper tells you when that's needed (Settings → graph helper in the app): only after an update that reads something new.

To read the SQL before running anything: `sh setup.sh --print`. If Immich's database doesn't run in Docker, run that SQL yourself with Postgres' admin login, then put the password you chose in `.env` as `HELPER_DB_PASSWORD=`.

## Updating

`compose.yaml` uses a version tag (`phlox-helper:0.7`). Updates within it (`0.7.1`, `0.7.2`, …) are fixes: get them with Dockge's "update", or `docker compose pull && docker compose up -d`. A new version (`0.8`) is your choice: read the [releases](https://github.com/OluwatodimuAdegoke/phlox-helper/releases), then change the tag in `compose.yaml` (or set `HELPER_IMAGE` in `.env`). Every image is built by GitHub Actions from this repository's code.

If a new version reads something new from Immich's database, the app's helper status says "run setup.sh again". Do so (`sudo sh setup.sh`, with the new version's `setup.sh`), then restart the helper.

## Security model

- **Who can use it:** anyone who can reach port 2290 can call `/api/health`, which says only whether the helper works and its version. Everything else needs a valid Immich login session, checked with your Immich server. Each person gets only their own photos' graph: ids, dates, places and cluster names, never the photos themselves.
- **Plain http:** like a default Immich install, the helper speaks plain http on your network. Keep it off the public internet; reach it from outside through a VPN such as Tailscale, or put both behind https.
- **The database:** the helper's own login reads only the columns listed above, and can't write anything.
- **No admin password anywhere:** `setup.sh` works through `docker exec`, so neither the script nor the helper ever reads Immich's database password. The helper's own password is in its `.env`, readable by root only.
- **Errors:** what the helper tells callers is kept short. Details such as hosts and users go to its log (`docker logs phlox-helper-helper-1`).

## Removing it

1. Stop and delete the stack (`docker compose down -v`) and its folder.
2. Remove its login from Immich's database:

```bash
docker exec -it immich_postgres psql -U postgres -d immich -c "DROP OWNED BY phlox_helper; DROP ROLE phlox_helper;"
```

Immich is back exactly as before.

## Settings

All in `.env` (see [`.env.example`](.env.example)):

| Setting | Default | What it is |
|---|---|---|
| `IMMICH_DIR` | `/opt/stacks/immich` | Folder with Immich's compose file and `.env` (setup.sh reads the database user and name there) |
| `IMMICH_NETWORK` | `immich_default` | Immich's Docker network |
| `DB_HOSTNAME` | `immich_postgres` | Immich's database container |
| `IMMICH_URL` | `http://immich_server:2283` | Immich's server, to check logins |
| `HELPER_PORT` | `2290` | Port the Phlox app talks to |
| `IMMICH_ML_URL` | `http://immich_machine_learning:3003` | Immich's AI service, for cluster names |
| `CLIP_MODEL` | `ViT-B-32__openai` | Immich's smart-search model (Administration › Settings › Machine Learning) |
| `CHECK_EVERY_MINUTES` | `5` | How often to look for new photos |

## How the graph is made

- **Links:** each photo to its nearest look-alikes by fingerprint (cosine similarity 0.75 or more), plus photos taken within 30 minutes of each other that look a bit alike. Each photo keeps its 4 strongest links.
- **Same place:** photos taken within 300 m and 3 hours of each other that look a bit alike are linked too.
- **Clusters:** groups of linked photos (Louvain communities). Groups of fewer than 3 float on their own.
- **Names:** the helper asks Immich's own AI (the machine-learning container) to turn about 300 everyday words ("beach", "dog", "birthday party", …) into fingerprints, once, and names each cluster with the word closest to its photos, plus its most common place: "beach · lisbon". If the AI can't be reached, clusters are named by place or month.
- **Your own changes:** rename a cluster in the app, give it another icon, or remove it, and the helper keeps that (in `/data`), tied to the cluster's photos: it stays through rebuilds and as photos are added, as long as most of the photos are still together. Each cluster also carries the word it was named with (`word`), which the app uses to pick its icon.
- **Positions:** clusters spread out by how linked they are, photos around their cluster. The app runs light physics from there.

Changes are picked up within about 5 minutes of Immich fingerprinting new photos: the helper waits until uploads settle, so a big upload is built once.

## API

All requests need an Immich login session: `Authorization: Bearer <session token>`.

- `GET /api/graph`: the graph (`clusters`, `nodes`, `links`, `version`). Sends an `ETag`; with `If-None-Match` it answers `304` when nothing changed. `202` while it's first being built.
- `POST /api/graph/rebuild`: rebuild now.
- `POST /api/clusters/name`: `{"photos": [ids], "name": "lake trip"}` names a cluster (an empty name goes back to the automatic one). At most 10,000 photos.
- `POST /api/clusters/icon`: `{"photos": [ids], "icon": "ti:beach"}` gives a cluster your own icon: a [Tabler icon](https://tabler.io/icons)'s name, or `photo:<id>` for one of your photos. An empty icon goes back to the automatic one.
- `POST /api/clusters/remove`: `{"photos": [ids], "removed": true}` removes a cluster; its photos stay, on their own. `false` brings it back.
- `GET /api/status`: how the helper and your graph are doing, and whether there's a problem (the details are in the helper's log).
- `GET /api/health`: `{"ok": true}` when it can read Immich's database (no login needed, so no details).

## When Immich updates

The helper checks on start that Immich's database still has the columns it reads. If an Immich update changes them, the app's helper status says so and the graph stops updating, rather than showing something wrong. Update the helper, or open an issue with your Immich version.

Tested with Immich 3.4.

## Development

```bash
python -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.lock
.venv/bin/pip install --no-deps -e . && .venv/bin/pip install pytest
.venv/bin/pytest
```

`requirements.lock` pins every dependency by version and hash, and the image is built from it. To change dependencies, edit `pyproject.toml`, then run `pip-compile --generate-hashes --strip-extras -o requirements.lock pyproject.toml`.

**Releases:** push a tag `vX.Y.Z`. GitHub Actions then builds `ghcr.io/oluwatodimuadegoke/phlox-helper:X.Y.Z` and `:X.Y` for amd64 and arm64.

## License

MIT
