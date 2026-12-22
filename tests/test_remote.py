import http.client
import json
import stat
import threading

import pytest

from surround_tuner.remote import net, qr
from surround_tuner.remote.pairing import MAX_WRONG_CODES, PAIR_SECONDS, Pairing, RemoteSettings, phone_name
from surround_tuner.remote.server import STATIC, Hub, RemoteServer, _profile_icons, host_allowed


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def pairing(tmp_path):
    return Pairing(tmp_path / "remote.json", Clock())


# ---- pairing -------------------------------------------------------------------

def test_off_by_default(tmp_path):
    assert not RemoteSettings.load(tmp_path / "none.json").enabled
    (tmp_path / "bad.json").write_text('{"enabled": true, "port": "x"}')
    assert not RemoteSettings.load(tmp_path / "bad.json").enabled


def test_pairing_needs_an_open_window(pairing):
    assert pairing.pair("000000", "x") is None
    w = pairing.open_window()
    phone, token = pairing.pair(f"{w.code[:3]} {w.code[3:]}", "Pixel")
    assert pairing.check(token) == phone
    assert pairing.pair(w.code, "again") is None  # one phone per code
    assert pairing.check("") is None and pairing.check("nope") is None


def test_qr_secret_and_expiry(pairing):
    w = pairing.open_window()
    pairing._clock.now += PAIR_SECONDS
    assert pairing.pair(w.secret, "late") is None
    w = pairing.open_window()
    assert pairing.pair(w.secret, "ok") is not None


def test_wrong_codes_close_the_window(pairing):
    w = pairing.open_window()
    for _ in range(MAX_WRONG_CODES):
        assert pairing.pair("x" + w.code, "guess") is None
    assert pairing.window is None
    assert pairing.pair(w.code, "right, too late") is None


def test_only_a_hash_is_stored_and_removal_works(pairing, tmp_path):
    phone, token = pairing.pair(pairing.open_window().code, "Pixel")
    path = tmp_path / "remote.json"
    assert token not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    again = Pairing(path)
    assert again.check(token).id == phone.id
    again.remove(phone.id)
    assert again.check(token) is None
    assert Pairing(path).check(token) is None


def test_phone_names():
    assert phone_name("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36") == "Android phone"
    assert phone_name("Mozilla/5.0 (Linux; Android 14; Pixel 7 Build/X) Chrome") == "Pixel 7"
    assert phone_name("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)") == "iPhone"
    assert phone_name("") == "Phone"


# ---- network ----------------------------------------------------------------------

def test_home_addresses_only():
    for a in ("192.168.1.5", "10.0.0.2", "172.20.1.1", "127.0.0.1", "::ffff:192.168.1.5", "::1"):
        assert net.is_home_address(a), a
    for a in ("8.8.8.8", "172.32.0.1", "100.64.0.1", "2001:db8::1", "::ffff:8.8.8.8", "", "x"):
        assert not net.is_home_address(a), a


def test_parse_addresses_skips_virtual_and_prefers_default_route():
    def link(name, addr, flags=("UP",)):
        return {"ifname": name, "flags": list(flags), "addr_info": [{"family": "inet", "local": addr}]}
    links = [link("lo", "127.0.0.1"), link("docker0", "172.17.0.1"), link("enp5s0", "192.168.2.9"),
             link("tun0", "10.8.0.2"), link("wlp3s0", "192.168.1.20"), link("eth9", "192.168.9.9", ())]
    routes = [{"dst": "default", "dev": "wlp3s0"}]
    assert net.parse_addresses(json.dumps(links), json.dumps(routes)) == ["192.168.1.20", "192.168.2.9"]
    assert net.parse_addresses("junk") == []


def test_host_header():
    for h in ("192.168.1.20:47815", "bazzite.local:47815", "bazzite", "[::1]:80", "localhost"):
        assert host_allowed(h), h
    for h in (None, "", "evil.example:47815", "192.168.1.20.evil.com"):
        assert not host_allowed(h), h


# ---- server -----------------------------------------------------------------------

@pytest.fixture
def server(pairing):
    commands = []
    hub = Hub(lambda cmd, args: commands.append((cmd, args)))
    hub.publish({"volume": 1})
    srv = RemoteServer(pairing, hub, 0, "127.0.0.1")
    srv.start()

    def request(method, path, body=None, headers=None, token=None):
        c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        headers = dict(headers or {})
        if token:
            headers["Cookie"] = f"surround_tuner={token}"
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
            body = json.dumps(body)
        c.request(method, path, body, headers)
        r = c.getresponse()
        return r, r.read()

    request.port, request.hub, request.commands, request.pairing = srv.port, hub, commands, pairing
    yield request
    srv.stop()


