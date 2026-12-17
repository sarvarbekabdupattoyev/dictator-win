"""Per-user setup steps that Dictator-Setup.exe runs once it has installed the program files.

Setup.exe (installer/dictator.iss) installs the machine-wide part itself: uv, Python 3.12 and the locked libraries in
`{app}\\runtime`. What follows belongs to the person who will use Dictator (their %LOCALAPPDATA%, their HKCU), so
Setup runs it as that user (not elevated) and follows the progress through a small status file:

    python -m dictator.cli.installer configure --language uz --mode native --provider chatgpt --whisper auto ...
    python -m dictator.cli.installer fetch --status <file> --whisper small --agent [--ollama-model qwen3:8b]
    python -m dictator.cli.installer fetch --ggml auto          # the native engine's whisper.cpp model (+ VAD)
    python -m dictator.cli.installer uninstall [--remove-data]

Everything downloaded here comes from a pinned, verified source: Hermes Agent's official install script at a pinned
commit (agent.native), Whisper models from Hugging Face (Systran / mobiuslabs CTranslate2 conversions; GGML files
for the native engine from the official whisper.cpp repository with pinned SHA-256 values), Ollama from its GitHub
release with a pinned SHA-256, models from the Ollama registry. A step that fails is reported and the
others still run; the app repeats what is missing on its first start, so setup never leaves Dictator unusable.

The status file is `key=value` lines (UTF-8) because Inno Setup's Pascal Script reads that without a JSON parser.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

OLLAMA_VERSION = "v0.40.19"
OLLAMA_SETUP_URL = f"https://github.com/ollama/ollama/releases/download/{OLLAMA_VERSION}/OllamaSetup.exe"
OLLAMA_SETUP_SHA256 = "8b5714e2516809bd8b95d136d42846df2d98b87df514cd5508eb69b5e5f43143"
OLLAMA_API = "http://127.0.0.1:11434"

# Approximate download sizes (MB) of the CTranslate2 Whisper models, only for the progress bar.
WHISPER_MB = {"tiny": 75, "base": 145, "small": 484, "medium": 1530, "large-v3": 3090, "large-v3-turbo": 1620,
              "distil-large-v3": 1510}
KEY_PROVIDERS = ("openrouter", "anthropic", "openai", "xai", "ollama-cloud")   # the app asks for the key
SIGN_IN_PROVIDERS = ("chatgpt",)                                               # the app runs the sign-in
LOCAL_PROVIDERS = ("ollama", "lmstudio")                                       # nothing to ask: configured here
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
HEARTBEAT = 3.0          # seconds between status writes; Setup gives up on a file that hasn't changed for 3 minutes


# ---------------------------------------------------------------------------------------------------------- status
class Status:
    """The file Setup.exe polls. One writer (this process); every write replaces the file atomically."""

    def __init__(self, path: Path | None, steps: list[str]):
        self.path = path
        self.steps = steps
        self.index = 0
        self.fraction = 0.0
        self.title = ""
        self.detail = ""
        self.failed: list[str] = []
        self.done = False
        self.beat = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        if path is not None:      # Setup treats a status file that stops changing as a dead process
            threading.Thread(target=self._heartbeat, name="setup-status", daemon=True).start()

    def _heartbeat(self) -> None:
        while not self._stop.wait(HEARTBEAT):
            self.write()

    def begin(self, index: int, title: str) -> None:
        self.index, self.title, self.detail, self.fraction = index, title, "", 0.0
        self.write()
        print(f"[{index + 1}/{len(self.steps)}] {title}", flush=True)

    def progress(self, detail: str | None = None, fraction: float | None = None) -> None:
        if detail is not None:
            self.detail = " ".join(detail.split())[:200]
        if fraction is not None:
            self.fraction = min(1.0, max(0.0, fraction))
        self.write()

    def fail(self, title: str, error: BaseException | str) -> None:
        text = f"{title}: {error}"
        self.failed.append(" ".join(text.split())[:300])
        print(f"FAILED {text}", file=sys.stderr, flush=True)
        self.write()

    def finish(self) -> None:
        self._stop.set()
        self.done = True
        self.index, self.fraction = len(self.steps), 0.0
        self.write()

    @property
    def percent(self) -> int:
        if not self.steps:
            return 100
        return int(100 * min(len(self.steps), self.index + self.fraction) / len(self.steps))

    def write(self) -> None:
        if self.path is None:
            return
        with self._lock:
            self.beat += 1
            self._write_locked()

    def _write_locked(self) -> None:
        assert self.path is not None
        lines = [
            f"beat={self.beat}",
            f"step={min(self.index + 1, len(self.steps))}", f"total={len(self.steps)}", f"percent={self.percent}",
            f"title={self.title}", f"detail={self.detail}", f"done={int(self.done)}", f"ok={int(not self.failed)}",
            *(f"failed={f}" for f in self.failed),
        ]
        data = ("\n".join(lines) + "\n").encode("utf-8")
        tmp = self.path.with_name(self.path.name + ".tmp")
        for _ in range(20):                               # Setup may be reading the file right now
            try:
                tmp.write_bytes(data)
                os.replace(tmp, self.path)
                return
            except PermissionError:
                time.sleep(0.05)


def _watch_size(folder: Path, expected_mb: float, report: Callable[[float], None], stop: threading.Event) -> None:
    """Hugging Face downloads print nothing we can read: measure the folder instead."""
    while not stop.wait(1.0):
        try:
            size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
        except OSError:
            continue
        report(min(0.99, size / (expected_mb * 1024 * 1024)))


# -------------------------------------------------------------------------------------------------------- configure
def configure(args: argparse.Namespace) -> int:
    """Write the choices made in Setup into this user's config (no network, a second at most).

    A user who already has Dictator set up (an earlier install, a source checkout) keeps their settings: only what
    is still missing is filled in, so a provider that already works is never replaced by the Setup default."""
    from ..core.config import ConfigStore
    from ..core.paths import Paths

    paths = Paths.default()
    existing = paths.config.exists()
    dictation_existing = paths.state_file("dictation.json").exists()
    paths.ensure()
    store = ConfigStore(paths)
    current = store.load()
    changes: dict[str, object] = {}
    if args.language in ("uz", "en", "ru") and not (existing and current.language):
        changes["language"] = args.language
    if args.mode in ("native", "docker") and not existing:
        changes["runMode"] = args.mode
    if args.provider and not current.providerConfigured:
        changes["provider"] = args.provider
        if args.model:
            changes["model"] = args.model
        # Key and sign-in providers stay "not configured": the app's first-run guide opens on that page and asks
        # for the key (stored with DPAPI) or runs the ChatGPT sign-in. Local providers need nothing more.
        changes["providerConfigured"] = args.provider in LOCAL_PROVIDERS
    if args.keep_awake and not existing:
        changes["keepAwake"] = args.keep_awake == "on"
    if args.launch_at_login and not existing:
        changes["launchAtLogin"] = args.launch_at_login == "on"
    if existing:
        print("config: an existing setup is kept; only missing settings are filled in", flush=True)
    if changes:
        store.set(**changes)
        print("config: " + ", ".join(f"{k}={v}" for k, v in changes.items()), flush=True)

    if args.launch_at_login == "on" and not existing and sys.platform == "win32":   # "off" leaves an entry alone
        from ..winctl import login

        login.set_enabled(True)
    if args.microphone == "on" and sys.platform == "win32":
        allow_microphone()
    if (args.whisper or args.dictation) and not dictation_existing:
        from ..dictation import settings as dsettings

        path = paths.state_file("dictation.json")
        saved = dsettings.load(path)
        updates: dict[str, object] = {}
        if args.whisper and args.whisper in dsettings.WHISPER_MODELS:
            updates["whisper_model"] = args.whisper
        if args.dictation:
            updates["enabled"] = args.dictation == "on"
        if updates:
            import dataclasses

            dsettings.save(path, dataclasses.replace(saved, **updates))
            print("dictation: " + ", ".join(f"{k}={v}" for k, v in updates.items()), flush=True)
    return 0


def allow_microphone() -> None:
    """Settings › Privacy › Microphone: "Microphone access" and "Let desktop apps access your microphone" for this
    user (the person ticked "Microphone" in Setup). The device-wide switch is set by Setup itself when elevated."""
    import winreg

    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    for sub in (base, base + r"\NonPackaged"):
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Value", 0, winreg.REG_SZ, "Allow")
    print("microphone: allowed for desktop apps", flush=True)


# ------------------------------------------------------------------------------------------------------------ fetch
def fetch(args: argparse.Namespace) -> int:
    """Download what this user's Dictator needs, each step independent of the others."""
    from ..core.tls import use_system_certs

    use_system_certs()                       # TLS-inspecting networks: trust what Windows trusts
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

    plan: list[tuple[str, Callable[[Status], None]]] = []
    whisper = _whisper_name(args.whisper, args.cuda == "on")
    if whisper:
        plan.append((f"Whisper {whisper}", lambda st: fetch_whisper(st, whisper)))
    ggml = _ggml_name(getattr(args, "ggml", ""), args.cuda == "on")
    if ggml:
        plan.append((f"Whisper {ggml} (native)", lambda st: fetch_ggml(st, ggml)))
    if args.agent:
        plan.append(("Hermes agent", fetch_agent))
    if args.memory:
        plan.append(("Deep memory", fetch_memory))
    if args.ollama_model:
        plan.append(("Ollama", lambda st: fetch_ollama(st, args.ollama_model)))
    status = Status(Path(args.status) if args.status else None, [title for title, _ in plan])
    for i, (title, step) in enumerate(plan):
        status.begin(i, title)
        try:
            step(status)
        except Exception as e:  # noqa: BLE001 - report, then go on with the next step
            status.fail(title, e)
    status.finish()
    return 0 if not status.failed else 1


