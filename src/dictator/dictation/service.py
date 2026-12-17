"""DictationService: the public API the UI uses, and the wiring of hook → gesture → session driver →
microphone / Whisper / paste / tones / HUD.

    service = DictationService(harness)          # or DictationService(state_dir=..., cache_dir=...)
    service.attach_hud(DictationHUD())           # on the Qt main thread
    service.start(); service.status; service.update_settings(mode="tap"); service.stop()
"""
from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from ..contracts import NativeError
from . import clock, engine_bench, l10n
from . import settings as settings_mod
from .audio_core import Levels, wav_bytes
from .cleanup import Cleaner
from .driver import BufferedRecognizer, DriverDeps, Recognizer, SessionDriver
from .engine_plan import EnginePlan, Result, TranscriptUpdate, failed, failure, localized_reason, success
from .gesture import FINISH, START, Gesture, Input
from .indicator import IndicatorModel
from .session import SessionMachine, SessionOptions, SessionOutcome
from .settings import DictationSettings, SettingsDelta
from .shortcut import MODIFIER_KEYS, flags_for_keys
from .text import shown_text
from .whisper_engine import WhisperConfig, WhisperTranscriber, WhisperWorker, default_download_root
from .whisper_native import FALLBACK_CODES, NativeTranscriber, NativeWhisper

PREVIEW_WINDOW = 20 * 16_000            # previews re-transcribe at most the last 20 s
SURVEYED = 3                            # DictationLanguageCandidates.surveyed


@dataclass
class DictationStatus:
    state: str = "off"     # off | ready | listening | transcribing | needsMicrophone | needsEngine | hookFailed | elevated
    line: str = ""
    detail: str = ""
    engine: str = ""
    model: str = ""
    device: str = ""
    languages: list[str] = field(default_factory=list)
    last_text: str = ""
    last_outcome: str = ""


def candidate_languages(settings: DictationSettings, keyboard: list[str] | None = None) -> list[str]:
    """[explicit locale] or [last detected] + UI language + keyboard-layout languages (up to 3), then the extra
    Whisper languages. ISO 639-1 codes."""
    def code(tag: str | None) -> str:
        return (tag or "").replace("_", "-").split("-")[0].lower()
    if settings.locale:
        out = [code(settings.locale)]
    else:
        out = []
        for tag in [settings.last_detected_language, l10n.current(), *(keyboard if keyboard is not None else
                                                                        keyboard_languages())]:
            c = code(tag)
            if c and c not in out:
                out.append(c)
        out = out[:SURVEYED]
    for extra in settings.whisper_languages:
        c = code(extra)
        if c and c not in out:
            out.append(c)
    return out


def keyboard_languages() -> list[str]:
    if sys.platform != "win32":
        return []
    import locale as pylocale
    user32 = ctypes.windll.user32
    count = user32.GetKeyboardLayoutList(0, None)
    layouts = (ctypes.c_void_p * max(count, 1))()
    user32.GetKeyboardLayoutList(count, layouts)
    out = []
    for handle in layouts[:count]:
        langid = (handle or 0) & 0xFFFF
        name = pylocale.windows_locale.get(langid, "")
        if name and name.split("_")[0] not in out:
            out.append(name.split("_")[0])
    return out


