"""The helper's API, for the Phlox app. Every answer but /api/health
needs an Immich login."""

from __future__ import annotations

import logging
import re
import threading
import time
from contextlib import asynccontextmanager

from fastapi import Body, FastAPI, Request, Response
from fastapi.responses import JSONResponse

from . import __version__, db, graph, labels
from .auth import Immich, NotSignedInError, TooManyError, User
from .config import Config
from .store import Store

log = logging.getLogger("phlox_helper")

# A rename: at most this many photos, sent as Immich's ids, in this many bytes.
MAX_PHOTOS = 10_000
MAX_BODY = 1_000_000
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
# A cluster's own icon: a Tabler icon's name, or one of your photos.
ICON = re.compile(r"ti:[a-z0-9-]{1,60}|photo:" + UUID.pattern)

class Helper:
    def __init__(self, cfg: Config, immich: Immich | None = None, store: Store | None = None):
        self.cfg = cfg
        self.immich = immich or Immich(cfg.immich_url)
        self.store = store or Store(cfg.data_dir / "graphs")
        self.namer = labels.Namer(cfg.ml_url, cfg.clip_model, cfg.data_dir)
        self.health: dict = {"database": None, "schema": None, "error": None, "checked": None}
        self._stop = threading.Event()
        self._wake = threading.Event()

    # ── database ──

    def _conn(self):
        conn = db.connect(self.cfg)
        db.check_schema(conn)
        return conn

    def check_health(self) -> None:
        try:
            with self._conn():
                pass
            self.health.update(database=True, schema=True, error=None)
        except db.SchemaChanged as e:
            self.health.update(database=True, schema=False, error=str(e))
        except db.NotSetUpError as e:
            log.warning("%s", e)
            self.health.update(database=False, schema=None, error=str(e))
        except Exception as e:  # noqa: BLE001
            # The details (host, user) go to the log, not to the app.
            log.warning("can't read Immich's database: %s", e)
            self.health.update(database=False, schema=None, error="can't read Immich's database. see the helper's log")
        self.health["checked"] = time.time()

    def rebuild(self, owner: str, force: bool = False) -> None:
        st = self.store.state(owner)
        with self.store.lock:
            if st.building:
                return
            st.building = True
        try:
            started = time.monotonic()
            with self._conn() as conn:
                sig = db.signature(conn, owner)
                if not force and st.built and st.built.signature == sig:
                    return
                lib = db.library(conn, owner)
            g = graph.build(lib, graph.Settings(neighbors=self.cfg.neighbors, min_similarity=self.cfg.min_similarity, min_cluster=self.cfg.min_cluster), namer=self.namer)
            with st.lock:
                names = self.store.prune_names(owner, set(lib.ids))
                b = self.store.save(owner, sig, graph.apply_names(g, names), time.monotonic() - started)
            st.error = None
            st.seen_signature = sig
            log.info("graph built: %d photos, %d clusters, %d links in %.1fs", b.photos, b.clusters, b.links, b.seconds)
        except Exception as e:  # noqa: BLE001
            st.error = "the last build failed. see the helper's log"
            log.warning("graph build failed: %s", e)
        finally:
            st.building = False

    def tick(self) -> None:
        """Every few minutes: rebuild graphs whose photos changed since the
        last check and then held still (so a big upload is built once)."""
        self.check_health()
        if not self.health.get("schema"):
            return
        for owner, st in list(self.store.owners.items()):
            if st.wanted.is_set():
                st.wanted.clear()
                self.rebuild(owner, force=True)
                continue
            try:
                with self._conn() as conn:
                    sig = db.signature(conn, owner)
            except Exception as e:  # noqa: BLE001
                log.warning("check failed: %s", e)
                continue
            if st.built and st.built.signature == sig:
                st.seen_signature = sig
                continue
            if st.built is None or st.seen_signature == sig:
                self.rebuild(owner)
            else:
                st.seen_signature = sig  # still changing: build next time

    def loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                log.warning("check failed: %s", e)
            self._wake.wait(self.cfg.check_every_minutes * 60)
            self._wake.clear()

    def want(self, owner: str) -> None:
        self.store.state(owner).wanted.set()
        self._wake.set()

    # ── who's asking ──

    def user_from(self, request: Request) -> User:
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.lower().startswith("bearer ") else None
        return self.immich.user(token, request.client.host if request.client else "")


