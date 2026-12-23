"""The two local launchers share a server without instrumenting the main app."""
from fastapi.testclient import TestClient

from start_demo import local_application, landing_page, already_running


def test_free_loopback_port_does_not_depend_on_windows_refusal_delay():
    import socket
    from unittest.mock import patch

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with patch("start_demo.HTTPConnection") as http:
        http.return_value.request.side_effect = TimeoutError
        assert already_running(port) is False
        http.assert_not_called()


def test_occupied_unrecognized_port_is_not_reused():
    import socket
    from unittest.mock import patch
    import pytest

    with socket.socket() as listener, patch("start_demo.HTTPConnection") as http:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        http.return_value.getresponse.return_value.status = 404
        with pytest.raises(RuntimeError, match="占用"):
            already_running(port)


def test_same_service_has_separate_entry_points():
    assert landing_page(8765, False) == "http://127.0.0.1:8765/#demo"
    assert landing_page(8765, True) == "http://127.0.0.1:8765/#plugin"


def test_plugin_is_local_opt_in_and_standard_web_works_without_it():
    for enabled in (False, True, False):
        application = local_application(8765, enabled)
        with TestClient(application, base_url="http://127.0.0.1:8765",
                        client=("127.0.0.1", 7777)) as client:
            assert client.get("/health").json() == {"status": "ok"}
            assert client.get("/docs").status_code == 200
            assert "/ask/repair" in client.get("/openapi.json").json()["paths"]
            assert client.get("/ask/plugin/session", headers={"X-Assistant-UI":"1"}).status_code == (200 if enabled else 404)


def test_reserved_windows_port_is_skipped_and_an_explicit_port_is_respected(tmp_path, monkeypatch):
    from unittest.mock import patch
    import pytest
    import start_demo

    monkeypatch.setattr(start_demo, "port_file", lambda: tmp_path / "port")
    with patch("start_demo.socket.socket") as socket, patch("start_demo.HTTPConnection") as http:
        sock = socket.return_value.__enter__.return_value
        sock.bind.side_effect = [PermissionError(13, "access denied"), None]
        http.return_value.request.side_effect = TimeoutError
        assert start_demo.choose_port() == (18765, False)
        assert [c.args[0] for c in sock.bind.call_args_list] == [
            ("127.0.0.1", 8765), ("127.0.0.1", 18765)
        ]
        sock.bind.side_effect = PermissionError(13, "access denied")
        with pytest.raises(RuntimeError, match="保留|权限"):
            start_demo.choose_port(8765)


def test_automatic_start_remembers_real_port_and_rechecks_identity(tmp_path, monkeypatch):
    from unittest.mock import patch
    import start_demo

    state = tmp_path / "state" / "port"
    monkeypatch.setattr(start_demo, "port_file", lambda: state)
    start_demo.remember_port(18765)
    assert state.read_text(encoding="ascii").strip() == "18765"
    with patch("start_demo.already_running", return_value=True) as probe:
        assert start_demo.choose_port() == (18765, True)
        probe.assert_called_once_with(18765)
    with patch("start_demo.already_running", side_effect=[RuntimeError("占用"), False]):
        assert start_demo.choose_port() == (8765, False)
    state.write_text("bad port", encoding="ascii")
    with patch("start_demo.already_running", return_value=False):
        assert start_demo.choose_port() == (8765, False)
        assert start_demo.choose_port(7891) == (7891, False)


def test_cli_opens_the_selected_address_and_reuses_the_service(monkeypatch):
    from unittest.mock import patch
    import start_demo

    monkeypatch.setattr("sys.argv", ["start_demo.py", "--plugin"])
    with patch("start_demo.choose_port", return_value=(18765, True)), \
            patch("start_demo.remember_port"), patch("start_demo.webbrowser.open") as browser, \
            patch("start_demo.subprocess.run") as init:
        start_demo.main()
        browser.assert_called_once_with("http://127.0.0.1:18765/#plugin")
        init.assert_not_called()


def test_workbench_home_revalidates_after_a_frontend_update(tmp_path):
    from main import WorkbenchFiles

    home = tmp_path / "index.html"
    home.write_text("first build", encoding="utf-8")
    from fastapi import FastAPI
    site = FastAPI()
    site.mount("/", WorkbenchFiles(directory=tmp_path, html=True))
    with TestClient(site) as client:
        old = client.get("/")
        assert old.headers["cache-control"] == "no-cache"
        headers = {"If-None-Match": old.headers["etag"]}
        cached = client.get("/index.html", headers=headers)
        assert cached.status_code == 304 and cached.headers["cache-control"] == "no-cache"
        home.write_text("new version with tool calling", encoding="utf-8")
        assert client.get("/", headers=headers).text == "new version with tool calling"
