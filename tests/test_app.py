import itertools
import json
import sqlite3
import time
from contextlib import closing

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from todo_app.auth import Auth
from todo_app.main import create_app

OWN = {"X-Todo-App": "1"}
counter = itertools.count()

# What the app made before items could have notes, with one item in it.
BEFORE_NOTES = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value);
CREATE TABLE lists (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, pos REAL NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0, rev INTEGER NOT NULL
);
CREATE TABLE items (
    id TEXT PRIMARY KEY, list_id TEXT NOT NULL REFERENCES lists(id), text TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0, due TEXT, pos REAL NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0, rev INTEGER NOT NULL
);
INSERT INTO meta VALUES ('epoch', 'old'), ('rev', 2);
INSERT INTO lists (id, name, kind, pos, rev) VALUES ('handleliste', 'Handleliste', 'shopping', 1, 1);
INSERT INTO items (id, list_id, text, pos, rev) VALUES ('a', 'handleliste', 'Melk', 1, 2);
"""


def op(type, id, **fields):
    return {"op_id": f"op-{next(counter)}", "type": type, "id": id, "fields": fields}


def new_item(id, text="Melk", list_id="handleliste", **more):
    return op("item", id, list_id=list_id, text=text, pos=1, **more)


class Device:
    """A client that keeps its own copy, like the web app does."""

    def __init__(self, http):
        self.http, self.epoch, self.rev = http, None, 0
        self.lists, self.items = {}, {}

    def sync(self, *ops):
        # json.dumps escapes odd characters the way a browser does.
        body = json.dumps({"epoch": self.epoch, "since": self.rev, "ops": ops})
        response = self.http.post("/api/sync", content=body, headers=OWN)
        assert response.status_code == 200, response.text
        body = response.json()
        if body["reset"]:
            self.lists, self.items = {}, {}
        self.lists |= {x["id"]: x for x in body["lists"]}
        self.items |= {x["id"]: x for x in body["items"]}
        self.epoch, self.rev = body["epoch"], body["rev"]
        return body


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "todo.db"


@pytest.fixture
def http(path):
    return TestClient(create_app(path, Auth("local")), base_url="http://localhost")


@pytest.fixture
def phone(http):
    return Device(http)


@pytest.fixture
def laptop(http):
    return Device(http)


def test_starts_with_three_lists(phone):
    phone.sync()
    assert [x["name"] for x in phone.lists.values()] == ["Jobb", "Personlig", "Handleliste"]


def test_item_reaches_other_device_once(phone, laptop):
    laptop.sync()
    phone.sync(new_item("a", "  Melk "))
    assert laptop.sync()["items"][0]["text"] == "Melk"
    assert laptop.sync()["items"] == []


def test_different_fields_from_two_devices_are_both_kept(phone, laptop):
    phone.sync(new_item("a"))
    laptop.sync(op("item", "a", text="Lettmelk"))
    phone.sync(op("item", "a", done=True))
    assert (phone.items["a"]["text"], phone.items["a"]["done"]) == ("Lettmelk", True)


def test_retry_does_not_undo_a_newer_change(phone, laptop):
    phone.sync(new_item("a"))
    tick = op("item", "a", done=True)
    phone.sync(tick)
    laptop.sync(op("item", "a", done=False))
    phone.sync(tick)
    assert phone.items["a"]["done"] is False


def test_delete_and_undo(phone, laptop):
    phone.sync(new_item("a"), op("item", "a", deleted=True))
    laptop.sync()
    assert laptop.items["a"]["deleted"] is True
    phone.sync(op("item", "a", deleted=False))
    laptop.sync()
    assert laptop.items["a"]["deleted"] is False


def test_adding_to_a_list_deleted_elsewhere_restores_it(phone, laptop):
    phone.sync()
    laptop.sync(op("list", "handleliste", deleted=True))
    phone.sync(new_item("a"))
    assert phone.lists["handleliste"]["deleted"] is False


@pytest.mark.parametrize(
    "bad",
    [
        new_item("x", ""),
        new_item("x", "a" * 501),
        new_item("x", "\ud800"),
        new_item("x", list_id="missing"),
        new_item("x", due="2026-13-01"),
        new_item("x", due="20261224"),
        new_item("x", note=""),
        new_item("x", note=1),
        new_item("x", note="a" * 5001),
        new_item("x", done=1),
        new_item("x", hack=1),
        new_item("bad id"),
        op("item", "x", done=True),
        op("item", "x", list_id="jobb", text="a", pos=10**400),
        op("list", "x", name="a", kind="other", pos=1),
        op("nope", "x", name="a"),
        op([], "x", name="a"),
        "not an object",
    ],
)
def test_bad_op_is_reported_without_blocking_the_rest(phone, bad):
    body = phone.sync(bad, new_item("good"))
    assert len(body["rejected"]) == 1
    assert list(phone.items) == ["good"]


def test_note_reaches_other_device_and_can_be_removed(phone, laptop):
    phone.sync(new_item("a", note="Two lines\nof text\n"))
    laptop.sync()
    assert laptop.items["a"]["note"] == "Two lines\nof text"
    laptop.sync(op("item", "a", note=None))
    phone.sync()
    assert phone.items["a"]["note"] is None


def test_database_from_before_notes_is_upgraded(path):
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as old:
        old.executescript(BEFORE_NOTES)
    for _ in range(2):  # the upgrade must also be safe to run again
        device = Device(TestClient(create_app(path, Auth("local")), base_url="http://localhost"))
        device.sync()
        assert device.items["a"]["text"] == "Melk" and device.items["a"]["note"] is None
    device.sync(op("item", "a", note="Lett"))
    assert device.items["a"]["note"] == "Lett"


def test_a_full_batch_of_the_longest_notes_fits(phone):
    # BATCH in store.js. A control character takes the most room: six bytes.
    batch = [new_item(f"i{n}", "a" + "\x01" * 498 + "a", note="a" + "\x01" * 4998 + "a") for n in range(50)]
    assert phone.sync(*batch)["rejected"] == []


def test_older_or_different_database_makes_client_start_over(phone):
    phone.sync(new_item("a"))
    phone.rev += 100
    body = phone.sync()
    assert body["reset"] and list(phone.items) == ["a"]
    phone.epoch = "other"
    assert phone.sync()["reset"]


def test_data_survives_restart(path, phone):
    phone.sync(new_item("a"))
    again = Device(TestClient(create_app(path, Auth("local")), base_url="http://localhost"))
    again.sync()
    assert list(again.items) == ["a"] and len(again.lists) == 3


@pytest.mark.parametrize("body", ["", "[]", "{}", '{"epoch":"","since":-1,"ops":[]}'])
def test_invalid_request(http, body):
    assert http.post("/api/sync", content=body, headers=OWN).status_code == 400


def test_too_large_request(http):
    assert http.post("/api/sync", content="x" * 2_000_001, headers=OWN).status_code == 413


def test_unknown_login_mode_is_refused():
    with pytest.raises(ValueError):
        Auth("other", "me@example.com", team="team", audience="app-tag")


def test_local_mode_is_only_for_this_machine(http):
    assert http.get("/").status_code == 200
    assert http.get("/", headers={"Host": "evil.example"}).status_code == 403
    assert http.get("/", headers={"X-Forwarded-For": "100.64.0.1"}).status_code == 403


def test_other_websites_cannot_write(http):
    body = {"epoch": None, "since": 0, "ops": []}
    assert http.post("/api/sync", json=body).status_code == 403
    cross = OWN | {"Sec-Fetch-Site": "cross-site"}
    assert http.post("/api/sync", json=body, headers=cross).status_code == 403


def test_files_and_security_headers(http):
    page = http.get("/")
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert "__VERSION__" not in http.get("/sw.js").text
    assert http.get("/..%2fmain.py").status_code == 404


KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Keys:
    """Stands in for Cloudflare's public keys."""

    down = False

    def get_signing_key_from_jwt(self, token):
        if self.down:
            raise jwt.PyJWKClientConnectionError("down")
        jwt.get_unverified_header(token)
        return jwt.PyJWK.from_json(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()), "RS256")