def _pair(server):
    w = server.pairing.open_window()
    r, _ = server("POST", "/api/pair", {"proof": w.secret})
    assert r.status == 200
    cookie = r.getheader("Set-Cookie")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    return cookie.split("=", 1)[1].split(";")[0]


def test_nothing_without_pairing(server):
    assert server("GET", "/api/state")[0].status == 401
    assert server("GET", "/api/events")[0].status == 401
    assert server("POST", "/api/command", {"cmd": "mute", "on": True})[0].status == 401
    assert server("POST", "/api/pair", {"proof": "123456"})[0].status == 403
    assert server.commands == []


def test_paired_phone_can_command(server):
    token = _pair(server)
    assert json.loads(server("GET", "/api/state", token=token)[1]) == {"volume": 1}
    good = [{"cmd": "volume", "value": 0.5}, {"cmd": "mute", "on": True}, {"cmd": "profile", "id": "a"},
            {"cmd": "toggle", "key": "night", "on": True}, {"cmd": "auto", "on": False}]
    for c in good:
        assert server("POST", "/api/command", c, token=token)[0].status == 200
    assert len(server.commands) == len(good)
    for c in ({"cmd": "volume", "value": 1.5}, {"cmd": "volume", "value": True}, {"cmd": "volume"},
              {"cmd": "run", "value": "ls"}, {"cmd": "mute", "on": "yes"}, []):
        assert server("POST", "/api/command", c, token=token)[0].status == 400
    assert len(server.commands) == len(good)


def test_other_sites_are_refused(server):
    token = _pair(server)
    mute = {"cmd": "mute", "on": True}
    for headers in ({"Origin": "http://evil.example"}, {"Host": "evil.example"}, {"Origin": "null"},
                    {"Content-Type": "text/plain"}):
        assert server("POST", "/api/command", mute, headers, token)[0].status in (403, 415)
    assert server("GET", "/api/state", headers={"Host": "evil.example"}, token=token)[0].status == 403
    ok = {"Origin": f"http://127.0.0.1:{server.port}"}
    assert server("POST", "/api/command", mute, ok, token)[0].status == 200
    assert len(server.commands) == 1


def test_unpair(server):
    token = _pair(server)
    assert server("POST", "/api/unpair", {}, token=token)[0].status == 200
    assert server("GET", "/api/state", token=token)[0].status == 401


def test_events_follow_changes_and_end_when_removed(server):
    token = _pair(server)
    c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    c.request("GET", "/api/events", headers={"Cookie": f"surround_tuner={token}"})
    r = c.getresponse()
    assert r.readline() == b'data: {"volume": 1}\n'
    r.readline()
    server.hub.publish({"volume": 2})
    assert r.readline() == b'data: {"volume": 2}\n'
    r.readline()
    server.pairing.remove(server.pairing.phones()[0].id)
    server.hub.wake()
    assert r.readline() == b"event: unpaired\n"


def test_static_files(server):
    for path in [*STATIC, *_profile_icons()]:
        r, body = server("GET", path)
        assert r.status == 200 and body, path
        assert "default-src 'self'" in r.getheader("Content-Security-Policy")
    for path in ("/../pairing.py", "/%2e%2e/pairing.py", "/api/nope", "/remote.json"):
        assert server("GET", path)[0].status == 404


def test_stop_ends_open_connections(pairing):
    hub = Hub(lambda *_a: None)
    srv = RemoteServer(pairing, hub, 0, "127.0.0.1")
    srv.start()
    t = threading.Thread(target=srv.stop)
    t.start()
    t.join(5)
    assert not t.is_alive() and hub.closed


# ---- QR code ------------------------------------------------------------------------

def test_qr_known_code():
    # Checked once against the "qrcode" library; also covers mask choice.
    grid = qr.encode("http://192.168.1.20:47815/#abc")
    assert len(grid) == 29
    finder = [[c == "1" for c in row] for row in
              ("1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111")]
    for r, c in ((0, 0), (0, 22), (22, 0)):
        assert [row[c:c + 7] for row in grid[r:r + 7]] == finder
    import hashlib
    bits = "".join("1" if v else "0" for row in grid for v in row)
    assert hashlib.sha256(bits.encode()).hexdigest()[:16] == "3278a3eab8b9f5bf"


def test_qr_limits():
    assert len(qr.encode("x" * 213)) == 57
    with pytest.raises(ValueError):
        qr.encode("x" * 214)
