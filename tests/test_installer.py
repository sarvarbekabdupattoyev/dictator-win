"""The per-user steps Dictator-Setup.exe runs (dictator.cli.installer) and the packaged Docker build context."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from dictator.agent import docker_runtime
from dictator.cli import installer


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTATOR_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    return tmp_path / "home"


def read_status(path: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        out.setdefault(key, []).append(value)
    return out


def test_configure_writes_the_setup_choices(home):
    assert installer.main(["configure", "--language", "ru", "--mode", "docker", "--provider", "chatgpt",
                           "--whisper", "medium", "--dictation", "on", "--keep-awake", "on"]) == 0
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert cfg["language"] == "ru" and cfg["runMode"] == "docker" and cfg["provider"] == "chatgpt"
    assert cfg["keepAwake"] is True
    assert cfg["providerConfigured"] is False            # the app's guide runs the ChatGPT sign-in
    dictation = json.loads((home / "state" / "dictation.json").read_text(encoding="utf-8"))
    assert dictation["whisperModel"] == "medium" and dictation["enabled"] is True


def test_configure_local_provider_is_ready_without_a_key(home):
    installer.main(["configure", "--provider", "ollama", "--model", "qwen3:8b"])
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert cfg["provider"] == "ollama" and cfg["model"] == "qwen3:8b" and cfg["providerConfigured"] is True


def test_home_flag_redirects_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("DICTATOR_HOME", raising=False)
    monkeypatch.setenv("DICTATOR_INSECURE_SECRETS", "1")
    target = tmp_path / "portable"
    installer.main(["--home", str(target), "configure", "--language", "en"])
    assert json.loads((target / "config.json").read_text(encoding="utf-8"))["language"] == "en"


@pytest.mark.parametrize(("choice", "cuda", "name"), [
    ("auto", True, "large-v3-turbo"), ("auto", False, "small"), ("tiny", True, "tiny"), ("none", False, ""),
    ("", False, ""),
])
def test_whisper_auto_matches_the_engine_rule(choice, cuda, name):
    assert installer._whisper_name(choice, cuda) == name


@pytest.mark.parametrize(("choice", "cuda", "name"), [
    ("auto", False, "small"), ("auto", True, "large-v3-turbo"), ("large-v3-turbo-q5_0", False, "large-v3-turbo-q5_0"),
    ("medium", False, ""), ("none", False, ""), ("", False, ""),
])
def test_ggml_names_for_the_native_engine(choice, cuda, name):
    assert installer._ggml_name(choice, cuda) == name


def test_fetch_ggml_puts_the_model_and_the_vad_next_to_the_whisper_models(home, tmp_path, monkeypatch):
    from dictator.dictation import ggml_models

    fetched = []
    monkeypatch.setattr(ggml_models, "fetch", lambda model, root, report=None: fetched.append((model.file, root)))
    status = tmp_path / "status.txt"
    assert installer.main(["fetch", "--status", str(status), "--ggml", "auto"]) == 0
    assert [f for f, _ in fetched] == ["ggml-silero-v5.1.2.bin", "ggml-small.bin"]
    assert all(root.parts[-2:] == ("whisper", "ggml") for _, root in fetched)
    assert read_status(status)["ok"] == ["1"]


def test_fetch_runs_every_step_and_reports_failures(home, tmp_path, monkeypatch):
    calls = []

    def ok(st):
        calls.append("whisper")
        st.progress("halfway", 0.5)

    def broken(st):
        calls.append("agent")
        raise RuntimeError("network down\nsecond line")

    monkeypatch.setattr(installer, "fetch_whisper", lambda st, name: ok(st))
    monkeypatch.setattr(installer, "fetch_agent", broken)
    status = tmp_path / "status.txt"
    code = installer.main(["fetch", "--status", str(status), "--whisper", "small", "--agent"])
    assert code == 1 and calls == ["whisper", "agent"]
    s = read_status(status)
    assert s["done"] == ["1"] and s["ok"] == ["0"] and s["total"] == ["2"] and s["percent"] == ["100"]
    assert s["failed"] == ["Hermes agent: network down second line"]          # one line per failure


def test_status_percent_counts_finished_steps(tmp_path):
    st = installer.Status(tmp_path / "s.txt", ["a", "b", "c", "d"])
    st.begin(1, "b")
    st.progress("x", 0.5)
    assert st.percent == 37
    assert read_status(tmp_path / "s.txt")["step"] == ["2"]


def test_download_refuses_a_wrong_hash(tmp_path, monkeypatch):
    class FakeResponse:
        headers = {"content-length": "4"}

        def raise_for_status(self):
            return None

        def iter_bytes(self, _size):
            yield b"evil"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    import httpx

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeResponse())
    dest = tmp_path / "f.exe"
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        installer.download("https://example.invalid/f.exe", dest, "0" * 64, lambda f: None)
    assert not dest.exists()


def test_uninstall_keeps_data_unless_asked(home, monkeypatch):
    installer.main(["configure", "--language", "uz"])
    monkeypatch.setattr(installer.shutil, "which", lambda _name: None)          # no docker calls in tests
    if sys.platform == "win32":
        from dictator.winctl import login

        monkeypatch.setattr(login, "disable", lambda *a, **k: None)
    installer.main(["uninstall"])
    assert home.exists()
    installer.main(["uninstall", "--remove-data"])
    assert not home.exists()


def test_packaged_agent_context_gets_this_pcs_roots(tmp_path, monkeypatch):
    src = tmp_path / "pkg" / "agent"
    (src / "certs").mkdir(parents=True)
    (src / "Dockerfile").write_text("FROM debian\n", encoding="utf-8")
    (src / "certs" / "README").write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(docker_runtime, "docker_context_dir", lambda name: src)
    ctx = docker_runtime.build_context("agent", tmp_path / "cache")
    assert ctx != src and (ctx / "Dockerfile").exists()
    if sys.platform == "win32":
        crts = list((ctx / "certs").glob("win-*.crt"))
        assert crts and crts[0].read_text(encoding="ascii").startswith("-----BEGIN CERTIFICATE-----")
    assert not list((src / "certs").glob("*.crt"))                             # the package stays untouched
    assert docker_runtime.build_context("relay", tmp_path / "cache") == src  # only the agent image needs CAs


def test_fetch_memory_step_is_planned(home, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(installer, "fetch_memory", lambda st: seen.append("memory"))
    status = tmp_path / "s.txt"
    assert installer.main(["fetch", "--status", str(status), "--memory"]) == 0
    assert seen == ["memory"] and read_status(status)["ok"] == ["1"]


def test_hindsight_uses_the_installed_uv_and_python(tmp_path, monkeypatch):
    from dictator.memory import local_hindsight as lh

    app = tmp_path / "Dictator"
    (app / "uv").mkdir(parents=True)
    (app / "uv" / "uv.exe").write_bytes(b"")
    scripts = app / "runtime" / "Scripts"
    scripts.mkdir(parents=True)
    monkeypatch.setattr(lh.sys, "executable", str(scripts / "pythonw.exe"))
    assert lh._bundled_uv() == str((app / "uv" / "uv.exe").resolve())
    base = app / "python"
    base.mkdir()
    (base / "python.exe").write_bytes(b"")
    monkeypatch.setattr(lh.sys, "_base_executable", str(base / "pythonw.exe"), raising=False)
    assert lh._base_python() == str(base / "python.exe")          # a console interpreter for uv to query
    monkeypatch.setattr(lh.sys, "executable", str(tmp_path / "python.exe"))
    assert lh._bundled_uv() is None


def test_app_caps_blas_threads_but_not_for_the_agent(monkeypatch):
    pytest.importorskip("PySide6")
    from dictator.app import main as app_main

    monkeypatch.delenv("OPENBLAS_NUM_THREADS", raising=False)
    monkeypatch.delenv(app_main.BLAS_MARK, raising=False)
    app_main._cap_blas_threads()
    import os

    assert os.environ["OPENBLAS_NUM_THREADS"] == app_main.BLAS_THREADS and os.environ[app_main.BLAS_MARK] == "1"
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "16")
    monkeypatch.delenv(app_main.BLAS_MARK)
    app_main._cap_blas_threads()
    assert os.environ["OPENBLAS_NUM_THREADS"] == "16" and app_main.BLAS_MARK not in os.environ   # the user's wins


def test_hermes_does_not_inherit_the_apps_blas_cap(home, monkeypatch):
    from dictator.agent.native import NativeRuntime
    from dictator.core.harness import Harness

    runtime = NativeRuntime(Harness())
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "4")
    monkeypatch.setenv("DICTATOR_SET_OPENBLAS", "1")
    env = runtime._env()
    assert "OPENBLAS_NUM_THREADS" not in env and "DICTATOR_SET_OPENBLAS" not in env
    monkeypatch.delenv("DICTATOR_SET_OPENBLAS")
    assert runtime._env()["OPENBLAS_NUM_THREADS"] == "4"           # set by the user: kept


def test_status_heartbeat_keeps_the_file_changing(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(installer, "HEARTBEAT", 0.05)
    st = installer.Status(tmp_path / "s.txt", ["a"])
    st.begin(0, "a")
    first = read_status(tmp_path / "s.txt")["beat"][0]
    deadline = time.monotonic() + 5.0          # a busy CI runner can starve the heartbeat thread for a while
    while int(read_status(tmp_path / "s.txt")["beat"][0]) <= int(first) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert int(read_status(tmp_path / "s.txt")["beat"][0]) > int(first)      # alive while a step is silent
    st.finish()
    done = read_status(tmp_path / "s.txt")["beat"][0]
    time.sleep(0.2)
    assert read_status(tmp_path / "s.txt")["beat"][0] == done                # and quiet once finished


def test_remove_tree_deletes_read_only_files(tmp_path):
    import os
    import stat

    pack = tmp_path / "data" / "hermes" / ".git" / "objects" / "pack"
    pack.mkdir(parents=True)
    f = pack / "pack-1.pack"
    f.write_bytes(b"x")
    os.chmod(f, stat.S_IREAD)
    installer.remove_tree(tmp_path / "data")
    assert not (tmp_path / "data").exists()


def test_configure_keeps_an_existing_setup(home):
    from dictator.core.config import ConfigStore
    from dictator.core.paths import Paths

    ConfigStore(Paths.default().ensure()).set(provider="anthropic", model="claude-sonnet-5-5", providerConfigured=True,
                                              language="ru", runMode="docker", keepAwake=True)
    installer.main(["configure", "--language", "uz", "--mode", "native", "--provider", "chatgpt",
                    "--keep-awake", "off", "--whisper", "small", "--dictation", "on"])
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert (cfg["provider"], cfg["model"], cfg["providerConfigured"]) == ("anthropic", "claude-sonnet-5-5", True)
    assert (cfg["language"], cfg["runMode"], cfg["keepAwake"]) == ("ru", "docker", True)
    assert json.loads((home / "state" / "dictation.json").read_text(encoding="utf-8"))["whisperModel"] == "small"


def test_configure_fills_in_a_provider_that_is_not_set_up_yet(home):
    from dictator.core.config import ConfigStore
    from dictator.core.paths import Paths

    ConfigStore(Paths.default().ensure()).set(language="en")
    installer.main(["configure", "--provider", "ollama", "--model", "qwen3:8b"])
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    assert cfg["provider"] == "ollama" and cfg["providerConfigured"] is True and cfg["language"] == "en"


def _pascal_block(source: str, header: str) -> str:
    """The text of one Pascal function/procedure of dictator.iss, from its header to its closing `end;`."""
    start = source.index(header)
    return source[start:source.index("\nend;", start)]


def test_setup_never_runs_anything_from_the_users_writable_folder():
    r"""{app}\setup-logs\user is writable by every user of the PC; the per-user step runs as the person installing.
    Run from that folder, `python -m` imported a planted dictator\cli\installer.py and cmd ran a planted chcp.bat."""
    iss = (Path(__file__).resolve().parents[1] / "installer" / "dictator.iss").read_text("utf-8")
    assert r'Name: "{app}\setup-logs\user"; Permissions: users-modify' in iss      # what this test is about
    run_step = _pascal_block(iss, "function RunStep(")
    as_user = run_step[run_step.index("if AsUser then begin"):run_step.index("end else begin")]
    # the step's working folder is the app folder (only Setup writes there), chcp is called by its full path
    assert "ExecAsOriginalUser(ExpandConstant('{cmd}'), '/D /S /C \"' + ChcpUtf8 + ' & ' + Text + '\"',\n" \
           "      ExpandConstant('{app}'), SW_HIDE, ewNoWait, ResultCode);" in as_user
    chcp = _pascal_block(iss, "function ChcpUtf8")
    assert r"Q(ExpandConstant('{sys}\chcp.com')) + ' 65001 >nul'" in chcp
    assert "'chcp 65001" not in iss and '"chcp 65001' not in iss
    # Python never puts its working folder in front of sys.path
    user_steps = _pascal_block(iss, "procedure RunUserSteps")
    assert "python.exe')) + ' -P -m dictator.cli.installer'" in user_steps
    assert "Params := '-P -m dictator.cli.installer';" in _pascal_block(iss, "procedure CurUninstallStepChanged")
    assert iss.count("-m dictator.cli.installer") == iss.count("-P -m dictator.cli.installer")
    # elevated Setup only reads in that folder: fresh file names there, no delete a planted junction could redirect
    assert "DeleteFile(Status)" not in user_steps and "UserRunTag" in user_steps
    assert "if not AsUser then DeleteFile(ExitFile);" in run_step
    assert r"Result := UserWorkDir + '\step' + IntToStr(StepCounter) + '-' + UserRunTag + Ext" in iss
    # and no process gets that folder as its working folder
    for line in iss.splitlines():
        if "Exec" in line and "(" in line:
            assert "UserWorkDir" not in line, line