def token(key=KEY, algorithm="RS256", drop=(), **claims):
    now = int(time.time())
    claims = {
        "iss": "https://team.cloudflareaccess.com", "aud": ["app-tag"],
        "email": "me@example.com", "iat": now, "nbf": now, "exp": now + 60,
    } | claims
    return jwt.encode({k: v for k, v in claims.items() if k not in drop}, key, algorithm)


@pytest.fixture
def keys():
    return Keys()


@pytest.fixture
def cloudflare(path, keys):
    auth = Auth("cloudflare", "me@example.com", team="team", audience="app-tag", keys=keys)
    return TestClient(create_app(path, auth), follow_redirects=False)


CF = "Cf-Access-Jwt-Assertion"


def test_cloudflare_accepts_the_owner(cloudflare):
    for route in ("/", "/app.js", "/sw.js"):
        assert cloudflare.get(route, headers={CF: token()}).status_code == 200
    assert cloudflare.get("/", headers={CF: token(email="Me@Example.com")}).status_code == 200
    login = cloudflare.get("/login", headers={CF: token()})
    assert (login.status_code, login.headers["location"]) == (303, "/")
    body = {"epoch": None, "since": 0, "ops": []}
    assert cloudflare.post("/api/sync", json=body, headers=OWN | {CF: token()}).status_code == 200


@pytest.mark.parametrize("bad", [
    lambda: "",
    lambda: "nonsense",
    lambda: token(email="other@example.com"),
    lambda: token(email=["me@example.com"]),
    lambda: token(aud=["another-app"]),
    lambda: token(iss="https://evil.cloudflareaccess.com"),
    lambda: token(exp=int(time.time()) - 120),
    lambda: token(nbf=int(time.time()) + 600),
    lambda: token(key=OTHER_KEY),
    lambda: token(key="x" * 32, algorithm="HS256"),
    lambda: token(key=None, algorithm="none"),
    lambda: token(drop=["exp"]),
    lambda: token(drop=["aud"]),
    lambda: token(drop=["email"]),
])
def test_cloudflare_refuses_everything_else(cloudflare, bad):
    assert cloudflare.get("/", headers={CF: bad()}).status_code == 403


def test_cloudflare_refuses_missing_or_doubled_tokens(cloudflare):
    for route in ("/", "/app.js", "/sw.js"):
        assert cloudflare.get(route).status_code == 403
    assert cloudflare.get("/", headers=[(CF, token()), (CF, token())]).status_code == 403
    assert cloudflare.get("/healthz").status_code == 200


def test_cloudflare_keys_unavailable_is_not_a_refusal(cloudflare, keys):
    keys.down = True
    assert cloudflare.get("/", headers={CF: token()}).status_code == 503


@pytest.mark.parametrize("settings", [
    {"allowed_user": "", "team": "team", "audience": "a"},
    {"allowed_user": " ", "team": "team", "audience": "a"},
    {"allowed_user": "me@example.com", "team": "", "audience": "a"},
    {"allowed_user": "me@example.com", "team": "evil.example/", "audience": "a"},
    {"allowed_user": "me@example.com", "team": "team", "audience": " "},
])
def test_cloudflare_requires_all_settings(settings):
    with pytest.raises(ValueError):
        Auth("cloudflare", **settings)
