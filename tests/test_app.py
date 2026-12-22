import gzip
import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from phlox_helper.app import Helper, create_app
from phlox_helper.auth import Immich
from phlox_helper.config import Config
from phlox_helper.store import Store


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
    h.health.update(database=False, schema=None, error="can't read Immich's database: host immich_postgres user phlox_helper")
    assert c.get("/api/health").json() == {"ok": False, "version": c.get("/api/health").json()["version"]}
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


def test_status_needs_a_login_and_shows_details(tmp_path):
    h = Helper(config(tmp_path), immich=immich(), store=Store(tmp_path / "graphs"))
    c = TestClient(create_app(helper=h, background=False))
    assert c.get("/api/status").status_code == 401
    h.health.update(database=False, schema=None, error="can't read Immich's database: host immich_postgres")
    j = c.get("/api/status", headers={"authorization": "Bearer good"}).json()
    assert j["problem"].startswith("can't read") and j["graph"] is None
    assert c.post("/api/graph/rebuild", headers={"authorization": "Bearer good"}).status_code == 202
    assert c.get("/api/status", headers={"authorization": "Bearer good"}).json()["building"] is True
    assert c.get("/").status_code == 404, "no web page"


def ids(*letters: str) -> list[str]:
    """Immich-style ids, one per letter."""
    return [f"{ord(x):08x}-0000-4000-8000-000000000000" for x in letters]


def test_renamed_clusters_keep_their_names(tmp_path):
    from phlox_helper.graph import apply_names

    cfg = config(tmp_path)
    h = Helper(cfg, immich=immich(), store=Store(tmp_path / "graphs"))
    owner = "11111111-1111-4111-8111-111111111111"
    c = TestClient(create_app(helper=h, background=False))
    auth = {"authorization": "Bearer good"}
    a, b, cc, d, e, f, g_, x = ids(*"abcdefgx")
    g = {"clusters": [{"id": "c0", "label": "beach", "photos": [a, b, cc, d]}, {"id": "c1", "label": "dog", "photos": [e, f, g_]}], "nodes": [], "links": []}
    h.store.save(owner, "sig1", g, 0.1)
    before = c.get("/api/graph", headers=auth).headers["etag"]

    assert c.post("/api/clusters/name", json={"photos": [a, b, cc, d], "name": "lake trip"}).status_code == 401
    r = c.post("/api/clusters/name", headers=auth, json={"photos": [a, b, cc, d], "name": "lake trip"})
    assert r.status_code == 200
    r = c.get("/api/graph", headers={**auth, "if-none-match": before})
    assert r.status_code == 200, "a rename is a new version"
    labels = {x["id"]: (x["label"], x.get("named")) for x in r.json()["clusters"]}
    assert labels == {"c0": ("lake trip", True), "c1": ("dog", None)}

    # A rebuild where the cluster gained a photo keeps the name; a different group doesn't get it.
    rebuilt = {"clusters": [{"id": "c5", "label": "sea", "photos": [a, b, cc, d, x]}, {"id": "c6", "label": "dog", "photos": [e, f, g_, a]}], "nodes": [], "links": []}
    apply_names(rebuilt, h.store.names(owner))
    assert [x["label"] for x in rebuilt["clusters"]] == ["lake trip", "dog"]

    # Names whose photos are all gone are forgotten.
    assert h.store.prune_names(owner, {e}) == []

    # An empty name goes back to the automatic one.
    c.post("/api/clusters/name", headers=auth, json={"photos": [a, b, cc, d], "name": "lake trip"})
    c.post("/api/clusters/name", headers=auth, json={"photos": [a, b, cc, d], "name": ""})
    assert {x["label"] for x in c.get("/api/graph", headers=auth).json()["clusters"]} == {"beach", "dog"}


