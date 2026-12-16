"""The practice web apps' local server: pages by address, made-up data, state files (no browser)."""
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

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


def test_tasks_name_the_web_apps_plainly(monkeypatch):
    from freefall import demodesk

    monkeypatch.setattr(demodesk, "WEB", True)
    monkeypatch.setattr(demodesk, "_web", webdesk, raising=False)
    titles = {k: webdesk.page_title(k) + " - Google Chrome" for k in webdesk.NAMES}
    monkeypatch.setattr(demodesk, "TITLES", {**demodesk.TITLES, **titles})
    text = (f'Copy the amounts from the "{titles["invoice"]}" window into the "{titles["sheet"]}" window. '
            f'In the "{titles["mail"]}" window, reply.')
    assert demodesk.plain_names(text) == "Copy the amounts from Billing into Sheets. In Mail, reply."


def test_tk_tasks_keep_their_window_names(monkeypatch):
    from freefall import demodesk

    monkeypatch.setattr(demodesk, "WEB", False)
    assert demodesk.plain_names('In the "Demo Mail" window, reply.') == 'In the "Demo Mail" window, reply.'


def test_a_practice_run_finds_only_its_own_windows(monkeypatch):
    from freefall import winplatform as wp

    monkeypatch.setattr(wp, "is_windows", lambda: True)
    monkeypatch.setattr(wp, "_top_windows", lambda: [(1, "Inbox - mail of someone - Google Chrome"),
                                                     (2, "Mail · Tinbird - Google Chrome")])
    monkeypatch.setattr(wp, "_app_of", lambda h: "chrome", raising=False)
    monkeypatch.setenv("FREEFALL_ONLY_WINDOWS", "Mail · Tinbird - Google Chrome")
    assert wp.find_window("mail") == 2
    monkeypatch.setenv("FREEFALL_ONLY_WINDOWS", "")
    assert wp.find_window("mail") == 1                    # outside practice runs: as before


def test_a_second_server_cannot_take_the_same_port(tmp_path):
    desk, server, port = _server(tmp_path)
    try:
        with pytest.raises(OSError):
            webdesk.make_server(webdesk.Desk(), port)
    finally:
        server.shutdown()


def test_the_agent_sees_our_web_apps_by_name_and_nothing_else(monkeypatch):
    from freefall import winplatform as wp

    monkeypatch.setenv("FREEFALL_ONLY_WINDOWS", "Mail · Tinbird - Google Chrome|Calendar · Tinbird - Google Chrome")
    labels = wp.window_labels([("Mail · Tinbird - Google Chrome", "chrome"), ("My bank · Private - Google Chrome", "chrome"),
                               ("Calendar · Tinbird - Google Chrome", "chrome")], task="In Mail, read the mail")
    assert labels == ["Mail", "chrome (2)", "Calendar"]


def test_an_app_takes_the_address_over_when_its_holder_ends(tmp_path, monkeypatch):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(webdesk, "PORT", port)
    holder = webdesk.make_server(webdesk.Desk(), port)
    threading.Thread(target=holder.serve_forever, daemon=True).start()
    holder.shutdown(); holder.server_close()                       # the app that held it ended
    server = webdesk._keep_served(None, port, "notes.localhost", "notes", {"notes": []}, "Notes · Tinbird",
                                  tmp_path / "s.json", 0.6)
    try:
        assert server is not None and "Notes" in _get(port, "/", "notes.localhost")
    finally:
        server.shutdown(); server.server_close()


def test_saved_frames_count_our_browsers_untitled_helpers_as_ours():
    from freefall.practice_frames import own_helpers

    r = (0, 0, 10, 10)
    found = [(r, False, 7, False), (r, True, 7, True), (r, False, 9, False), (r, False, 5, False), (r, False, 5, True),
             (r, True, 5, True)]
    # 7: our page and its helper; 9: someone else's untitled window; 5: shows a title not ours
    assert [o for _r, o in own_helpers(found)] == [True, True, False, False, False, True]