def _whisper_name(choice: str | None, cuda: bool) -> str:
    if not choice or choice == "none":
        return ""
    if choice == "auto":                     # the same rule as WhisperConfig.resolved()
        return "large-v3-turbo" if cuda else "small"
    return choice


def fetch_whisper(st: Status, name: str) -> None:
    from faster_whisper.utils import download_model

    from ..core.paths import Paths
    from ..dictation.whisper_engine import default_download_root

    root = Path(default_download_root(Paths.default().ensure().cache))
    st.progress(f"~{WHISPER_MB.get(name, 500)} MB → {root}")
    stop = threading.Event()
    watcher = threading.Thread(target=_watch_size, args=(root, WHISPER_MB.get(name, 500),
                                                         lambda f: st.progress(fraction=f), stop), daemon=True)
    watcher.start()
    try:
        path = download_model(name, cache_dir=str(root))
    finally:
        stop.set()
    st.progress(str(path), 1.0)


def _ggml_name(choice: str | None, cuda: bool) -> str:
    from ..dictation.ggml_models import native_model_name

    if not choice or choice == "none":
        return ""
    return native_model_name(choice, cuda) or ""


def fetch_ggml(st: Status, name: str) -> None:
    """The native engine's GGML model and the Silero VAD model, next to faster-whisper's models, SHA-256 pinned."""
    from ..core.paths import Paths
    from ..dictation import ggml_models

    root = ggml_models.models_root(Paths.default().ensure().cache)
    model = ggml_models.MODELS[name]
    st.progress(f"~{model.size // 1_000_000} MB → {root}")
    ggml_models.fetch(ggml_models.VAD, root)
    path = ggml_models.fetch(model, root, lambda f: st.progress(fraction=f))
    st.progress(str(path), 1.0)