class _ExecutionState:
    """Keep the PC awake while recording (the macOS "activity" against App Nap)."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self) -> None:
        self.active: set[int] = set()

    def set(self, id: int, on: bool) -> None:
        if on:
            self.active.add(id)
        else:
            self.active.discard(id)
        if sys.platform == "win32":
            flags = self.ES_CONTINUOUS | (self.ES_SYSTEM_REQUIRED if self.active else 0)
            ctypes.windll.kernel32.SetThreadExecutionState(flags)


class DictationService:
    def __init__(self, harness: Any = None, *, state_dir: Path | None = None, cache_dir: Path | None = None,
                 log: Callable[[str], None] | None = None, llm: Any = None):
        self.harness = harness
        if harness is not None:
            state_dir = state_dir or harness.paths.state
            cache_dir = cache_dir or harness.paths.cache
            if getattr(harness.config, "language", None) is not None:
                l10n.set_language(harness.config.language)
        self.state_dir = Path(state_dir or Path.home() / ".dictator-dictation")
        self.cache_dir = Path(cache_dir or self.state_dir.parent / "cache")
        self.settings_path = self.state_dir / "dictation.json"
        self._log = log
        self._llm = llm
        self._settings = settings_mod.load(self.settings_path)
        self._settings_lock = threading.Lock()
        self.status = DictationStatus()
        self._status_listeners: list[Callable[[DictationStatus], None]] = []
        self.hud: Any = None
        self.model = IndicatorModel()
        self.worker = WhisperWorker(self._whisper_config(), log=self.log)
        self.worker.on_status(lambda _s: self._refresh_plan())
        # Whisper in the native helper (engine choice "native"); faster-whisper stands in whenever it cannot run
        self.native_whisper = NativeWhisper(self._native_helper, self.cache_dir,
                                            lambda: (self._settings.whisper_model, self._settings.whisper_device),
                                            log=self.log, warm=lambda: self._started and self._native_chosen(),
                                            on_change=self._refresh_plan)
        self.transcriber = NativeTranscriber(self.native_whisper,
                                             WhisperTranscriber(self.worker, lambda: candidate_languages(self.settings)),
                                             active=self._native_chosen,
                                             default_languages=lambda: candidate_languages(self.settings), log=self.log)
        self.cleaner = Cleaner(None, self.log)
        # What `automatic` picks on this PC: the stored native-vs-faster-whisper benchmark (engine_bench.py)
        self._measurements = engine_bench.load(self.state_dir / engine_bench.RECORD_FILE)
        self._machine: str | None = None
        self._started = False
        # faster-whisper was not started because the native engine was chosen; _refresh_plan starts it when needed
        self._worker_deferred = False
        self._hook: Any = None
        self._mutex: int | None = None
        self._focus: Any = None
        self._paster: Any = None
        self._mic: Any = None
        self._audio: Any = None
        self._player: Any = None
        self._silencer: Any = None
        self.driver: SessionDriver | None = None
        self.gesture: Gesture | None = None
        self._commands: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self._controller: threading.Thread | None = None
        self._stop_controller = threading.Event()
        self._languages: list[str] = []
        self._detected: dict[int, str] = {}
        self._press_probe: Future | None = None      # the latest press snapshot (Paster.snapshot on its thread)
        self._awake = _ExecutionState()
        self._elevated_warned: int = 0
        self._recorder: Callable[[Any], None] | None = None

    # ------------------------------------------------------------------ public API
    @property
    def settings(self) -> DictationSettings:
        return self._settings

    def update_settings(self, **changes: Any) -> DictationSettings:
        with self._settings_lock:
            old = self._settings
            new = old.updated(**changes)
            self._settings = new
            settings_mod.save(self.settings_path, new)
        self._apply_delta(old, new, SettingsDelta.between(old, new))
        return new

    def on_status(self, fn: Callable[[DictationStatus], None]) -> Callable[[], None]:
        self._status_listeners.append(fn)
        return lambda: self._status_listeners.remove(fn) if fn in self._status_listeners else None

    def attach_hud(self, hud: Any) -> None:
        self.hud = hud
        if hud is not None:
            hud.configure(self._settings.hud_position, self._settings.processing_look)

    def start(self) -> None:
        """Start dictation: model worker, microphone policy, keyboard hook. Safe to call twice."""
        if self._started:
            return
        self._started = True
        self.reload_benchmark(refresh=False)
        s = self._settings
        if self._silencer is None:
            from .silencer import Silencer
            self._silencer = Silencer(self.state_dir / "dictation-silenced.json", self.log)
            self._silencer.recover()
        if self._native_chosen():
            self.native_whisper.prepare()   # its GPU, download (verified) what is missing, load it warm
        if not self._native_chosen() or not (self.native_whisper.usable() or self.native_whisper.pending()):
            self.worker.start()
        else:
            self._worker_deferred = True    # with the native engine chosen, faster-whisper starts when it is needed
        self._build_driver()
        if sys.platform == "win32":
            self._start_windows()
        if not s.microphone_only_while_dictating:
            self._open_mic_warm()
        self._refresh_plan()
        self._set_status()

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        self._stop_controller.set()
        self._commands.put(None)
        if self._controller is not None:
            self._controller.join(2)
            self._controller = None
        if self._hook is not None:
            self._hook.stop()
            self._hook = None
        if self._mutex:
            from .win import api
            api.CloseHandle(self._mutex)
            self._mutex = None
        if self._mic is not None:
            self._mic.close()
        if self._audio is not None:
            self._audio.close()
            self._audio = self._mic = None
        if self._player is not None:
            self._player.close()
        if self._silencer is not None:
            self._silencer.restore()
        if self.driver is not None:
            self.driver.close()
            self.driver = None
        if self._paster is not None:
            self._paster.close()
            self._paster = None
        self._worker_deferred = False
        self.worker.stop()
        self._awake.active.clear()
        self._awake.set(0, False)
        self._set_status()

    def start_dictation(self) -> None:
        """Menu "Start dictation": intentional at once; the next shortcut press finishes it."""
        self._command(lambda: (self.gesture.lock() if self.gesture else None,
                               self._send(("menuStart", clock.now()))))

    def stop_dictation(self) -> None:
        self._command(lambda: (self.gesture.stop_recording() if self.gesture else None,
                               self._send(("menuStop", clock.now()))))

    def cancel_dictation(self) -> None:
        self._command(lambda: (self.gesture.stop_recording() if self.gesture else None,
                               self._send(("menuCancel", clock.now()))))

    def paste_last(self) -> None:
        """Menu "Paste last dictation" (standalone: no continuation joining)."""
        if self._paster is not None and self._paster.last_text:
            self._paster.insert(self._paster.last_text, lambda _o, _at: None, standalone=True)

    def check_microphone(self, seconds: float = 1.0):
        from .onboarding import check_microphone
        return check_microphone(seconds, self._settings.microphone)

    def press(self, down: bool) -> None:
        """Inject the shortcut's press/release into the gesture machine (control/test API `press`)."""
        def job() -> None:
            if self.gesture is None:
                return
            b = self.gesture.binding
            at = clock.now()
            if b.key_code is None:
                flags = _flags_for_binding(b) if down else 0
                self._feed(Input.flags_(flags), at)
            else:
                self._feed(Input.key(b.key_code, down, _flags_for_binding(b)), at)
        self._command(job)

    def record_shortcut(self, callback: Callable[[Any], None] | None) -> None:
        """Route raw keyboard events to the settings UI's shortcut recorder (None stops). Everything passes."""
        self._recorder = callback
        if self._hook is not None:
            self._hook.recorder = callback
            self._hook.policy.passthrough = callback is not None

    def log(self, message: str) -> None:
        if self.harness is not None:
            self.harness.log("dictation", message)
        elif self._log is not None:
            self._log(message)

    # ------------------------------------------------------------------ wiring
    def _whisper_config(self) -> WhisperConfig:
        s = self._settings
        return WhisperConfig(model=s.whisper_model, device=s.whisper_device,
                             download_root=default_download_root(self.cache_dir))

    def _native_helper(self) -> Any:
        return self.harness.components.get("native") if self.harness is not None else None

    def _native_chosen(self) -> bool:
        """The native engine is the one to use: chosen, or `automatic` and the benchmark prefers it here."""
        engine = self._settings.engine
        return engine == "native" or (engine == "automatic" and self._native_preferred())

    def _native_preferred(self) -> bool:
        s = self._settings
        if not self._measurements:
            return False
        if self._machine is None:
            self._machine = engine_bench.machine_id()
        from .. import __version__
        return engine_bench.native_preferred(self._measurements, whisper_model=s.whisper_model,
                                             whisper_device=s.whisper_device, machine=self._machine,
                                             version=__version__)

    def reload_benchmark(self, refresh: bool = True) -> None:
        """Reads the stored benchmark again (after scripts/bench_whisper.py --store, or a Settings action)."""
        self._measurements = engine_bench.load(self.state_dir / engine_bench.RECORD_FILE)
        if self._measurements and self._machine is None:
            self._machine = engine_bench.machine_id()     # here, not later on the native-events thread
        if refresh:
            if self._started and self._native_chosen():
                self.native_whisper.prepare()
            self._refresh_plan()

    def _llm_client(self) -> Any:
        if self._llm is not None:
            return self._llm
        if self.harness is not None:
            return self.harness.components.get("llm")
        return None

    def _external_transcribers(self) -> list[Any]:
        if self.harness is None:
            return []
        return [t for t in self.harness.transcribers if t is not self.transcriber
                and getattr(t, "name", "") != WhisperTranscriber.name]

    def _build_driver(self) -> None:
        s = self._settings
        options = SessionOptions.from_settings(s)
        deps = DriverDeps(
            make_recognizer=self._make_recognizer,
            insert=self._insert,
            open_microphone=self._open_mic,
            close_microphone=self._close_mic,
            tone=self._tone,
            retract_start_tone=lambda: self._player.retract("start") if self._player else None,
            indicator=self._indicator,
            snapshot_target=self._snapshot,
            unavailable=lambda reason: self._notice(localized_reason(reason)),
            release_gesture=lambda: self._command(lambda: self.gesture.stop_recording() if self.gesture else None),
            report=self._report,
            transcript=self._transcript,
            activity=self._awake.set,
            log=self.log,
            preview=self._preview,
            detected_language=lambda id, lang: self._detected.__setitem__(id, lang),
            preview_window=PREVIEW_WINDOW,
            recorder=self._audio_backend().recorder,
        )
        self.driver = SessionDriver(SessionMachine(options, EnginePlan()), deps)

    def _start_windows(self) -> None:
        from .hook_native import make_keyboard_hook
        from .paste import Paster, WindowsPastePlatform
        from .player import TonePlayer
        from .win.focus import FocusProbe
        from .win.hook import single_instance
        self._player = self._player or TonePlayer(self.log)
        self._player.volume = self._settings.sound_volume
        self._focus = FocusProbe(
            log=self.log, native=lambda: self.harness.components.get("native") if self.harness is not None else None)
        self._commands = queue.SimpleQueue()
        self._stop_controller.clear()
        helper = self.harness.components.get("native") if self.harness is not None else None
        # The native helper's hook when its `hook` switch is not off (falls back to the Python hook by itself)
        hook = make_keyboard_hook(helper, self._commands.put, self.log)
        assert self.driver is not None
        scheduler = self.driver.deps.schedule
        assert scheduler is not None
        if helper is not None:      # asks helper.use("paste") per operation; the Python code is the fallback
            from .paste_native import NativePastePlatform
            platform: WindowsPastePlatform = NativePastePlatform(self._focus, lambda: hook.input_revision, scheduler,
                                                                 helper, self.log)
        else:
            platform = WindowsPastePlatform(self._focus, lambda: hook.input_revision, scheduler)
        self._paster = Paster(platform, self._paste_options, self.log, self._notice)
        self.gesture = Gesture(self._settings.gesture_configuration, trigger_held=self._trigger_held(),
                               physical=_physical_keyboard())
        self._mutex = single_instance()
        if self._settings.enabled:
            if self._mutex is None:
                self._set_status("hookFailed", detail="another Dictator is already listening for the shortcut")
            else:
                try:
                    hook.start()
                    self._hook = hook
                    self._update_policy()
                except RuntimeError as e:
                    self.log(f"dictation keyboard hook failed: {e}")
                    self._set_status("hookFailed", detail=str(e))
        self._controller = threading.Thread(target=self._control_loop, name="dictation-controller", daemon=True)
        self._controller.start()

    def _trigger_held(self) -> bool:
        if sys.platform != "win32":
            return False
        from .win import api
        b = self._settings.shortcut
        held = flags_for_keys({vk for vk in MODIFIER_KEYS if api.key_down(vk)})
        return not b.modifiers.is_empty and b.required_modifiers_down(held)

    def _paste_options(self):
        from .paste import PasteOptions
        s = self._settings
        return PasteOptions(copy_only=s.copy_only, restore_clipboard=s.restore_clipboard, app_rules=s.app_rules)

    # ------------------------------------------------------------------ controller (gesture) thread
    def _command(self, fn: Callable[[], Any]) -> None:
        if self._controller is not None and self._controller.is_alive():
            self._commands.put(fn)
        else:
            fn()

    def _send(self, event: tuple) -> None:
        if self.driver is not None:
            self.driver.send(event)

    def _control_loop(self) -> None:
        from .win import api, inject
        while not self._stop_controller.is_set():
            g = self.gesture
            timeout = 0.25
            if g is not None:
                if g.chord_break_deadline is not None:
                    timeout = max(0.0, min(timeout, (g.chord_break_deadline - clock.now()) / 1e9))
                if g.needs_stale_key_poll or (self._hook is not None and self._hook.modifier_flags()):
                    timeout = min(timeout, Gesture.STALE_POLL_INTERVAL / 1e9)
            try:
                item = self._commands.get(timeout=timeout)
            except queue.Empty:
                item = None
            if self._stop_controller.is_set():
                return
            try:
                if callable(item):
                    item()
                elif item is not None:
                    self._raw(item)
                self._periodic(api, inject)
            except Exception as e:  # noqa: BLE001 - never let a bug kill the shortcut
                self.log(f"dictation controller error: {type(e).__name__}: {e}")

    def _raw(self, raw: Any) -> None:
        if raw.kind == "foreground":
            self._foreground_changed(raw.code)
            return
        if raw.kind == "flags":
            self._feed(Input.flags_(raw.flags), raw.at)
        elif raw.kind == "key":
            self._feed(Input.key(raw.code, raw.down, raw.flags), raw.at)
        elif raw.kind == "mouse":
            self._feed(Input.mouse(), raw.at)
        elif raw.kind == "tapDisabled":
            self.log(f"dictation shortcut reset ({raw.detail})")
            self._feed(Input.tap_disabled(), raw.at)

    def _feed(self, inp: Input, at: int) -> None:
        g = self.gesture
        if g is None:
            return
        action = g.process(inp, at)
        if action is not None:
            if action == START and g.binding.masks_start_or_menu and sys.platform == "win32":
                # Windows extension of the chord breaker: mask Start / the menu bar at once, so even a quick
                # double-tap of Ctrl+Win never opens Start.
                from .win import inject
                try:
                    inject.chord_breaker()
                except OSError as e:
                    self.log(f"dictation chord breaker failed: {e}")
            self._send(("gesture", action, at))
        self._update_policy()

    def _periodic(self, api: Any, inject: Any) -> None:
        g = self.gesture
        if g is None:
            return
        now = clock.now()
        if g.take_chord_break(now):
            physical = flags_for_keys({vk for vk in MODIFIER_KEYS if api.key_down(vk)})
            if g.chord_break_applies(physical):
                try:
                    inject.chord_breaker()
                except OSError as e:
                    self.log(f"dictation chord breaker failed: {e}")
        if self._hook is not None:
            fixed = self._hook.drop_stale_modifiers(api.key_down)
            if fixed is not None:
                self._feed(Input.flags_(fixed), now)
        if g.needs_stale_key_poll:
            g.recover_stale_keys(clock.now, lambda: flags_for_keys({vk for vk in MODIFIER_KEYS if api.key_down(vk)}),
                                 api.key_down)
            self._update_policy()

    def _update_policy(self) -> None:
        hook, g = self._hook, self.gesture
        if hook is None or g is None:
            return
        hook.policy.binding = g.binding
        hook.policy.cancel = g.configuration.cancel
        hook.policy.cancel_active = g.configuration.mode == "tap" and g.is_recording

    def _foreground_changed(self, hwnd: int) -> None:
        if not hwnd or sys.platform != "win32":
            return
        from .win import api
        pid, _tid = api.window_pid(hwnd)
        elevated = api.process_elevated(pid) and not api.self_elevated()
        if elevated:
            if self._elevated_warned != hwnd:
                self._elevated_warned = hwnd
                self._notice(l10n.tr("status.elevated"))
            self._set_status("elevated")
        elif self.status.state == "elevated":
            self._elevated_warned = 0
            self._set_status()

    # ------------------------------------------------------------------ session deps
    def _make_recognizer(self, kind: str, id: int) -> Recognizer | None:
        languages = list(self._languages)
        if kind == "native":
            def run_native(clip: np.ndarray) -> Future[Result]:
                out: Future = Future()

                def job() -> None:
                    wanted = recognizer.detected_language and [recognizer.detected_language] or languages
                    try:
                        if not self.native_whisper.usable(resolve=True):
                            raise NativeError("unavailable", self.native_whisper.reason() or "")
                        reply = self.native_whisper.transcribe(clip, wanted)
                    except NativeError as e:
                        if e.code not in FALLBACK_CODES:
                            out.set_result(failure(failed(e.message or e.code)))
                            return
                        self.log(f"dictation native whisper unavailable ({e.code}); using faster-whisper")
                        inner = run(clip)               # the faster-whisper path below, same recognizer
                        inner.add_done_callback(lambda f: out.set_result(f.result()))
                        return
                    except Exception as e:  # noqa: BLE001 - e.g. "The dictation is too long."
                        out.set_result(failure(failed(str(e))))
                        return
                    recognizer.detected_language = reply.get("language") or None
                    self._clean_then(reply.get("text", ""), out)
                threading.Thread(target=job, name="dictation-native-whisper", daemon=True).start()
                return out
        if kind in ("whisper", "native"):
            if kind == "whisper" and not self.worker.usable and self.worker.status.state != "stopped":
                return None

            def run(clip: np.ndarray) -> Future[Result]:
                out: Future = Future()
                try:
                    inner = self.worker.submit(audio=clip, languages=recognizer.detected_language and
                                               [recognizer.detected_language] or languages)
                except Exception as e:  # noqa: BLE001
                    out.set_result(failure(failed(str(e))))
                    return out

                def done(f: Future) -> None:
                    try:
                        reply = f.result()
                    except Exception as e:  # noqa: BLE001
                        out.set_result(failure(failed(str(e))))
                        return
                    if reply.get("error"):
                        out.set_result(failure(failed(reply["error"])))
                        return
                    recognizer.detected_language = reply.get("language") or None
                    text = reply.get("text", "")
                    self._clean_then(text, out)
                inner.add_done_callback(done)
                return out
            recognizer = BufferedRecognizer(kind, run_native if kind == "native" else run)
            return recognizer
        if kind == "external":
            transcribers = self._external_transcribers()
            if not transcribers or self.harness is None:
                return None

            def run_external(clip: np.ndarray) -> Future[Result]:
                async def go() -> Result:
                    data = wav_bytes(clip)
                    last = ""
                    for t in transcribers:
                        try:
                            transcript = await t.transcribe(data, languages)
                            return success(transcript.text)
                        except Exception as e:  # noqa: BLE001 - try the next one
                            last = f"{getattr(t, 'name', 'transcriber')}: {e}"
                    return failure(failed(last or EnginePlan.EXTERNAL_UNAVAILABLE))
                return self.harness.submit(go())
            return BufferedRecognizer("external", run_external)
        return None

    def _clean_then(self, text: str, out: Future) -> None:
        s = self._settings
        llm = self._llm_client()
        if not s.clean_up or llm is None or not text.strip() or self.harness is None or not self._press_known_safe():
            out.set_result(success(text))
            return
        self.cleaner.llm = llm
        future = self.harness.submit(self.cleaner.clean(text))
        future.add_done_callback(lambda f: out.set_result(success(f.result() if not f.exception() else text)))

    def _preview(self, id: int, samples: np.ndarray) -> Future[TranscriptUpdate] | None:
        if not self._settings.live_preview:
            return None
        languages = list(self._languages)
        if self.status.engine == "native" and self.native_whisper.usable():
            return self._native_preview(samples, languages)
        if not self.worker.ready:
            return None
        inner = self.worker.submit(audio=samples[-PREVIEW_WINDOW:], languages=languages, preview=True)
        out: Future = Future()

        def done(f: Future) -> None:
            try:
                reply = f.result()
            except Exception:  # noqa: BLE001
                out.set_result(None)
                return
            if reply.get("error"):
                out.set_result(None)
                return
            out.set_result(TranscriptUpdate(volatile=reply.get("text", ""), language=reply.get("language")))
        inner.add_done_callback(done)
        return out

    def _native_preview(self, samples: np.ndarray, languages: list[str]) -> Future[TranscriptUpdate | None]:
        out: Future = Future()

        def job() -> None:
            try:
                reply = self.native_whisper.transcribe(samples[-PREVIEW_WINDOW:], languages, preview=True)
            except Exception:  # noqa: BLE001 - superseded, busy or unavailable: no preview this time
                out.set_result(None)
                return
            out.set_result(TranscriptUpdate(volatile=reply.get("text", ""), language=reply.get("language") or None))
        threading.Thread(target=job, name="dictation-native-preview", daemon=True).start()
        return out

    def _transcript(self, _id: int, update: TranscriptUpdate) -> None:
        if self.hud is not None:
            self.hud.live_text(shown_text(update.committed, update.volatile))

    def _indicator(self, event: tuple) -> None:
        self.model.handle(event, time.monotonic())
        if self.hud is not None:
            self.hud.indicator(event)
        kind = event[0]
        if kind == "started":
            if self._settings.mute_other_audio and self._silencer is not None:
                self._silencer.silence_soon()
            self._set_status("listening")
        elif kind in ("submitted", "discarded", "cancelled", "failed", "jobFailed", "jobCompleted"):
            if self._silencer is not None and not self.model.recording:
                self._silencer.restore()
            self._set_status("transcribing" if self.model.jobs else None)

    def _tone(self, name: str) -> None:
        if self._player is not None:
            self._player.volume = self._settings.sound_volume
            self._player.play(name)

    def _snapshot(self, _id: int) -> None:
        paster = self._paster
        if paster is None:
            return
        self._press_probe = paster._executor.submit(paster.snapshot)

    def _press_known_safe(self) -> bool:
        """Read when the text is about to go to the clean-up model, not when the recognizer was made: the press
        snapshot must have finished and found a readable, non-password field. Unknown counts as unsafe."""
        probe, paster = self._press_probe, self._paster
        if probe is None or paster is None or not probe.done() or probe.cancelled() or probe.exception() is not None:
            return False
        press = paster.press
        return press is not None and press.app is not None and not press.secure and not press.unknown

    def _insert(self, id: int, text: str, done: Callable[[Any, int], None]) -> None:
        if self._paster is None:
            done(_copied_without_paster(text), clock.now())
            return
        self._paster.insert(text, done)

    def _report(self, id: int, outcome: SessionOutcome) -> None:
        kind = outcome.kind if outcome.kind != "inserted" else (outcome.insert.kind if outcome.insert else "inserted")
        lang = self._detected.pop(id, "")
        chars = len(self._paster.last_text) if self._paster and kind in ("pasted", "typed", "copied") else 0
        if kind != "discarded":
            self.log(f"dictation {kind} chars={chars} lang={lang or '-'}"
                     + (f' reason="{outcome.message}"' if outcome.message else ""))
        self.status.last_outcome = kind
        if kind in ("pasted", "typed", "copied") and self._paster is not None:
            self.status.last_text = self._paster.last_text
            if lang and lang != self._settings.last_detected_language:
                with self._settings_lock:
                    self._settings = replace(self._settings, last_detected_language=lang)
                    settings_mod.save(self.settings_path, self._settings)
                self._refresh_plan()
        if outcome.kind == "failed" and outcome.message:
            self._notice(outcome.message)

    def _notice(self, message: str) -> None:
        if self.hud is not None and message:
            self.hud.notice(message)

    # ------------------------------------------------------------------ microphone
    def _on_samples(self, samples: np.ndarray, at: int) -> None:
        if self.driver is not None:
            self.driver.ingest(samples, at)

    def _meter(self, samples: np.ndarray, end: int) -> None:
        if self.hud is not None and samples.size:
            block = samples[-160:]
            self.hud.level(Levels.dbfs(float(np.sqrt(np.mean(block * block)))))

    def _audio_backend(self) -> Any:
        """The microphone and the clip recorder: the native helper's when its `audio` switch allows it and it can open
        the device, else PortAudio and the in-process recorder (audio_native.py chooses at every open)."""
        if self._audio is None:
            from .audio_native import AudioBackend
            helper = self.harness.components.get("native") if self.harness is not None else None
            self._audio = AudioBackend(helper, self._on_samples, lambda reason: self.driver.microphone_failed(reason)
                                       if self.driver else None, self.log)
            self._audio.microphone.meter_callback = self._meter
            self._audio.microphone.level_callback = self._level
        return self._audio

    def _ensure_mic(self) -> Any:
        if self._mic is None:
            self._mic = self._audio_backend().microphone
        return self._mic

    def _level(self, dbfs: float) -> None:
        if self.hud is not None:
            self.hud.level(dbfs)

    def _open_mic(self) -> None:
        s = self._settings
        try:
            self._ensure_mic().open(s.microphone, s.avoid_bluetooth_microphone)
        except OSError:
            from .onboarding import denied_by_privacy
            if denied_by_privacy():
                self._set_status("needsMicrophone")
                self._notice(l10n.tr("onboarding.micDenied"))
            raise

    def _open_mic_warm(self) -> None:
        try:
            self._open_mic()
        except OSError as e:
            self.log(f"dictation warm microphone failed, using a cold one: {e}")

    def _close_mic(self) -> None:
        if self._mic is not None:
            if self._mic.delivers_only_zeros:
                self._set_status("needsMicrophone")
                self._notice(l10n.tr("onboarding.micSilent"))
            self._mic.close()

    # ------------------------------------------------------------------ plan / status / settings
    def _refresh_plan(self) -> None:
        s = self._settings
        self._languages = candidate_languages(s)
        w = self.worker.status
        native = self._native_chosen() and self.native_whisper.usable()
        # With the native engine chosen at start() faster-whisper was not started (only then: a worker stopped by
        # restart() for a model change must not be started here with the old config); submit() starts it on first
        # use, so while dictation runs it still counts, and it is warmed up as soon as it is needed.
        startable = self._started and self._worker_deferred and w.state == "stopped"
        ready = w.state in ("starting", "loading", "ready") or startable
        waiting = self._native_chosen() and self.native_whisper.pending()   # its GPU check: about a second
        if startable and not native and not waiting:
            self._worker_deferred = False
            threading.Thread(target=self._start_deferred_worker, name="dictation-whisper-start", daemon=True).start()
        reason = None
        if w.state == "failed":
            reason = w.error or EnginePlan.WHISPER_UNAVAILABLE
        plan = EnginePlan.choose(s.engine, whisper_ready=ready, whisper_reason=reason,
                                 external=bool(self._external_transcribers()), languages=tuple(self._languages),
                                 native_ready=native, prefer_native=s.engine == "automatic" and native)
        if self.driver is not None:
            self.driver.set_plan(plan)
        self.status.engine = plan.primary or ""
        self.status.model, self.status.device = w.model, w.device
        if plan.primary == "native" and (model := self.native_whisper.model()) is not None:
            device = self.native_whisper.loaded_device or ("gpu" if self.native_whisper.gpu() else "cpu")
            self.status.model, self.status.device = model.name, f"{device} (native)"
        self.status.languages = list(self._languages)
        self._set_status()

    def _start_deferred_worker(self) -> None:
        try:
            self.worker.start()
        except Exception as e:  # noqa: BLE001 - e.g. the process could not be spawned: the next refresh tries again
            self._worker_deferred = True
            self.log(f"dictation: faster-whisper did not start ({type(e).__name__})")

    def _apply_delta(self, old: DictationSettings, new: DictationSettings, delta: SettingsDelta) -> None:
        if delta.gesture:
            if new.enabled and not old.enabled and self._started and sys.platform == "win32" and self._hook is None:
                self.stop()
                self.start()
            elif not new.enabled and self._hook is not None:
                self._hook.stop()
                self._hook = None
            if self.gesture is not None:
                self._command(lambda: (self.gesture.apply(new.gesture_configuration), self._update_policy()))
        if delta.engine:
            if (old.whisper_model, old.whisper_device) != (new.whisper_model, new.whisper_device):
                if self.worker.status.state != "stopped" or (self._started and not self._native_chosen()):
                    self._worker_deferred = False
                    self.worker.restart(self._whisper_config())
                else:
                    self.worker.config = self._whisper_config()
            if self._started and self._native_chosen():
                if not self.native_whisper.usable() and self.worker.status.state == "stopped":
                    self._worker_deferred = False
                    self.worker.start()
                self.native_whisper.prepare()
            self._refresh_plan()
        if delta.session and self.driver is not None:
            self.driver.send(("options", SessionOptions.from_settings(new)))
        if delta.microphone and self._started:
            if self._mic is not None:
                self._mic.close()
            if not new.microphone_only_while_dictating:
                self._open_mic_warm()
        if (delta.hud or delta.hud_hidden) and self.hud is not None:
            self.hud.configure(new.hud_position, new.processing_look)
        self._set_status()

    def _set_status(self, state: str | None = None, detail: str = "") -> None:
        s = self._settings
        if state is None:
            if not self._started or not s.enabled:
                state = "off"
            elif self.status.state in ("hookFailed", "needsMicrophone") and self._hook is None:
                state = self.status.state
            elif self.worker.status.state == "failed" and not self._external_transcribers():
                state = "needsEngine"
            elif self.model.recording:
                state = "listening"
            elif self.model.jobs:
                state = "transcribing"
            else:
                state = "ready"
        self.status.state = state
        self.status.detail = detail or (self.worker.status.error if state == "needsEngine" else "")
        self.status.line = status_line(state, s, self.worker.status.state)
        for fn in list(self._status_listeners):
            try:
                fn(self.status)
            except Exception as e:  # noqa: BLE001 - a broken UI listener must not break dictation
                self.log(f"dictation status listener failed: {e}")