def test_rename_input_is_checked(tmp_path):
    h = Helper(config(tmp_path), immich=immich(), store=Store(tmp_path / "graphs"))
    c = TestClient(create_app(helper=h, background=False))
    auth = {"authorization": "Bearer good"}
    for body in ({"name": "x"}, {"photos": [], "name": "x"}, {"photos": ["../../etc"], "name": "x"}, {"photos": ids("a"), "name": 5}):
        assert c.post("/api/clusters/name", headers=auth, json=body).status_code == 400, body
    from phlox_helper.app import MAX_PHOTOS

    many = [f"{i:08x}-0000-4000-8000-000000000000" for i in range(MAX_PHOTOS + 1)]
    r = c.post("/api/clusters/name", headers=auth, json={"photos": many, "name": "x"})
    assert r.status_code in (400, 413)
    assert c.post("/api/clusters/name", headers={**auth, "content-length": "5000000"}, content=b"{}").status_code == 413


def test_bad_tokens_are_remembered_briefly():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.headers.get("authorization"))
        return httpx.Response(401)

    im = Immich("http://immich", client=httpx.Client(transport=httpx.MockTransport(handler)))
    import pytest

    from phlox_helper.auth import NotSignedInError

    for _ in range(3):
        with pytest.raises(NotSignedInError):
            im.user("bad")
    assert len(calls) == 1, "Immich is asked once, not on every try"
    with pytest.raises(NotSignedInError):
        im.user(None)


def test_errors_say_little_to_the_app(tmp_path, monkeypatch):
    from phlox_helper import db as dbmod

    h = Helper(config(tmp_path), immich=immich(), store=Store(tmp_path / "graphs"))

    def boom(_cfg):
        raise RuntimeError("connection to host immich_postgres user phlox_helper failed")

    monkeypatch.setattr(dbmod, "connect", boom)
    h.check_health()
    assert "immich_postgres" not in h.health["error"]
    h.rebuild("11111111-1111-4111-8111-111111111111", force=True)
    assert "immich_postgres" not in h.store.state("11111111-1111-4111-8111-111111111111").error


def test_immich_down_doesnt_reveal_its_address(tmp_path):
    def handler(req):
        raise httpx.ConnectError("down")

    im = Immich("http://immich_server:2283", client=httpx.Client(transport=httpx.MockTransport(handler)))
    h = Helper(config(tmp_path), immich=im, store=Store(tmp_path / "graphs"))
    r = TestClient(create_app(helper=h, background=False)).get("/api/graph", headers={"authorization": "Bearer x"})
    assert r.status_code == 502
    assert "immich_server" not in r.text


def test_starting_runs_the_rebuild_loop_in_the_background(tmp_path):
    # Every other test turns the loop off; this one starts the app as the
    # container does, so a broken start-up is caught here.
    import threading

    ran = threading.Event()

    class Quick(Helper):
        def loop(self):
            ran.set()

    h = Quick(config(tmp_path), immich=immich(), store=Store(tmp_path / "graphs"))
    with TestClient(create_app(helper=h)) as c:
        assert ran.wait(5), "the rebuild loop didn't start"
        assert c.get("/api/health").status_code == 200


