import gzip
import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from thread_helper.app import Helper, create_app
from thread_helper.auth import Immich
from thread_helper.config import Config
from thread_helper.store import Store


def config(tmp: Path) -> Config:
    import os

    os.environ["DATA_DIR"] = str(tmp)
    os.environ["HELPER_DB_PASSWORD"] = "x"
    return Config.load()


def immich() -> Immich:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/users/me":
            if req.headers.get("authorization") == "Bearer good":
                return httpx.Response(200, json={"id": "11111111-1111-4111-8111-111111111111", "email": "me@home", "isAdmin": True})
            return httpx.Response(401)
        if req.url.path == "/api/auth/login":
            body = json.loads(req.content)
            return httpx.Response(201, json={"accessToken": "good"}) if body["password"] == "right" else httpx.Response(401)
        return httpx.Response(404)

    return Immich("http://immich", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_graph_needs_an_immich_login_and_sends_only_changes(tmp_path):
    cfg = config(tmp_path)
    h = Helper(cfg, immich=immich(), store=Store(tmp_path / "graphs"))
    owner = "11111111-1111-4111-8111-111111111111"
    c = TestClient(create_app(helper=h, background=False))

    assert c.get("/api/graph").status_code == 401
    h.health.update(database=False, schema=None, error="can't read Immich's database: host immich_postgres user thread_helper")
    assert c.get("/api/health").json() == {"ok": False, "version": c.get("/api/health").json()["version"]}
    assert "immich_postgres" not in c.get("/").text
    assert c.get("/api/graph", headers={"authorization": "Bearer bad"}).status_code == 401

    # Nothing built yet: asks to build, says so.
    r = c.get("/api/graph", headers={"authorization": "Bearer good"})
    assert r.status_code == 202
    assert h.store.state(owner).wanted.is_set()

    h.store.save(owner, "sig1", {"clusters": [], "nodes": [{"id": "a", "x": 0, "y": 0, "cluster": None}], "links": []}, 0.1)
    r = c.get("/api/graph", headers={"authorization": "Bearer good"})
    assert r.status_code == 200
    assert r.json()["nodes"][0]["id"] == "a"
    etag = r.headers["etag"]
    assert c.get("/api/graph", headers={"authorization": "Bearer good", "if-none-match": etag}).status_code == 304

    # Kept across restarts.
    again = Store(tmp_path / "graphs")
    assert json.loads(gzip.decompress(again.state(owner).built.body))["nodes"][0]["id"] == "a"


def test_status_page_signs_in_with_immich(tmp_path):
    h = Helper(config(tmp_path), immich=immich(), store=Store(tmp_path / "graphs"))
    c = TestClient(create_app(helper=h, background=False))
    assert "sign in" in c.get("/").text
    assert c.post("/sign-in", data={"email": "me@home", "password": "wrong"}).status_code == 401
    r = c.post("/sign-in", data={"email": "me@home", "password": "right"}, follow_redirects=False)
    assert r.status_code == 303
    page = c.get("/").text
    assert "me@home" in page and "rebuild graph now" in page
    assert "good" not in page, "the session never appears on the page"