def _raw_post(port, path, body, host="127.0.0.1", ctype="application/json", headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body.encode("utf-8"),
                                 headers={"Host": host, "Content-Type": ctype, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_register_needs_the_token_and_json(tmp_path):
    desk, server, port = _server(tmp_path)
    entry = json.dumps({"host": "evil.localhost", "kind": "notes", "data": {}, "title": "x",
                        "state": str(tmp_path / "s.json")})
    try:
        assert _raw_post(port, "/__register", entry) == 403                       # no token
        assert _raw_post(port, "/__register", entry, headers={webdesk.TOKEN_HEADER: "guess"}) == 403
        assert _raw_post(port, "/__register", entry, ctype="text/plain",
                         headers={webdesk.TOKEN_HEADER: server.token}) == 415      # a cross-site "simple" request
        assert desk.get("evil.localhost") is None
        assert _raw_post(port, "/__register", entry, headers={webdesk.TOKEN_HEADER: server.token}) == 200
        assert desk.get("evil.localhost") is not None
        assert _raw_post(port, "/__unregister", json.dumps({"host": "evil.localhost"})) == 403
        assert desk.get("evil.localhost") is not None
    finally:
        server.shutdown(); server.server_close()


def test_register_refuses_a_state_file_outside_the_practice_folders(tmp_path):
    desk, server, port = _server(tmp_path)
    try:
        for bad in ("C:/Windows/evil.json", str(Path.home() / "Documents" / "x.json"), str(tmp_path / "s.txt")):
            entry = json.dumps({"host": "n.localhost", "kind": "notes", "data": {}, "title": "x", "state": bad})
            assert _raw_post(port, "/__register", entry, headers={webdesk.TOKEN_HEADER: server.token}) == 403, bad
        assert desk.get("n.localhost") is None
        assert webdesk.state_allowed(tmp_path / "ok.json") and not webdesk.state_allowed(tmp_path / ".." / ".." / "x")
    finally:
        server.shutdown(); server.server_close()


def test_state_only_from_the_apps_own_page(tmp_path):
    desk, server, port = _server(tmp_path)
    state = tmp_path / "notes.json"
    desk.add("notes.localhost", "notes", {"notes": []}, "Notes", str(state))
    try:
        body = json.dumps({"notes": [{"title": "a", "body": ""}]})
        assert _raw_post(port, "/state", body, host="notes.localhost",
                         headers={"Origin": "https://evil.example"}) == 403
        assert _raw_post(port, "/state", body, host="notes.localhost",
                         headers={"Referer": "http://mail.localhost/"}) == 403
        assert _raw_post(port, "/state", body, host="notes.localhost", ctype="text/plain") == 415
        assert not state.exists()
        assert _raw_post(port, "/state", body, host="notes.localhost",
                         headers={"Origin": "http://notes.localhost"}) == 200
        assert json.loads(state.read_text(encoding="utf-8"))["notes"][0]["title"] == "a"
    finally:
        server.shutdown(); server.server_close()


def test_the_token_file_goes_with_the_server(tmp_path):
    _desk, server, port = _server(tmp_path)
    assert webdesk.token_file(port).read_text(encoding="utf-8") == server.token
    server.shutdown(); server.server_close()
    assert not webdesk.token_file(port).exists()


def test_state_from_its_own_page_on_a_port_of_our_own(tmp_path):
    desk, server, port = _server(tmp_path)
    state = tmp_path / "mail.json"
    desk.add("mail.localhost", "mail", {"inbox": []}, "Mail", str(state))
    try:
        assert _raw_post(port, "/state", json.dumps({"sent": []}), host=f"mail.localhost:{port}",
                         headers={"Origin": f"http://mail.localhost:{port}"}) == 200
        assert state.exists()
    finally:
        server.shutdown(); server.server_close()
