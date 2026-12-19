# Thread helper

A small companion for [Immich](https://immich.app) that builds a **photo graph**: photos linked to the ones that look like them, grouped into clusters, ready for the [Thread](https://github.com/OluwatodimuAdegoke/thread) Android app to draw.

Immich already gives every photo an AI fingerprint (the CLIP embedding it uses for smart search). Immich's API doesn't hand those out, so the helper reads them from Immich's database, **read-only**, and serves the graph.

- **Never changes Immich.** It reads a few columns of three tables (`asset`, `asset_exif`, `smart_search`) with its own read-only database login. Immich's own files and containers stay untouched, and Immich updates as usual.
- **Only for people with an Immich login on your server.** No web page, no accounts of its own: Every request is checked with Immich, and each person sees only their own photos.
- **Light.** About 100–150 MB of memory. It checks for new photos every few minutes and rebuilds only when something changed.

## Setup

You need Immich running with Docker (the official `docker-compose.yml`), and the helper runs **on the same machine as Immich**:

- it joins Immich's Docker network to reach Immich's database, which (rightly) isn't open to the rest of your network,
- the setup step reads Immich's `.env` from that machine,
- the Thread app finds the helper at Immich's address.

Running it on another machine isn't supported: it would mean opening Immich's database to your network. The helper is small (about 100–150 MB of memory), so even a Raspberry Pi running Immich has room for it.

1. Make a folder for the helper next to Immich's, for example `/opt/stacks/thread-helper`, and put [`compose.yaml`](compose.yaml) in it. With [Dockge](https://github.com/louislam/dockge) or Portainer: make a new stack and paste it in.
2. Copy [`.env.example`](.env.example) to `.env` in the same folder. The defaults fit a standard Immich install; check these two:
   - `IMMICH_DIR`: the folder with Immich's `docker-compose.yml` and `.env`.
   - `IMMICH_NETWORK`: Immich's Docker network. `docker network ls` shows it; it's usually `<immich folder name>_default`, e.g. `immich_default`.
3. Start the stack (`docker compose up -d`, or "start" in Dockge).
4. Open the Thread app: it finds the helper at the same address as Immich, on port 2290. Settings → graph helper shows whether it's working, any problem, and a "rebuild graph now" button. Your graph builds the first time the app asks.

To check from a computer: `curl http://<your server>:2290/api/health` answers `{"ok":true,…}` when the helper can read Immich's database.

### What the setup step does

The stack has two parts: `setup` does its job in a few seconds each time the stack starts, then sleeps until the stack stops (doing nothing, so the stack shows as running); `helper` starts once setup is done and does the real work.

`setup` is the only part that reads Immich's `.env` (mounted read-only), to get Immich's database password for a moment. With it, it:

- creates a database login `thread_helper` if there isn't one,
- lets it **read** only the columns it uses in `asset`, `asset_exif` and `smart_search` (ids, dates, owner, type, visibility, place and fingerprint), nothing else, and makes it read-only,
- gives it a new random password and hands that to the helper.

The helper itself never sees Immich's database password.

### Manual setup instead

If you'd rather not let the stack read Immich's `.env`, create the login yourself:

```bash
docker exec -it immich_postgres psql -U postgres -d immich
```

```sql
CREATE ROLE thread_helper LOGIN PASSWORD 'choose-a-long-password';
ALTER ROLE thread_helper SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE immich TO thread_helper;
GRANT USAGE ON SCHEMA public TO thread_helper;
GRANT SELECT (id, "ownerId", type, "localDateTime", "fileCreatedAt", "deletedAt", visibility, "updatedAt") ON asset TO thread_helper;
GRANT SELECT ("assetId", city, country, latitude, longitude, "updatedAt") ON asset_exif TO thread_helper;
GRANT SELECT ("assetId", embedding) ON smart_search TO thread_helper;
```

(Use your own database user and name if you changed `DB_USERNAME` or `DB_DATABASE_NAME` in Immich's `.env`.)

Then, in the helper's `.env`, set `AUTO_SETUP=false` and `HELPER_DB_PASSWORD=` to the same password, and delete the `.env:/immich.env:ro` line from the `setup` service in `compose.yaml`.

## Updating

`compose.yaml` uses a version tag (`thread-helper:0.4`): updates within it (`0.4.1`, `0.4.2`, …) are fixes, picked up with Dockge's "update" or `docker compose pull && docker compose up -d`. A new version (`0.5`) is your choice: change the tag in `compose.yaml` (or set `HELPER_IMAGE` in `.env`) after reading the [releases](https://github.com/OluwatodimuAdegoke/thread-helper/releases). Every image is built by GitHub Actions from this repository's code.

## Security model

- **Who can use it:** anyone who can reach port 2290 can call `/api/health`, which says only whether it works and its version. Everything else needs a valid Immich login session, checked with your Immich server; each person gets only their own photos' graph (ids, dates, places and cluster names, never the photos themselves).
- **Plain http:** like a default Immich install, the helper speaks plain http on your network. Keep it off the public internet; reach it from outside through a VPN such as Tailscale, or put both behind https.
- **The database:** the helper's own login reads only the columns listed above, and can't write anything. Immich's admin password never reaches the helper.
- **The setup container** has Immich's `.env` (with the database admin password) mounted read-only while it runs, and it keeps running, idle, so the stack shows as running. It has no open ports and does nothing after setup. If you'd rather it never sees that file, use the manual setup.

## Removing it

1. Stop and delete the stack (`docker compose down -v`).
2. Remove its login from Immich's database:

```bash
docker exec -it immich_postgres psql -U postgres -d immich -c "DROP OWNED BY thread_helper; DROP ROLE thread_helper;"
```

Immich is back exactly as before.

## Settings

All in `.env` (see [`.env.example`](.env.example)):

| Setting | Default | What it is |
|---|---|---|
| `IMMICH_DIR` | `/opt/stacks/immich` | Folder with Immich's compose file and `.env` |
| `IMMICH_NETWORK` | `immich_default` | Immich's Docker network |
| `DB_HOSTNAME` | `immich_postgres` | Immich's database container |
| `IMMICH_URL` | `http://immich_server:2283` | Immich's server, to check logins |
| `HELPER_PORT` | `2290` | Port the Thread app talks to |
| `IMMICH_ML_URL` | `http://immich_machine_learning:3003` | Immich's AI service, for cluster names |
| `CLIP_MODEL` | `ViT-B-32__openai` | Immich's smart-search model (Administration › Settings › Machine Learning) |
| `CHECK_EVERY_MINUTES` | `5` | How often to look for new photos |
| `AUTO_SETUP` | `true` | `false` for manual setup |

## How the graph is made

- **Links:** each photo to its nearest look-alikes by fingerprint (cosine similarity 0.75 or more), plus photos taken within 30 minutes of each other that look a bit alike. Each photo keeps its 4 strongest links.
- **Same place:** photos taken within 300 m and 3 hours of each other that look a bit alike are linked too.
- **Clusters:** groups of linked photos (Louvain communities). Groups of fewer than 3 float on their own.
- **Names:** the helper asks Immich's own AI (the machine-learning container) to turn about 300 everyday words ("beach", "dog", "birthday party", …) into fingerprints, once, and names each cluster with the word closest to its photos, plus its most common place: "beach · montgomery". If the AI can't be reached, clusters are named by place or month.
- **Your own names:** rename a cluster in the app and the helper keeps the name (in `/data`), tied to the cluster's photos: it stays through rebuilds and as photos are added, as long as most of the photos are still together.
- **Positions:** clusters spread out by how linked they are, photos around their cluster. The app runs light physics from there.

Changes are picked up within about 5 minutes of Immich fingerprinting new photos: the helper waits until uploads settle, so a big upload is built once.

## API

All requests need an Immich login session: `Authorization: Bearer <session token>`.

- `GET /api/graph`: the graph (`clusters`, `nodes`, `links`, `version`). Sends an `ETag`; with `If-None-Match` it answers `304` when nothing changed. `202` while it's first being built.
- `POST /api/graph/rebuild`: rebuild now.
- `POST /api/clusters/name`: `{"photos": [ids], "name": "lake trip"}` names a cluster (an empty name goes back to the automatic one). At most 10,000 photos.
- `GET /api/status`: how the helper and your graph are doing, and whether there's a problem (the details are in the helper's log).
- `GET /api/health`: `{"ok": true}` when it can read Immich's database (no login needed, so no details).

## When Immich updates

The helper checks on start that Immich's database still has the columns it reads. If an Immich update changes them, the app's helper status says so and the graph stops updating, rather than showing something wrong. Update the helper, or open an issue with your Immich version.

Tested with Immich 3.4.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

## License

MIT
