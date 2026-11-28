"""Ollama（ローカルLLM実行環境）の導入支援：検出・インストール・起動・モデル取得・状態確認。

方針:
  - SecMask 自身が外部と通信するのは、このPCの Ollama（127.0.0.1）への接続だけ。
  - インストールやモデルのダウンロードは Ollama / winget / ブラウザ（いずれも利用者が明示的に実行）が行う。
    ネット接続が必要な操作は、画面で「インターネットに接続します」と明示してから実行する。
  - オフライン環境向けに、手元のインストーラーの実行・GGUF ファイルからのモデル登録にも対応。
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

DEFAULT_URL = "http://127.0.0.1:11434"
DOWNLOAD_PAGE = "https://ollama.com/download/windows"
WINGET_ID = "Ollama.Ollama"


@dataclass
class ModelSuggestion:
    name: str
    size: str
    note: str


# 日本語に対応し、業務PCでも動かしやすいモデルの例（名前は自由に入力できる）
SUGGESTIONS = [
    ModelSuggestion("qwen3:4b", "約2.5GB", "おすすめ。メモリ8GB以上のPCで動作。速さと精度のバランスが良い"),
    ModelSuggestion("qwen3:1.7b", "約1.4GB", "軽量。GPUのない・メモリの少ないPC向け（精度はやや下がる）"),
    ModelSuggestion("gemma3:4b", "約3.3GB", "メモリ8GB以上。日本語の文章理解が得意"),
    ModelSuggestion("qwen3:8b", "約5.2GB", "メモリ16GB以上。精度重視（処理は遅め）"),
    ModelSuggestion("gemma3:12b", "約8GB", "メモリ32GB以上またはGPU搭載PC向け"),
]


def _no_window() -> int:
    return 0x08000000 if sys.platform.startswith("win") else 0  # CREATE_NO_WINDOW


def find_ollama() -> Optional[str]:
    cands = [shutil.which("ollama") or ""]
    if sys.platform.startswith("win"):
        la = os.environ.get("LOCALAPPDATA", "")
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        cands += [os.path.join(la, "Programs", "Ollama", "ollama.exe"), os.path.join(pf, "Ollama", "ollama.exe")]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def find_winget() -> Optional[str]:
    if not sys.platform.startswith("win"):
        return None
    w = shutil.which("winget")
    if w:
        return w
    la = os.environ.get("LOCALAPPDATA", "")
    cand = os.path.join(la, "Microsoft", "WindowsApps", "winget.exe")
    return cand if os.path.exists(cand) else None


def _conn(url: str, timeout: float):
    from urllib.parse import urlparse
    from .detectors.llm import LOOPBACK
    u = urlparse(url)
    if u.scheme != "http" or (u.hostname or "") not in LOOPBACK:
        raise ValueError("Ollama の接続先はこのPC（127.0.0.1 / localhost）に限定されています")
    return http.client.HTTPConnection(u.hostname, u.port or 11434, timeout=timeout)


def _get_json(url: str, path: str, timeout: float = 3.0):
    conn = _conn(url, timeout)
    try:
        conn.request("GET", path)
        r = conn.getresponse()
        if r.status != 200:
            return None
        return json.loads(r.read(5 * 1024 * 1024))
    except (OSError, ValueError):
        return None
    finally:
        conn.close()


def server_version(url: str = DEFAULT_URL) -> Optional[str]:
    data = _get_json(url, "/api/version", timeout=2.0)
    return data.get("version") if isinstance(data, dict) else None


def list_models(url: str = DEFAULT_URL) -> list[str]:
    data = _get_json(url, "/api/tags")
    if not isinstance(data, dict):
        return []
    return sorted(m.get("name", "") for m in data.get("models", []) if m.get("name"))


def start_server(cmd: str) -> bool:
    """Ollama を起動する（Windows ではトレイ常駐アプリがあればそれを優先）。"""
    try:
        if sys.platform.startswith("win"):
            app = Path(cmd).with_name("ollama app.exe")
            if app.exists():
                subprocess.Popen([str(app)], close_fds=True, creationflags=0x00000008)  # DETACHED_PROCESS
                return True
            subprocess.Popen([cmd, "serve"], close_fds=True, creationflags=_no_window() | 0x00000008)
        else:
            subprocess.Popen([cmd, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        return True
    except OSError:
        return False


def install_with_winget(on_line: Callable[[str], None]) -> int:
    """winget で Ollama をインストールする（インターネット接続が必要）。終了コードを返す。"""
    w = find_winget()
    if not w:
        on_line("winget（アプリ インストーラー）が見つかりません。公式サイトからインストーラーを入手してください。")
        return -1
    args = [w, "install", "--id", WINGET_ID, "-e", "--silent",
            "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]
    return _run_stream(args, on_line, timeout=1800)


def run_installer(path: str) -> bool:
    """手元にある Ollama のインストーラー（OllamaSetup.exe）を実行する（オフライン配布向け）。"""
    if not path.lower().endswith(".exe") or not os.path.isfile(path):
        return False
    try:
        subprocess.Popen([path], close_fds=True)
        return True
    except OSError:
        return False


def pull_model(url: str, name: str, on_progress: Callable[[str, int, int], None],
               cancel: Callable[[], bool] = lambda: False) -> Optional[str]:
    """モデルを取得する（Ollama がインターネットからダウンロード）。失敗時はメッセージを返す。"""
    if not name.strip():
        return "モデル名を入力してください"
    conn = _conn(url, timeout=600)
    try:
        body = json.dumps({"model": name.strip(), "name": name.strip(), "stream": True}).encode("utf-8")
        conn.request("POST", "/api/pull", body=body, headers={"Content-Type": "application/json"})
        r = conn.getresponse()
        if r.status != 200:
            return f"Ollama がエラーを返しました（HTTP {r.status}）"
        buf = b""
        while True:
            if cancel():
                return "中止しました"
            chunk = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("error"):
                    return _friendly(ev["error"])
                on_progress(_status_ja(ev.get("status", "")), int(ev.get("completed") or 0), int(ev.get("total") or 0))
                if ev.get("status") == "success":
                    return None
        return None
    except OSError as e:
        return f"Ollama に接続できません（{type(e).__name__}）。Ollama を起動してから再度お試しください"
    finally:
        conn.close()


def create_from_gguf(cmd: str, name: str, gguf: str, workdir: Path, on_line: Callable[[str], None]) -> int:
    """手元の GGUF モデルファイルを Ollama に登録する（オフライン環境向け）。"""
    workdir.mkdir(parents=True, exist_ok=True)
    mf = workdir / "Modelfile"
    mf.write_text(f'FROM "{gguf}"\nPARAMETER temperature 0\n', encoding="utf-8")
    try:
        return _run_stream([cmd, "create", name, "-f", str(mf)], on_line, timeout=3600)
    finally:
        try:
            mf.unlink()
        except OSError:
            pass


def _run_stream(args, on_line, timeout: int) -> int:
    try:
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=_no_window())
    except OSError as e:
        on_line(f"実行できませんでした（{type(e).__name__}）")
        return -1
    for raw in iter(p.stdout.readline, b""):
        line = raw.decode("utf-8", "replace").strip("\r\n -\\|/")
        if line:
            on_line(line)
    try:
        return p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        return -1


def _status_ja(s: str) -> str:
    if s.startswith("pulling manifest"):
        return "モデル情報を取得しています"
    if s.startswith("pulling"):
        return "ダウンロードしています"
    if s.startswith("verifying"):
        return "ファイルを確認しています"
    if s.startswith("writing"):
        return "保存しています"
    if s == "success":
        return "完了しました"
    return s


def _friendly(err: str) -> str:
    e = err.lower()
    if "not found" in e or "file does not exist" in e:
        return "そのモデル名は見つかりませんでした。名前（例: qwen3:4b）を確認してください"
    if "connection" in e or "dial" in e or "tls" in e or "proxy" in e:
        return "インターネットに接続できませんでした。社内ネットワークの制限がある場合は、管理者に相談するか GGUF ファイルから登録してください"
    if "space" in e:
        return "ディスクの空き容量が不足しています"
    return f"取得に失敗しました：{err[:200]}"


@dataclass
class Status:
    installed: bool
    path: str
    running: bool
    version: str
    models: list
    configured_model: str

    @property
    def ready(self) -> bool:
        return self.installed and self.running and bool(self.configured_model) and self.configured_model in self.models


def check(url: str = DEFAULT_URL, configured_model: str = "") -> Status:
    path = find_ollama() or ""
    ver = server_version(url) or ""
    models = list_models(url) if ver else []
    if configured_model and configured_model not in models and ":" not in configured_model:
        configured_model = next((m for m in models if m.startswith(configured_model + ":")), configured_model)
    return Status(bool(path) or bool(ver), path, bool(ver), ver, models, configured_model)