def fetch_agent(st: Status) -> None:
    """Native mode: Hermes Agent (official installer, pinned commit). Docker mode: build both images when Docker
    Desktop is running; otherwise the app builds them on its first start."""
    from ..app.wiring import build_harness

    async def run() -> None:
        harness = build_harness(headless=True)
        runtime = harness.components["runtime"]

        def on_status(s) -> None:
            prog = getattr(s, "progress", None) or {}
            fraction = prog["step"] / max(1, prog["total"]) if prog.get("total") else None
            st.progress(s.detail or None, fraction)

        harness.on_status(on_status)
        if await runtime.installed():
            st.progress("already installed", 1.0)
            return
        if harness.config.runMode == "docker":
            docker = getattr(runtime, "docker", None)
            if docker is None or not await docker.available():
                st.progress("Docker Desktop is not running yet: the app builds the images on its first start", 1.0)
                return
        await runtime.install()

    asyncio.run(run())
    st.progress(None, 1.0)


def fetch_memory(st: Status) -> None:
    """Deep memory on this PC (Hindsight + embedded PostgreSQL), unless the user turned it off. Its embedding models
    still download on the server's first start."""
    from ..app.wiring import build_harness

    async def run() -> None:
        harness = build_harness(headless=True)
        local = harness.components.get("deep_memory_local")
        if local is None or not local.enabled():
            st.progress("off", 1.0)
            return
        if local.installed():
            st.progress("already installed", 1.0)
            return
        st.progress("hindsight-api-slim, PostgreSQL + pgvector", 0.1)
        await local.install()

    asyncio.run(run())
    st.progress(None, 1.0)


