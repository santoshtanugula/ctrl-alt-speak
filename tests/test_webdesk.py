"""The practice web apps' local server: pages by address, made-up data, state files (no browser)."""
import json
import threading
import urllib.request

from freefall import webdesk


def _server(tmp_path):
    desk = webdesk.Desk()
    server = webdesk.make_server(desk, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return desk, server, server.server_address[1]


def _get(port, path, host):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Host": host})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.read().decode("utf-8")


def _post(port, path, host, payload):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Host": host, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.read()


def test_each_address_serves_its_own_app_data_and_state(tmp_path):
    desk, server, port = _server(tmp_path)
    try:
        desk.add("mail.localhost", "mail", {"inbox": [{"from": "Rohan Mehta"}]}, "Demo Mail", str(tmp_path / "m.json"))
        page = _get(port, "/", "mail.localhost")
        assert "<title>Demo Mail</title>" in page and "{{TITLE}}" not in page
        assert json.loads(_get(port, "/data.json", "mail.localhost"))["inbox"][0]["from"] == "Rohan Mehta"
        _post(port, "/state", "mail.localhost", {"sent": [{"to": "a@b.example"}], "opened": 0})
        state = json.loads((tmp_path / "m.json").read_text(encoding="utf-8"))
        assert state == {"kind": "mail", "sent": [{"to": "a@b.example"}], "opened": 0}
        assert _get(port, "/__desk", "x") == webdesk.HELLO.decode()
    finally:
        server.shutdown()


def test_a_second_app_registers_with_the_first(tmp_path):
    desk, server, port = _server(tmp_path)
    try:
        assert webdesk._is_desk(port)
        assert webdesk._post(port, "/__register", {"host": "sheets.localhost", "kind": "sheet", "data": {"rows": []},
                                                    "title": "Demo Sheet", "state": str(tmp_path / "s.json")})
        assert "<title>Demo Sheet</title>" in _get(port, "/", "sheets.localhost")
        webdesk._post(port, "/__unregister", {"host": "sheets.localhost"})
        assert desk.get("sheets.localhost") is None
    finally:
        server.shutdown()


def test_sheet_values_are_worked_out_in_python_as_in_the_tk_sheet(tmp_path):
    desk, server, port = _server(tmp_path)
    try:
        desk.add("sheets.localhost", "sheet", {}, "Demo Sheet", str(tmp_path / "s.json"))
        _post(port, "/state", "sheets.localhost", {"formulas": [["a", "4150"], ["b", "3900"], ["t", "=SUM(B1:B2)"]],
                                                    "cells": [["wrong"]]})
        state = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
        assert state["cells"] == [["a", "4150"], ["b", "3900"], ["t", "8050"]]
    finally:
        server.shutdown()


def test_unknown_files_are_not_served(tmp_path):
    desk, server, port = _server(tmp_path)
    try:
        for path in ("/../__init__.py", "/fonts/../../cli.py", "/nothing.css"):
            try:
                _get(port, path, "mail.localhost")
                assert False, path
            except urllib.error.HTTPError as e:
                assert e.code == 404
    finally:
        server.shutdown()


def test_browser_window_never_uses_the_persons_profile(tmp_path):
    cmd = webdesk.browser_command("http://mail.localhost/", tmp_path / "p", (900, 600, 10, 10))
    assert f"--user-data-dir={tmp_path / 'p'}" in cmd and "--no-first-run" in cmd
    assert not any(a.startswith("--host-resolver-rules") for a in cmd)     # Chrome warns about that flag
    assert webdesk.has("mail") and webdesk.has("sheet") and not webdesk.has("nothing")
