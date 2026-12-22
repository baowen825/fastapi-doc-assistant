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