def fetch_ollama(st: Status, model: str) -> None:
    import httpx

    exe = _ollama_exe()
    if exe is None:
        st.progress(f"Ollama {OLLAMA_VERSION} (~1.9 GB)")
        with tempfile.TemporaryDirectory(prefix="dictator-ollama-") as tmp:
            setup = Path(tmp) / "OllamaSetup.exe"
            download(OLLAMA_SETUP_URL, setup, OLLAMA_SETUP_SHA256,
                     lambda f: st.progress(fraction=0.4 * f))
            st.progress("installing Ollama", 0.4)
            # Ollama's own installer (Inno Setup): per user, no prompts, no reboot
            subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"], check=True,
                           timeout=1800, creationflags=NO_WINDOW)
        exe = _ollama_exe()
        if exe is None:
            raise RuntimeError("Ollama was installed but ollama.exe was not found")
    if not _ollama_up():
        subprocess.Popen([str(exe), "serve"], creationflags=NO_WINDOW | 0x00000008,   # DETACHED_PROCESS
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        for _ in range(60):
            if _ollama_up():
                break
            time.sleep(1)
        else:
            raise RuntimeError("the Ollama server did not start")
    st.progress(f"ollama pull {model}", 0.45)
    with httpx.Client(timeout=httpx.Timeout(30, read=600)) as client, \
            client.stream("POST", f"{OLLAMA_API}/api/pull", json={"model": model, "stream": True}) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("error"):
                raise RuntimeError(event["error"])
            total, done = event.get("total") or 0, event.get("completed") or 0
            fraction = 0.45 + 0.55 * (done / total) if total else None
            detail = event.get("status", "")
            if total:
                detail += f" {done / 1e9:.1f}/{total / 1e9:.1f} GB"
            st.progress(detail, fraction)
    st.progress(f"{model} ready", 1.0)


def _ollama_exe() -> Path | None:
    found = shutil.which("ollama")
    if found:
        return Path(found)
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return local if local.exists() else None


def _ollama_up() -> bool:
    import httpx

    try:
        return httpx.get(f"{OLLAMA_API}/api/version", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def download(url: str, dest: Path, sha256: str, report: Callable[[float], None]) -> None:
    """Stream to disk and refuse the file unless its SHA-256 is the pinned one."""
    import httpx

    digest = hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(30, read=120)) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        got = 0
        with dest.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                if total:
                    report(got / total)
    if digest.hexdigest() != sha256:
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"{url}: SHA-256 mismatch (got {digest.hexdigest()})")