def status_line(state: str, s: DictationSettings, worker_state: str = "ready") -> str:
    if state == "ready":
        if worker_state in ("starting", "loading"):
            return l10n.tr("status.loadingModel")
        verb = {"hold": "verb.hold", "tap": "verb.tap", "doubleTap": "verb.doubleTap"}.get(s.effective_mode, "verb.hold")
        return l10n.tr("status.ready", binding=s.shortcut.display, verb=l10n.tr(verb))
    key = {"off": "status.off", "listening": "status.listening", "transcribing": "hud.transcribing",
           "needsMicrophone": "status.needsMicrophone", "needsEngine": "status.needsEngine",
           "hookFailed": "status.hookFailed", "elevated": "status.elevated"}.get(state, "status.off")
    return l10n.tr(key)


def _flags_for_binding(binding: Any) -> int:
    from .shortcut import VK, Flags
    m = binding.modifiers
    keys = set()
    for side, left, right in ((m.control, VK.LCONTROL, VK.RCONTROL), (m.alt, VK.LMENU, VK.RMENU),
                              (m.shift, VK.LSHIFT, VK.RSHIFT), (m.win, VK.LWIN, VK.RWIN)):
        if side in ("left", "either"):
            keys.add(left)
        elif side == "right":
            keys.add(right)
        elif side == "both":
            keys |= {left, right}
    del Flags
    return flags_for_keys(keys)


def _physical_keyboard():
    from .gesture import PhysicalKeyboard
    if sys.platform != "win32":
        return PhysicalKeyboard()
    from .win import api
    return PhysicalKeyboard(flags=lambda: flags_for_keys({vk for vk in MODIFIER_KEYS if api.key_down(vk)}),
                            key_down=api.key_down)


def _copied_without_paster(_text: str):
    from .session import InsertOutcome
    return InsertOutcome("failed", l10n.tr("paste.failed"))


__all__ = ["FINISH", "START", "DictationService", "DictationStatus", "candidate_languages", "status_line"]