def test_cluster_icons_and_removing_follow_the_photos(tmp_path):
    from phlox_helper.graph import apply_names

    h = Helper(config(tmp_path), immich=immich(), store=Store(tmp_path / "graphs"))
    owner = "11111111-1111-4111-8111-111111111111"
    c = TestClient(create_app(helper=h, background=False))
    auth = {"authorization": "Bearer good"}
    a, b, cc, d, e, f, g_, x = ids(*"abcdefgx")
    g = {"clusters": [{"id": "c0", "label": "beach", "word": "beach", "photos": [a, b, cc, d]}, {"id": "c1", "label": "dog", "photos": [e, f, g_]}], "nodes": [], "links": []}
    h.store.save(owner, "sig1", g, 0.1)

    def clusters():
        return {x["id"]: x for x in c.get("/api/graph", headers=auth).json()["clusters"]}

    assert c.post("/api/clusters/icon", json={"photos": [a, b], "icon": "ti:sun"}).status_code == 401
    # A name, then an icon: the icon keeps the name.
    c.post("/api/clusters/name", headers=auth, json={"photos": [a, b, cc, d], "name": "lake trip"})
    assert c.post("/api/clusters/icon", headers=auth, json={"photos": [a, b, cc, d], "icon": "ti:sun"}).status_code == 200
    c0 = clusters()["c0"]
    assert (c0["label"], c0["icon"], c0["word"]) == ("lake trip", "ti:sun", "beach")
    assert c.post("/api/clusters/icon", headers=auth, json={"photos": [a, b, cc, d], "icon": f"photo:{a}"}).status_code == 200
    assert clusters()["c0"]["icon"] == f"photo:{a}"

    # Removed: still sent, marked, so the app can bring it back.
    assert c.post("/api/clusters/remove", headers=auth, json={"photos": [e, f, g_]}).status_code == 200
    assert clusters()["c1"]["removed"] is True
    rebuilt = {"clusters": [{"id": "c5", "label": "sea", "photos": [a, b, cc, d, x]}, {"id": "c6", "label": "dog", "photos": [e, f, g_]}], "nodes": [], "links": []}
    apply_names(rebuilt, h.store.names(owner))
    assert [(x["label"], x.get("icon"), x.get("removed")) for x in rebuilt["clusters"]] == [("lake trip", f"photo:{a}", None), ("dog", None, True)]
    c.post("/api/clusters/remove", headers=auth, json={"photos": [e, f, g_], "removed": False})
    assert "removed" not in clusters()["c1"]

    # Back to the automatic icon; the name stays.
    c.post("/api/clusters/icon", headers=auth, json={"photos": [a, b, cc, d], "icon": ""})
    c0 = clusters()["c0"]
    assert "icon" not in c0 and c0["label"] == "lake trip"
    # Nothing left to keep: forgotten.
    c.post("/api/clusters/name", headers=auth, json={"photos": [a, b, cc, d], "name": ""})
    assert h.store.names(owner) == []


def test_icon_and_remove_input_is_checked(tmp_path):
    h = Helper(config(tmp_path), immich=immich(), store=Store(tmp_path / "graphs"))
    c = TestClient(create_app(helper=h, background=False))
    auth = {"authorization": "Bearer good"}
    one = ids("a")
    for icon in ("sun", "ti:", "ti:Sun", "ti:../x", "photo:nope", 5, "ti:" + "a" * 61):
        assert c.post("/api/clusters/icon", headers=auth, json={"photos": one, "icon": icon}).status_code == 400, icon
    assert c.post("/api/clusters/icon", headers=auth, json={"photos": [], "icon": "ti:sun"}).status_code == 400
    assert c.post("/api/clusters/remove", headers=auth, json={"photos": one, "removed": "yes"}).status_code == 400


def test_many_new_tokens_from_one_place_are_slowed():
    import pytest

    from phlox_helper.auth import NotSignedInError, TooManyError

    im = Immich("http://immich", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401))), checks_per_minute=3)
    for i in range(3):
        with pytest.raises(NotSignedInError):
            im.user(f"guess-{i}", "10.0.0.9")
    with pytest.raises(TooManyError):
        im.user("guess-x", "10.0.0.9")
    # Somewhere else isn't affected; a remembered answer needs no check.
    with pytest.raises(NotSignedInError):
        im.user("guess-y", "10.0.0.10")
    with pytest.raises(NotSignedInError):
        im.user("guess-0", "10.0.0.9")


def test_remembered_logins_are_dropped_oldest_first(monkeypatch):
    from phlox_helper import auth

    monkeypatch.setattr(auth, "MAX_SEEN", 3)
    calls = []

    def handler(req):
        calls.append(req.headers["authorization"])
        return httpx.Response(200, json={"id": req.headers["authorization"]})

    im = Immich("http://immich", client=httpx.Client(transport=httpx.MockTransport(handler)), checks_per_minute=100)
    for t in ["a", "b", "c", "d"]:
        im.user(t)
    im.user("d")
    im.user("b")
    assert len(calls) == 4, "the newest are still remembered"
    im.user("a")
    assert len(calls) == 5, "the oldest was dropped"


def test_immich_failing_is_not_a_sign_out(tmp_path):
    im = Immich("http://immich_server:2283", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom"))))
    h = Helper(config(tmp_path), immich=im, store=Store(tmp_path / "graphs"))
    r = TestClient(create_app(helper=h, background=False)).get("/api/graph", headers={"authorization": "Bearer x"})
    assert r.status_code == 502
    assert "immich_server" not in r.text
