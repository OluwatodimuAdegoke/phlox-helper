"""The helper's web side: the graph for the Thread app, and a small
status page signed in with your Immich login."""

from __future__ import annotations

import html
import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Form, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from . import __version__, db, graph
from .auth import Immich, NotSignedIn, User
from .config import Config
from .store import Store

log = logging.getLogger("thread_helper")

COOKIE = "thread_helper_session"


class Helper:
    def __init__(self, cfg: Config, immich: Immich | None = None, store: Store | None = None):
        self.cfg = cfg
        self.immich = immich or Immich(cfg.immich_url)
        self.store = store or Store(cfg.data_dir / "graphs")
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
        except Exception as e:  # noqa: BLE001 - shown on the status page
            self.health.update(database=False, schema=None, error=f"can't read Immich's database: {e}")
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
            g = graph.build(lib, graph.Settings(neighbors=self.cfg.neighbors, min_similarity=self.cfg.min_similarity, min_cluster=self.cfg.min_cluster))
            b = self.store.save(owner, sig, g, time.monotonic() - started)
            st.error = None
            st.seen_signature = sig
            log.info("graph built: %d photos, %d clusters, %d links in %.1fs", b.photos, b.clusters, b.links, b.seconds)
        except Exception as e:  # noqa: BLE001
            st.error = str(e)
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
            except Exception:  # noqa: BLE001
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
        api_key = request.headers.get("x-api-key")
        return self.immich.user(token=token or request.cookies.get(COOKIE), api_key=api_key)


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

    app = FastAPI(title="Thread helper", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.helper = h

    def who(request: Request) -> User | Response:
        try:
            return h.user_from(request)
        except NotSignedIn:
            return JSONResponse({"error": "sign in with your Immich login"}, status_code=401)
        except ConnectionError as e:
            return JSONResponse({"error": str(e)}, status_code=502)

    # No login needed (the app asks "is it running?"), so it says only ok
    # or not: the details are on the status page, after signing in.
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

    @app.post("/api/graph/rebuild")
    def rebuild_api(request: Request):
        u = who(request)
        if isinstance(u, Response):
            return u
        h.want(u.id)
        return JSONResponse({"status": "building"}, status_code=202)

    # ── status page ──

    @app.get("/", response_class=HTMLResponse)
    def status(request: Request):
        token = request.cookies.get(COOKIE)
        user = None
        if token:
            try:
                user = h.immich.user(token=token)
            except (NotSignedIn, ConnectionError):
                user = None
        return HTMLResponse(page(h, user))

    @app.post("/sign-in")
    def sign_in(email: str = Form(...), password: str = Form(...)):
        try:
            token = h.immich.sign_in(email, password)
        except ConnectionError as e:
            return HTMLResponse(page(h, None, problem=str(e)), status_code=502)
        if not token:
            return HTMLResponse(page(h, None, problem="wrong email or password"), status_code=401)
        r = RedirectResponse("/", status_code=303)
        r.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=7 * 24 * 3600)
        return r

    @app.post("/sign-out")
    def sign_out(request: Request):
        token = request.cookies.get(COOKIE)
        if token:
            h.immich.sign_out(token)
        r = RedirectResponse("/", status_code=303)
        r.delete_cookie(COOKIE)
        return r

    @app.post("/rebuild")
    def rebuild_page(request: Request):
        token = request.cookies.get(COOKIE)
        try:
            u = h.immich.user(token=token)
        except (NotSignedIn, ConnectionError):
            return RedirectResponse("/", status_code=303)
        h.want(u.id)
        return RedirectResponse("/", status_code=303)

    return app


def _ago(t: float | None) -> str:
    if not t:
        return "never"
    s = int(time.time() - t)
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{s // 60} minutes ago"
    if s < 129600:
        return f"{s // 3600} hours ago"
    return f"{s // 86400} days ago"


def page(h: Helper, user: User | None, problem: str | None = None) -> str:
    e = html.escape
    hl = h.health
    db_line = "not checked yet" if hl.get("database") is None else ("ok" if hl.get("schema") else ("reachable, but " if hl.get("database") else "") + "problem")
    rows = [("helper", f"v{__version__}"), ("immich's database", db_line), ("checks for changes", f"every {h.cfg.check_every_minutes} min")]
    body = ""
    if hl.get("error"):
        body += f'<p class="bad">{e(hl["error"]) if user else "something is wrong: sign in to see what."}</p>'
    if user is None:
        body += f"""
        <form method="post" action="/sign-in">
          <p>sign in with your immich login to see your graph.</p>
          {f'<p class="bad">{e(problem)}</p>' if problem else ''}
          <label>email<input name="email" type="email" autocomplete="username" required></label>
          <label>password<input name="password" type="password" autocomplete="current-password" required></label>
          <button>sign in</button>
        </form>"""
    else:
        st = h.store.state(user.id)
        b = st.built
        rows += [
            ("signed in as", user.email),
            ("graph", "building…" if st.building else ("not built yet" if b is None else f"built {_ago(b.built_at)}, in {b.seconds:.1f} s")),
        ]
        if b:
            rows += [("photos", f"{b.photos:,}"), ("clusters", f"{b.clusters:,}"), ("links", f"{b.links:,}")]
        if st.error:
            body += f'<p class="bad">last build failed: {e(st.error)}</p>'
        body += """
        <form method="post" action="/rebuild"><button>rebuild graph now</button></form>
        <form method="post" action="/sign-out"><button class="quiet">sign out</button></form>"""
    table = "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in rows)
    refresh = '<meta http-equiv="refresh" content="5">' if user and h.store.state(user.id).building else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">{refresh}
<title>thread helper</title>
<style>
:root{{--bg:#f6f3ee;--ink:#1c1a17;--muted:#8a847b;--line:#e3ddd3;--accent:#ff6a1a}}
@media (prefers-color-scheme:dark){{:root{{--bg:#121212;--ink:#ece8e1;--muted:#8a847b;--line:#2a2826}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 ui-sans-serif,system-ui,sans-serif}}
main{{max-width:520px;margin:0 auto;padding:40px 20px}}
h1{{font-size:40px;font-weight:500;letter-spacing:-1px;margin:0 0 24px}}
h1 span{{color:var(--accent)}}
table{{width:100%;border-collapse:collapse;font:13px ui-monospace,monospace}}
th,td{{padding:10px 0;border-bottom:1px solid var(--line);text-align:left}}
th{{color:var(--muted);font-weight:400;width:45%}}
form{{margin-top:24px}} label{{display:block;margin:12px 0;color:var(--muted);font:12px ui-monospace,monospace}}
input{{display:block;width:100%;box-sizing:border-box;margin-top:4px;padding:10px;border:1px solid var(--line);border-radius:8px;background:transparent;color:var(--ink);font:15px system-ui}}
button{{padding:10px 16px;border:0;border-radius:8px;background:var(--accent);color:#fff;font:14px system-ui;cursor:pointer}}
button.quiet{{background:transparent;color:var(--muted);padding-left:0}}
.bad{{color:#d4441c}}
</style></head><body><main>
<h1>thread helper<span>.</span></h1>
<table>{table}</table>
{body}
</main></body></html>"""


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Not every login check with Immich: only problems.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = Config.load()
    uvicorn.run(create_app(cfg), host="0.0.0.0", port=cfg.port, log_level="warning", proxy_headers=False)


if __name__ == "__main__":
    main()
