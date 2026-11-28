"""Ollama 導入支援：ローカル限定・状態確認・モデル取得（疑似サーバー）。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from secmask.core import ollama_setup as osu


class _H(BaseHTTPRequestHandler):
    models = ["qwen3:4b"]

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/version":
            self._send({"version": "0.13.0"})
        elif self.path == "/api/tags":
            self._send({"models": [{"name": m} for m in self.models]})
        else:
            self._send({}, 404)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        if req["model"] == "missing:1b":
            self.wfile.write(b'{"error":"pull model manifest: file does not exist"}\n')
            return
        for ev in ({"status": "pulling manifest"}, {"status": "pulling abc", "completed": 50, "total": 100},
                   {"status": "pulling abc", "completed": 100, "total": 100}, {"status": "success"}):
            self.wfile.write((json.dumps(ev) + "\n").encode())
        _H.models.append(req["model"])


@pytest.fixture()
def server():
    srv = HTTPServer(("127.0.0.1", 0), _H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_remote_url_rejected():
    with pytest.raises(ValueError):
        osu._conn("http://example.com:11434", 1)
    with pytest.raises(ValueError):
        osu._conn("https://127.0.0.1:11434", 1)


def test_status_and_pull(server):
    st = osu.check(server, "qwen3")
    assert st.running and st.version == "0.13.0" and st.configured_model == "qwen3:4b" and st.ready
    seen = []
    assert osu.pull_model(server, "gemma3:4b", lambda s, d, t: seen.append((s, d, t))) is None
    assert ("ダウンロードしています", 100, 100) in seen
    assert "gemma3:4b" in osu.list_models(server)
    err = osu.pull_model(server, "missing:1b", lambda *a: None)
    assert err and "見つかりません" in err


def test_not_running():
    st = osu.check("http://127.0.0.1:9", "x")
    assert not st.running and not st.ready and st.models == []
