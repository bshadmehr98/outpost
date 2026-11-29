import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from outpost.http import Http, HttpError


@pytest.fixture
def busy_server():
    """A server that answers 503 to the first request of each method, then 200 with what it was sent."""
    seen: list[tuple[str, int, str | None]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _answer(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            seen.append((self.command, len(body), self.headers.get("Content-Length")))
            first = sum(1 for method, _, _ in seen if method == self.command) == 1
            status = 503 if first else 200
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_GET = do_PUT = do_POST = do_HEAD = _answer  # noqa: N815  the names http.server calls

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", seen
    server.shutdown()


@pytest.fixture
def no_waiting(monkeypatch):
    monkeypatch.setattr(Http, "_sleep", staticmethod(lambda s: None))


def test_reads_are_retried_on_a_busy_server(busy_server, no_waiting, capsys):
    url, seen = busy_server
    assert Http(url).get("/x", ok=(200,)).status == 200
    assert [method for method, _, _ in seen] == ["GET", "GET"]
    assert "HTTP 503 from" in capsys.readouterr().err  # the retry is said on stderr


@pytest.mark.parametrize("method", ["PUT", "POST"])
def test_writes_are_not_retried_because_the_first_one_may_have_landed(busy_server, no_waiting, method):
    url, seen = busy_server
    with pytest.raises(HttpError, match="HTTP 503"):
        Http(url).request(method, "/upload", data=b"package", ok=(200, 201))
    assert [m for m, _, _ in seen] == [method]


def test_a_file_body_is_streamed_with_its_length(busy_server, tmp_path):
    url, seen = busy_server
    blob = tmp_path / "layer.tar.gz"
    blob.write_bytes(b"x" * 3_000_000)
    response = Http(url).request("PUT", "/blob", data=blob)
    assert response.status == 503 and seen == [("PUT", 3_000_000, "3000000")]
    assert Http(url).request("PUT", "/blob", data=blob).body == blob.read_bytes()


# -- the laptop's proxy -----------------------------------------------------------------


def start_recording_server() -> tuple[str, list[str], HTTPServer]:
    """A server that answers 200 to every GET and notes the path it was asked for. As a proxy, it is asked
    for the whole URL ("http://mirror.example/simple/")."""
    paths: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802  the name http.server calls
            paths.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}", paths, server


@pytest.fixture
def laptop_proxy(monkeypatch):
    """HTTP_PROXY and HTTPS_PROXY point at a recording server, and nothing is in NO_PROXY."""
    url, paths, server = start_recording_server()
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(name, url)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    yield paths
    server.shutdown()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_the_tunnel_on_this_machine_never_goes_through_the_laptops_proxy(laptop_proxy, host):
    """Gitea's API is reached through an ssh tunnel on 127.0.0.1; a corporate proxy cannot reach it."""
    url, paths, server = start_recording_server()
    try:
        tunnel = url.replace("127.0.0.1", host)
        assert Http(tunnel).get("/api/v1/version", ok=(200,)).text == "ok"
    finally:
        server.shutdown()
    assert paths == ["/api/v1/version"] and laptop_proxy == []


def test_mirrors_go_through_the_laptops_proxy(laptop_proxy):
    """fetch behind a corporate proxy: requests to mirrors go to the proxy the laptop names."""
    assert Http().get("http://mirror.example/simple/", ok=(200,)).text == "ok"
    assert laptop_proxy == ["http://mirror.example/simple/"]


def start_header_server(redirect_to: str | None = None) -> tuple[str, list[str | None], HTTPServer]:
    """A server that notes the Authorization header of each GET; with redirect_to, it answers 307 there."""
    seen: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802  the name http.server calls
            seen.append(self.headers.get("Authorization"))
            if redirect_to:
                self.send_response(307)
                self.send_header("Location", redirect_to + self.path)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}", seen, server


@pytest.mark.parametrize("how", ["get", "download"])
def test_the_token_is_not_sent_on_to_where_a_redirect_points(tmp_path, how):
    """A registry redirects a blob to its storage (S3, a CDN): the token is for the registry only. S3 refuses
    a request that carries both a signed URL and an Authorization header ("Only one auth mechanism allowed")."""
    storage, at_storage, storage_server = start_header_server()
    registry, at_registry, registry_server = start_header_server(redirect_to=storage)
    try:
        http = Http(registry)
        http.bearer = "registry-token"
        if how == "get":
            assert http.get("/v2/x/blobs/sha256:abc", ok=(200,)).body == b"ok"
        else:
            http.download("/v2/x/blobs/sha256:abc", tmp_path / "blob", quiet=True)
        assert at_registry == ["Bearer registry-token"]
        assert at_storage == [None]
    finally:
        storage_server.shutdown()
        registry_server.shutdown()
