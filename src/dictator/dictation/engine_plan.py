"""Engine kinds, recognition results, engine plan and fallback policy (port of DictationRecognizer.swift).

Windows engine kinds:
- "whisper": faster-whisper on the host (the primary engine; plays the role of the Apple engines upstream,
  i.e. it may fall back once to an external engine).
- "external": any other `contracts.Transcriber` registered in `harness.transcribers` (e.g. Whisper in the
  agent container, a cloud engine). No further fallback, like Whisper-in-VM upstream.
- "native": Whisper (whisper.cpp) in the native helper, dictator-native.exe (whisper_native.py). Its recognizer
  falls back to faster-whisper by itself for any transcription the helper cannot do, so the plan treats it like
  "whisper". Chosen explicitly, or by "automatic" when the benchmark stored for this PC and these settings shows it
  at least as accurate and faster (`prefer_native`, engine_bench.py) and it can run now; else "automatic" is
  faster-whisper, as before.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import l10n
from .text import clean

ENGINE_KINDS = ("whisper", "external", "native")
ENGINE_CHOICES = ("automatic", "whisper", "external", "native")
LOCAL_KINDS = ("whisper", "native")       # Whisper on this PC: may fall back once to "external"


def is_live(kind: str) -> bool:
    """Engines that stream partial transcripts while recording. Whisper re-transcribes previews instead."""
    return False


@dataclass(eq=True)
class RecognitionError(Exception):
    kind: str                     # noSpeech | unavailable | timedOut | failed | truncated
    detail: str = ""

    @property
    def message(self) -> str:
        if self.kind == "noSpeech":
            return l10n.tr("error.noSpeech", "en")
        if self.kind == "timedOut":
            return l10n.tr("error.timeout", "en")
        return self.detail

    @property
    def localized_message(self) -> str:
        if self.kind == "noSpeech":
            return l10n.tr("error.noSpeech")
        if self.kind == "timedOut":
            return l10n.tr("error.timeout")
        return localized_reason(self.detail)


NO_SPEECH = RecognitionError("noSpeech")
TIMED_OUT = RecognitionError("timedOut")


def failed(reason: str) -> RecognitionError:
    return RecognitionError("failed", reason)


def unavailable(reason: str) -> RecognitionError:
    return RecognitionError("unavailable", reason)


_REASON_KEYS = {
    "The Whisper speech model isn't available.": "error.whisperUnavailable",
    "No backup speech service is available.": "error.externalUnavailable",
    "This PC can't transcribe your language.": "error.noEngine",
    "The speech model is still loading.": "error.modelLoading",
    "The microphone stopped.": "error.microphoneStopped",
    "The microphone isn't available.": "error.microphoneUnavailable",
    "The microphone stopped working. Check that it's connected, then try again.": "error.microphoneFailed",
    "The dictation is too long.": "error.tooLong",
    "Transcribing took too long.": "error.timeout",
    "Dictator didn't hear any words.": "error.noSpeech",
}


def localized_reason(reason: str) -> str:
    key = _REASON_KEYS.get(reason)
    return l10n.tr(key) if key else reason


@dataclass(frozen=True)
class Result:
    """Result<String, DictationRecognitionError>."""
    text: str | None = None
    error: RecognitionError | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


def success(text: str) -> Result:
    return Result(text=text)


def failure(error: RecognitionError) -> Result:
    return Result(error=error)


@dataclass(frozen=True)
class TranscriptUpdate:
    committed: str = ""
    volatile: str = ""
    confidence: float | None = None
    language: str | None = None
    decided: bool = True


@dataclass(frozen=True)
class EnginePlan:
    choice: str = "automatic"
    primary: str | None = None
    fallback: str | None = None
    unavailable_reason: str | None = None
    languages: tuple[str, ...] = field(default_factory=tuple)

    WHISPER_UNAVAILABLE = "The Whisper speech model isn't available."
    EXTERNAL_UNAVAILABLE = "No backup speech service is available."
    NO_ENGINE = "This PC can't transcribe your language."

    @staticmethod
    def choose(choice: str, *, whisper_ready: bool, whisper_reason: str | None = None,
               external: bool = False, languages: tuple[str, ...] = (), native_ready: bool = False,
               prefer_native: bool = False) -> EnginePlan:
        if choice == "native":
            # Ready when the helper can run it or faster-whisper can stand in for it.
            if native_ready or whisper_ready:
                return EnginePlan(choice, "native", languages=languages)
            return EnginePlan(choice, unavailable_reason=whisper_reason or EnginePlan.WHISPER_UNAVAILABLE)
        if choice == "whisper":
            if whisper_ready:
                return EnginePlan(choice, "whisper", languages=languages)
            return EnginePlan(choice, unavailable_reason=whisper_reason or EnginePlan.WHISPER_UNAVAILABLE)
        if choice == "external":
            if external:
                return EnginePlan(choice, "external", languages=languages)
            return EnginePlan(choice, unavailable_reason=EnginePlan.EXTERNAL_UNAVAILABLE)
        if prefer_native and native_ready:
            return EnginePlan("automatic", "native", "external" if external else None, languages=languages)
        if whisper_ready:
            return EnginePlan("automatic", "whisper", "external" if external else None, languages=languages)
        if external:
            return EnginePlan("automatic", "external", languages=languages)
        return EnginePlan("automatic", unavailable_reason=whisper_reason or EnginePlan.NO_ENGINE)


@dataclass(frozen=True)
class FallbackDecision:
    kind: str                     # accept | discard | retry | fail
    text: str = ""
    engine: str = ""
    error: RecognitionError | None = None


DISCARD = FallbackDecision("discard")


class Fallback:
    RETRY_LEVEL = -40.0
    RETRY_VOICED_SECONDS = 0.5

    @staticmethod
    def decide(engine: str, result: Result, loudest_dbfs: float, plan: EnginePlan, retried: bool,
               voiced_seconds: float | None = None) -> FallbackDecision:
        backup = Fallback.backup(engine, plan, retried)
        if result.ok:
            cleaned = clean(result.text or "")
            if cleaned:
                return FallbackDecision("accept", text=cleaned)
            return Fallback._empty(backup, loudest_dbfs, voiced_seconds, plan)
        err = result.error
        assert err is not None
        if err.kind == "noSpeech":
            return Fallback._empty(backup, loudest_dbfs, voiced_seconds, plan)
        if err.kind == "truncated":
            if backup:
                return FallbackDecision("retry", engine=backup)
            cleaned = clean(err.detail)
            return FallbackDecision("accept", text=cleaned) if cleaned else FallbackDecision("fail", error=err)
        return FallbackDecision("retry", engine=backup) if backup else FallbackDecision("fail", error=err)

    @staticmethod
    def backup(engine: str, plan: EnginePlan, retried: bool) -> str | None:
        if retried or plan.fallback is None or plan.fallback == engine:
            return None
        return plan.fallback if engine in LOCAL_KINDS and plan.fallback == "external" else None

    @staticmethod
    def _empty(backup: str | None, loudest: float, voiced: float | None, plan: EnginePlan) -> FallbackDecision:
        is_voiced = voiced is None or voiced >= Fallback.RETRY_VOICED_SECONDS
        if backup is None or plan.choice != "automatic" or loudest < Fallback.RETRY_LEVEL or not is_voiced:
            return DISCARD
        return FallbackDecision("retry", engine=backup)