def create_app(cfg: Config | None = None, helper: Helper | None = None, background: bool = True) -> FastAPI:
    h = helper or Helper(cfg or Config.load())

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        t = None
        if background:
            t = threading.Thread(target=h.loop, name="rebuild", daemon=True)
            t.start()
        yield
        h._stop.set()
        h._wake.set()

    app = FastAPI(title="Phlox helper", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.helper = h

    @app.middleware("http")
    async def limit_size(request: Request, call_next):
        # Nothing the app sends is big: refuse large bodies before reading them.
        try:
            size = int(request.headers.get("content-length") or 0)
        except ValueError:
            size = MAX_BODY + 1
        if size > MAX_BODY or (request.method == "POST" and "chunked" in request.headers.get("transfer-encoding", "")):
            return JSONResponse({"error": "too big"}, status_code=413)
        return await call_next(request)

    def who(request: Request) -> User | Response:
        try:
            return h.user_from(request)
        except NotSignedInError:
            return JSONResponse({"error": "sign in with your Immich login"}, status_code=401)
        except TooManyError:
            return JSONResponse({"error": "too many tries. wait a minute"}, status_code=429)
        except ConnectionError as e:
            # Immich's address stays in the log: anyone can send a token.
            log.warning("%s", e)
            return JSONResponse({"error": "can't reach Immich"}, status_code=502)

    # No login needed (the app asks "is it running?"), so it says only ok
    # or not: the details are in /api/status, after signing in.
    @app.get("/api/health")
    def health():
        return {"ok": bool(h.health.get("schema")), "version": __version__}

    @app.get("/api/graph")
    def get_graph(request: Request):
        u = who(request)
        if isinstance(u, Response):
            return u
        st = h.store.state(u.id)
        b = st.built
        if b is None:
            if not st.building:
                h.want(u.id)
            return JSONResponse({"status": "building", "error": st.error}, status_code=202, headers={"retry-after": "10"})
        etag = f'"{b.version}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"etag": etag})
        return Response(b.body, media_type="application/json", headers={"content-encoding": "gzip", "etag": etag, "cache-control": "no-cache"})

    @app.get("/api/status")
    def status(request: Request):
        """How the helper and your graph are doing, with details."""
        u = who(request)
        if isinstance(u, Response):
            return u
        st = h.store.state(u.id)
        b = st.built
        return {
            "version": __version__,
            "database": h.health.get("database"),
            "schema": h.health.get("schema"),
            "problem": h.health.get("error"),
            "checkEveryMinutes": h.cfg.check_every_minutes,
            "building": st.building or st.wanted.is_set(),
            "lastError": st.error,
            "graph": None if b is None else {"builtAt": b.built_at, "seconds": b.seconds, "photos": b.photos, "clusters": b.clusters, "links": b.links},
        }

    def change(request: Request, body: dict, **changes: str | bool):
        """Saves a change to a cluster (by its photos) and puts it on the
        graph at once."""
        u = who(request)
        if isinstance(u, Response):
            return u
        photos = body.get("photos")
        if not isinstance(photos, list) or not 0 < len(photos) <= MAX_PHOTOS or not all(isinstance(p, str) and UUID.fullmatch(p) for p in photos):
            return JSONResponse({"error": "send photos (ids)"}, status_code=400)
        st = h.store.state(u.id)
        with st.lock:
            names = h.store.set_mark(u.id, photos, **changes)
            g = h.store.graph(u.id)
            if g is None or st.built is None:
                return {"version": None}
            b = h.store.save(u.id, st.built.signature, graph.apply_names(g, names), st.built.seconds)
        return {"version": b.version}

    @app.post("/api/clusters/name")
    def name_cluster(request: Request, body: dict = Body(...)):
        """Renames a cluster, by its photos: {"photos": [ids], "name": "lake
        trip"}. An empty name goes back to the automatic one."""
        name = body.get("name") or ""
        if not isinstance(name, str):
            return JSONResponse({"error": "send photos (ids) and a name"}, status_code=400)
        return change(request, body, name=name)

    @app.post("/api/clusters/icon")
    def icon_cluster(request: Request, body: dict = Body(...)):
        """Gives a cluster your own icon: {"photos": [ids], "icon":
        "ti:beach"} (a Tabler icon's name) or "photo:<id>" (one of your
        photos). An empty icon goes back to the automatic one."""
        icon = body.get("icon") or ""
        if not isinstance(icon, str) or not (icon == "" or ICON.fullmatch(icon)):
            return JSONResponse({"error": "send photos (ids) and an icon"}, status_code=400)
        return change(request, body, icon=icon)

    @app.post("/api/clusters/remove")
    def remove_cluster(request: Request, body: dict = Body(...)):
        """Removes a cluster (its photos stay, on their own): {"photos":
        [ids], "removed": true}; false brings it back."""
        removed = body.get("removed", True)
        if not isinstance(removed, bool):
            return JSONResponse({"error": "send photos (ids) and removed"}, status_code=400)
        return change(request, body, removed=removed)

    @app.post("/api/graph/rebuild")
    def rebuild_api(request: Request):
        u = who(request)
        if isinstance(u, Response):
            return u
        h.want(u.id)
        return JSONResponse({"status": "building"}, status_code=202)

    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Not every login check with Immich: only problems.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = Config.load()
    uvicorn.run(create_app(cfg), host="0.0.0.0", port=cfg.port, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()