# -------------------------------------------------------------------------------------------------------- uninstall
def uninstall(args: argparse.Namespace) -> int:
    """Undo what belongs to this user: the login item always; with --remove-data also the data folder, the
    embedded Postgres of deep memory, the native agent's files in ~/.harness and the Docker containers/images of the
    isolated mode."""
    from ..core.paths import Paths, agent_home

    if sys.platform == "win32":
        from ..winctl import login

        # only the entry that starts THIS installation (another copy, e.g. a dev checkout, keeps its own)
        runtime = str(Path(sys.executable).parent).lower()
        if runtime in login.state().command.lower():
            login.disable()
            print("login item removed", flush=True)
    if not args.remove_data:
        return 0
    home = Paths.default().home
    if shutil.which("docker"):
        for argv in (["docker", "rm", "-f", "dictator-agent", "dictator-relay"], ["docker", "volume", "rm", "dictator-run"],
                     ["docker", "image", "rm", "-f", "dictator-agent:latest", "dictator-agent:current",
                      "dictator-relay:latest"]):
            subprocess.run(argv, capture_output=True, timeout=120, creationflags=NO_WINDOW, check=False)
    pg_name = "dictator-memory-" + hashlib.sha1(str((home / "hindsight").resolve()).lower().encode()).hexdigest()[:8]
    for folder in (home, Path.home() / ".pg0" / "instances" / pg_name):
        if folder.exists():
            remove_tree(folder)
            print(f"removed {folder}" if not folder.exists() else f"partly removed {folder}", flush=True)
    remove_agent_files(agent_home() / ".harness")
    return 0


AGENT_FILES = ("secrets.env", "secrets.env.tmp", "ASSISTANT.md", "PLUGINS.md")


def remove_agent_files(folder: Path) -> None:
    """What the native agent's runtime and harness_mcp.py write to ~/.harness (secrets.env holds secret values);
    anything else there is left alone, and the folder goes only when that leaves it empty."""
    if not folder.is_dir():
        return
    for name in AGENT_FILES:
        (folder / name).unlink(missing_ok=True)
    if (folder / "plugins").is_dir():
        remove_tree(folder / "plugins")
    try:
        folder.rmdir()
    except OSError:
        pass
    print(f"removed the agent's files in {folder}", flush=True)


def remove_tree(folder: Path) -> None:
    """rmtree that also deletes read-only files (git objects in Hermes' checkout) and goes on past locked ones."""
    import stat

    def retry_writable(func, path, _exc) -> None:
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    shutil.rmtree(folder, onexc=retry_writable)


# ------------------------------------------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m dictator.cli.installer", description="Dictator Setup's per-user steps")
    p.add_argument("--home", help="data folder instead of %%LOCALAPPDATA%%\\Dictator (portable/test installs)")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("configure")
    c.add_argument("--language", choices=["uz", "en", "ru"])
    c.add_argument("--mode", choices=["native", "docker"])
    c.add_argument("--provider", default="")
    c.add_argument("--model", default="")
    c.add_argument("--whisper", default="")
    c.add_argument("--dictation", choices=["on", "off"])
    c.add_argument("--microphone", choices=["on", "off"])
    c.add_argument("--launch-at-login", choices=["on", "off"])
    c.add_argument("--keep-awake", choices=["on", "off"])
    c.set_defaults(fn=configure)
    f = sub.add_parser("fetch")
    f.add_argument("--status", help="key=value progress file that Setup polls")
    f.add_argument("--whisper", default="")
    f.add_argument("--ggml", default="", help="native engine model: auto, tiny, small, large-v3-turbo[-q5_0]")
    f.add_argument("--cuda", choices=["on", "off"], default="off")
    f.add_argument("--agent", action="store_true", help="install Hermes (native) or build the images (docker)")
    f.add_argument("--memory", action="store_true", help="install the local deep-memory server (Hindsight)")
    f.add_argument("--ollama-model", default="")
    f.set_defaults(fn=fetch)
    u = sub.add_parser("uninstall")
    u.add_argument("--remove-data", action="store_true")
    u.set_defaults(fn=uninstall)
    args = p.parse_args(argv)
    if args.home:
        os.environ["DICTATOR_HOME"] = args.home
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
