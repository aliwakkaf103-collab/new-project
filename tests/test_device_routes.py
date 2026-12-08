"""Regression: the desktop/tasker routes must answer 403 (auth) to bad requests, never 422 from an unresolved
Request annotation (the v3.35/3.36 live bug: future-annotations + function-local Request import)."""
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.desktop import DeviceStore
from app.desktop import register_routes as desktop_routes
from app.tasker import TaskerStore
from app.tasker import register_routes as tasker_routes


def app():
    a = FastAPI()
    desktop_routes(a, DeviceStore())
    tasker_routes(a, TaskerStore())
    return TestClient(a)


def test_desktop_routes_answer_auth_errors_not_422():
    c = app()
    r = c.post("/desktop/pair", content=json.dumps({"code": "000000", "name": "x", "token": "t" * 20}))
    assert r.status_code == 403, r.text
    r = c.post("/desktop/poll", content=json.dumps({"device_id": "nope", "token": "t" * 20}))
    assert r.status_code == 403 and r.json()["error"] == "auth", r.text
    r = c.post("/desktop/result", content=json.dumps({"device_id": "nope", "token": "t" * 20, "id": 1, "ok": True, "output": ""}))
    assert r.status_code == 403, r.text


def test_tasker_routes_answer_auth_errors_not_422():
    c = app()
    r = c.post("/tasker/pair", content=json.dumps({"code": "000000", "name": "x", "token": "t" * 20}))
    assert r.status_code == 403, r.text
    r = c.post("/tasker/poll", content=json.dumps({"phone_id": "nope", "token": "t" * 20}))
    assert r.status_code == 403, r.text
    r = c.post("/tasker/result", content=json.dumps({"phone_id": "nope", "token": "t" * 20, "id": 1, "ok": True, "output": ""}))
    assert r.status_code == 403, r.text


def test_pair_happy_path_through_http():
    from app import desktop as d
    store = d.DeviceStore()
    a = FastAPI()
    d.register_routes(a, store, clock=lambda: 1.0)
    cc = TestClient(a)
    code = store.new_pair_code(1, 0.0)
    r = cc.post("/desktop/pair", content=json.dumps({"code": code, "name": "pc", "token": "tok" * 8,
                                                     "folders": ["/x"], "scripts": {"backup": ["rsync", "-a"]}}))
    assert r.status_code == 200 and "device_id" in r.json(), r.text
    r = cc.post("/desktop/poll", content=json.dumps({"device_id": r.json()["device_id"], "token": "tok" * 8}))
    assert r.status_code == 200 and r.json() == {"job": None}, r.text


def test_empty_or_unparseable_body_is_403_not_500():
    c = app()
    for route in ("/desktop/pair", "/desktop/poll", "/desktop/result", "/tasker/pair", "/tasker/poll", "/tasker/result"):
        r = c.post(route, content=b"")
        assert r.status_code == 403, (route, r.status_code)
        r = c.post(route, content=b"not json{")
        assert r.status_code == 403, (route, r.status_code)
