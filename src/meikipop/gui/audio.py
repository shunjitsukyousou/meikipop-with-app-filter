# meikipop/gui/audio.py
"""
Word audio for the popup.

Sources (config.audio_source):
  * 'kokoro'  — Kokoro-82M neural voice, run locally on the CPU (Japanese + Chinese).
                Needs the model files once (~350 MB); see meikipop/tts/kokoro.py.
  * 'tts'     — the operating system's text-to-speech voices.
  * 'jpod101' — JapanesePod101 native recordings for Japanese (online); words
                without a recording, and Chinese, fall back to Kokoro / system voice.

Lives in the GUI thread. Model loading, synthesis and downloads run in worker
threads and hand results back through queued Qt signals.
"""
import hashlib
import logging
import os
import threading
import time
import urllib.parse
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QUrl, pyqtSignal, QLocale

from meikipop.config.config import config, LANGUAGES
from meikipop.dictionary.lookup import DictionaryEntry
from meikipop.tts import kokoro
from meikipop.utils.paths import paths

logger = logging.getLogger(__name__)

AUDIO_MODES = {'off': 'Off', 'auto': 'Automatic (on hover)', 'hotkey': 'Only with audio hotkey'}
AUDIO_SOURCES = {
    'kokoro': 'Kokoro AI voice (offline)',
    'tts': 'System voice',
    'jpod101': 'JapanesePod101, then Kokoro',
}

JPOD_URL = "https://assets.languagepod101.com/dictionary/japanese/audiomp3.php?{query}"
# JapanesePod101 answers unknown words with a "this audio is not available" clip instead of a 404
JPOD_MISSING_SHA256 = "ae6398b5a27bc8c0a771df6c907ade794be15518174773c58c7c7ddd17098906"
JPOD_MISSING_SIZE = 52288  # byte size of that clip, as a second check
AUDIO_CACHE_DIR = os.path.join(paths.cache_dir, 'audio')
DEFAULT_KOKORO_PARENT = os.path.join(paths.data_dir, 'models')

# A word must stay under the cursor this long before automatic audio plays,
# so sweeping the mouse across a line doesn't fire a burst of audio.
AUTO_PLAY_DELAY_S = 0.15

LANGUAGE_LOCALES = {
    'japanese': QLocale.Language.Japanese,
    'chinese': QLocale.Language.Chinese,
}


def voice_config_key(language: str, source: str = 'tts') -> str:
    return f"{'kokoro_voice' if source == 'kokoro' else 'tts_voice'}_{language}"


def kokoro_model_dir() -> str:
    return config.kokoro_model_dir or os.path.join(DEFAULT_KOKORO_PARENT, kokoro.MODEL_NAME)


def kokoro_ready() -> bool:
    return kokoro.model_ready(kokoro_model_dir())


def entry_audio_key(entry) -> tuple | None:
    if not isinstance(entry, DictionaryEntry) or not entry.written_form:
        return None
    return entry.written_form, entry.reading or ''


def top_entry(entries):
    """First real vocabulary entry of a lookup result (skips kanji entries)."""
    for e in entries or ():
        if isinstance(e, DictionaryEntry):
            return e
    return None


def _has_kanji(text: str) -> bool:
    return any(0x3400 <= ord(c) <= 0x9FFF for c in text)


def _is_godan_u_verb(entry) -> bool:
    return any(p.startswith('v5u') for s in (entry.senses or []) for p in s.get('pos', []))


@dataclass(frozen=True)
class AudioSettings:
    """
    The settings of one request. They are copied, because the request ends in another thread, and by then
    Play Sample has put the saved settings back.
    """
    source: str
    volume: int
    speed: float
    model_dir: str
    kokoro_voice: str
    tts_voice: str

    @classmethod
    def of(cls, language: str) -> 'AudioSettings':
        return cls(config.audio_source, config.audio_volume, float(config.kokoro_speed), kokoro_model_dir(),
                   getattr(config, voice_config_key(language, 'kokoro'), '') or kokoro.DEFAULT_VOICES[language],
                   getattr(config, voice_config_key(language, 'tts'), '') or '')


class _KokoroWorker:
    """Background thread that owns the Kokoro engine. Only the newest request is synthesized."""

    def __init__(self, on_result):
        self._on_result = on_result
        self._cond = threading.Condition()
        self._job = None
        self._engine = None
        self._engine_dir = None
        self._engine_lock = threading.Lock()  # cards use the engine from another thread
        self.load_error = None
        threading.Thread(target=self._run, daemon=True, name="KokoroTTS").start()

    def submit(self, job):
        with self._cond:
            self._job = job
            self._cond.notify()

    def preload(self):
        self.submit(('preload', kokoro_model_dir()))

    def _get_engine(self, model_dir):
        if self._engine is None or self._engine_dir != model_dir:
            self._engine = None
            if not kokoro.model_ready(model_dir):
                raise FileNotFoundError(f"Kokoro model not found in '{model_dir}'.")
            t0 = time.perf_counter()
            self._engine = kokoro.KokoroEngine(model_dir)
            self._engine_dir = model_dir
            logger.info(f"Kokoro voice loaded in {time.perf_counter() - t0:.1f}s from '{model_dir}'.")
        return self._engine

    def file(self, text, language, settings: AudioSettings, keep_final_u) -> str | None:
        """The WAV file of `text`, made now if it isn't in the cache. None if nothing in it can be read."""
        voice, speed = settings.kokoro_voice, settings.speed
        os.makedirs(AUDIO_CACHE_DIR, exist_ok=True)
        name = hashlib.sha1(f"kokoro|{language}|{voice}|{speed}|{keep_final_u}|{text}".encode()).hexdigest()
        path = os.path.join(AUDIO_CACHE_DIR, f"kokoro_{name}.wav")
        with self._engine_lock:
            if not os.path.exists(path):
                engine = self._get_engine(settings.model_dir)
                samples = engine.synthesize(text, language, voice, speed, keep_final_u)
                if not len(samples):
                    return None
                kokoro.write_wav(path, samples, engine.sample_rate)
        return path

    def _run(self):
        while True:
            with self._cond:
                while self._job is None:
                    self._cond.wait()
                job, self._job = self._job, None
            try:
                if job[0] == 'preload':
                    with self._engine_lock:
                        self._get_engine(job[1])
                    self.load_error = None
                    continue
                _, request_id, text, language, settings, keep_final_u = job
                path = self.file(text, language, settings, keep_final_u)
                self.load_error = None
                self._on_result(request_id, path, text, language)
            except Exception as e:
                self.load_error = str(e)
                logger.warning(f"Kokoro voice failed: {e}")
                if job[0] != 'preload':
                    self._on_result(job[1], None, job[2], job[3])


class WordAudioPlayer(QObject):
    # Play Sample: what is wrong, whether installing Kokoro helps
    problem = pyqtSignal(str, bool)
    # request id, file path or None, text for the system-voice fallback, language
    _audio_ready = pyqtSignal(int, object, str, str)
    # request id, entry, language, file path or None, error (JapanesePod101)
    _jpod_ready = pyqtSignal(int, object, str, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tts = None
        self._tts_failed = False
        self._media_player = None
        self._audio_output = None
        self._request_id = 0
        self._reported_id = None  # the request whose problems are shown to the user
        self._settings = AudioSettings.of(config.language)  # of the newest request
        self._jpod_cache: dict[tuple, str | None] = {}
        self._kokoro = None

        # automatic-mode bookkeeping
        self._candidate_key = None
        self._candidate_since = 0.0
        self._last_auto_key = None

        self._audio_ready.connect(self._on_audio_ready)
        self._jpod_ready.connect(self._on_jpod_ready)

        if config.audio_mode != 'off' and config.audio_source in ('kokoro', 'jpod101') and kokoro_ready():
            self.preload_kokoro()

    # ── engines (created lazily so startup isn't slowed down) ──────────────────
    def _kokoro_worker(self):
        if self._kokoro is None:
            self._kokoro = _KokoroWorker(lambda *a: self._audio_ready.emit(*a))
        return self._kokoro

    def preload_kokoro(self):
        """Load the Kokoro model in the background so the first word plays quickly."""
        self._kokoro_worker().preload()

    def _get_tts(self):
        if self._tts is None and not self._tts_failed:
            try:
                from PyQt6.QtTextToSpeech import QTextToSpeech
                self._tts = QTextToSpeech(self)
                logger.info(f"Text-to-speech engine: {self._tts.engine() or '(default)'}")
            except Exception as e:
                self._tts_failed = True
                logger.warning(f"Text-to-speech is unavailable: {e}")
        return self._tts

    def _get_media_player(self):
        if self._media_player is None:
            from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput
            self._audio_output = QAudioOutput(self)
            self._media_player = QMediaPlayer(self)
            self._media_player.setAudioOutput(self._audio_output)
            self._media_player.errorOccurred.connect(self._on_player_error)
        return self._media_player

    def available_voices(self, language: str) -> list[str]:
        """Names of installed system TTS voices for `language`."""
        tts = self._get_tts()
        if not tts:
            return []
        wanted = LANGUAGE_LOCALES.get(language)
        current = tts.locale()
        names = []
        try:
            for loc in tts.availableLocales():
                if loc.language() != wanted:
                    continue
                if language == 'chinese' and loc.script() == QLocale.Script.TraditionalChineseScript:
                    continue
                tts.setLocale(loc)
                for v in tts.availableVoices():
                    if v.name() not in names:
                        names.append(v.name())
        finally:
            tts.setLocale(current)
        return names

    def _select_voice(self, tts, language: str) -> bool:
        """Point the system TTS engine at a voice for `language`. False if none is installed."""
        wanted = LANGUAGE_LOCALES.get(language)
        preferred = self._settings.tts_voice
        candidates = []
        for loc in tts.availableLocales():
            if loc.language() != wanted:
                continue
            if language == 'chinese' and loc.script() == QLocale.Script.TraditionalChineseScript:
                continue
            score = 0 if (language != 'chinese' or loc.territory() == QLocale.Country.China) else 1
            candidates.append((score, loc))
        if not candidates:
            return False
        candidates.sort(key=lambda c: c[0])
        for _, loc in candidates:
            tts.setLocale(loc)
            for v in tts.availableVoices():
                if not preferred or v.name() == preferred:
                    tts.setVoice(v)
                    return True
        tts.setLocale(candidates[0][1])
        return bool(tts.availableVoices())

    # ── public API ───────────────────────────────────────────────────────────
    def stop(self):
        self._request_id += 1
        if self._tts:
            self._tts.stop()
        if self._media_player:
            self._media_player.stop()

    def reset_auto(self):
        """Forget the last auto-played word (call when the popup hides)."""
        self._candidate_key = None
        self._last_auto_key = None

    def update_auto(self, entries):
        """Called every popup tick while the popup is visible in automatic mode."""
        entry = top_entry(entries)
        key = entry_audio_key(entry)
        now = time.monotonic()
        if key != self._candidate_key:
            self._candidate_key, self._candidate_since = key, now
            return
        if key and key != self._last_auto_key and now - self._candidate_since >= AUTO_PLAY_DELAY_S:
            self._last_auto_key = key
            self.play_entry(entry)

    def play_entry(self, entry, language: str | None = None, report: bool = False):
        """With `report`, the signal `problem` tells when the chosen source isn't available."""
        if entry is None:
            return
        language = language or config.language
        self.stop()
        request_id = self._request_id
        self._reported_id = request_id if report else None
        self._settings = AudioSettings.of(language)

        if language == 'japanese' and self._settings.source == 'jpod101':
            key = (entry.written_form, entry.reading or '')
            if key in self._jpod_cache:
                self._on_jpod_ready(request_id, entry, language, self._jpod_cache[key], '')
            else:
                threading.Thread(target=self._download_jpod, args=(request_id, entry, language),
                                 daemon=True, name="AudioDownload").start()
            return
        self._play_generated(entry, language, request_id)

    def speak(self, text: str, language: str | None = None) -> bool:
        """Speak with the system voice."""
        language = language or config.language
        tts = self._get_tts()
        if not tts or not text:
            return False
        if not self._select_voice(tts, language):
            logger.warning(f"No system text-to-speech voice installed for {language}.")
            return False
        tts.setVolume(self._settings.volume / 100.0)
        tts.say(text)
        return True

    def kokoro_error(self) -> str | None:
        return self._kokoro.load_error if self._kokoro else None

    # ── generated speech (Kokoro, then system voice) ────────────────────────────
    @staticmethod
    def _speech_text(entry, language) -> str:
        written, reading = entry.written_form, entry.reading or ''
        if language == 'japanese':
            return reading or written  # kana gives the correct pronunciation
        return written  # pinyin would be read out letter by letter

    def _report(self, request_id, text: str, needs_kokoro: bool = False):
        if text and request_id == self._reported_id:
            self._reported_id = None
            self.problem.emit(text, needs_kokoro)

    def _speak_instead(self, text, language, request_id, reason: str, needs_kokoro: bool = False):
        """The chosen source failed: use the system voice, and say why."""
        if self.speak(text, language):
            reason += " The system voice was used instead."
        else:
            reason += f" There is no {LANGUAGES[language]} system voice either, so nothing was played."
        self._report(request_id, reason, needs_kokoro)

    def _play_generated(self, entry, language, request_id, reason: str = ''):
        """`reason`: why JapanesePod101 was not used, if it should have been."""
        text, settings = self._speech_text(entry, language), self._settings
        if settings.source == 'tts':
            if not self.speak(text, language):
                self._report(request_id, f"No {LANGUAGES[language]} system voice is installed, so nothing was "
                                         f"played. Use the Kokoro AI voice instead.")
        elif not kokoro.model_ready(settings.model_dir):
            logger.warning("Kokoro voice selected but its model isn't installed "
                           "(Settings > Audio). Trying the system voice instead.")
            self._speak_instead(text, language, request_id,
                                f"{reason} The Kokoro voice model is not installed.".strip(), True)
        elif language == 'japanese' and _has_kanji(text):
            self.speak(text, language)  # Kokoro needs kana; no reading available
        else:
            self._report(request_id, reason and f"{reason} The Kokoro voice is used instead.")
            self._kokoro_worker().submit(('say', request_id, text, language, settings, self._keeps_u(entry, language)))

    @staticmethod
    def _keeps_u(entry, language) -> bool:
        return language == 'japanese' and _is_godan_u_verb(entry)

    def _on_audio_ready(self, request_id, path, fallback_text, language):
        if request_id != self._request_id:
            return  # the user has moved on to another word
        if path:
            self._play_file(path, fallback_text, language)
        else:
            error = self.kokoro_error()
            self._speak_instead(fallback_text, language, request_id,
                                f"The Kokoro voice failed: {error}" if error else "Kokoro cannot read this word.")

    # ── files for Anki cards ─────────────────────────────────────────────────
    def file_maker(self, entry, language: str):
        """
        Call in the GUI thread. Gives a function for a worker thread that returns (audio file or None,
        why there is none). The system voice makes no files, so Kokoro and JapanesePod101 stand in for it
        and for each other.
        """
        settings = AudioSettings.of(language)
        text, keep_final_u = self._speech_text(entry, language), self._keeps_u(entry, language)
        has_kokoro = kokoro.model_ready(settings.model_dir)
        worker = self._kokoro_worker() if has_kokoro else None

        def from_kokoro():
            if worker is None:
                return None, "The Kokoro voice model is not installed (Settings → Audio)."
            if language == 'japanese' and _has_kanji(text):
                return None, "The dictionary has no reading of this word for Kokoro."
            try:
                path = worker.file(text, language, settings, keep_final_u)
                return path, '' if path else "Kokoro cannot read this word."
            except Exception as e:
                logger.warning(f"Kokoro voice failed: {e}")
                return None, f"The Kokoro voice failed: {e}"

        def from_jpod():
            if language != 'japanese':
                return None, ''
            try:
                path = self._jpod_file(entry.written_form, entry.reading or '')
                return path, '' if path else "JapanesePod101 has no recording of this word."
            except Exception as e:
                logger.warning(f"JapanesePod101 audio failed for {entry.written_form}: {e}")
                return None, "JapanesePod101 could not be reached."

        sources = [from_jpod, from_kokoro] if settings.source == 'jpod101' else [from_kokoro, from_jpod]

        def make():
            problems = []
            for source in sources:
                path, problem = source()
                if path:
                    return path, ''
                problems.append(problem)
            return None, ' '.join(filter(None, problems))

        return make

    # ── JapanesePod101 ───────────────────────────────────────────────────────
    @staticmethod
    def _jpod_file(written: str, reading: str) -> str | None:
        """The recording, downloaded if it isn't in the cache. None if there is none for this word."""
        import requests
        os.makedirs(AUDIO_CACHE_DIR, exist_ok=True)
        name = hashlib.sha1(f"jpod101|{written}|{reading}".encode('utf-8')).hexdigest()
        cached = os.path.join(AUDIO_CACHE_DIR, name + '.mp3')
        missing_marker = cached + '.missing'
        if os.path.exists(cached):
            return cached
        if os.path.exists(missing_marker):
            return None
        params = {'kanji': written}
        if reading:
            params['kana'] = reading
        resp = requests.get(JPOD_URL.format(query=urllib.parse.urlencode(params)), timeout=5)
        resp.raise_for_status()
        data = resp.content
        if (data and len(data) != JPOD_MISSING_SIZE
                and hashlib.sha256(data).hexdigest() != JPOD_MISSING_SHA256):
            # its own name per thread: a card and the popup may fetch the same word at once
            part = f"{cached}.{threading.get_ident()}.part"
            with open(part, 'wb') as f:
                f.write(data)
            os.replace(part, cached)
            return cached
        open(missing_marker, 'w').close()
        return None

    def _download_jpod(self, request_id, entry, language):
        written, reading = entry.written_form, entry.reading or ''
        path, error = None, ''
        try:
            path = self._jpod_file(written, reading)
            self._jpod_cache[(written, reading)] = path
        except Exception as e:
            # network trouble: don't cache, just use the generated voice this time
            logger.warning(f"JapanesePod101 audio failed for {written}: {e}")
            error = "JapanesePod101 could not be reached."
        self._jpod_ready.emit(request_id, entry, language, path, error)

    def _on_jpod_ready(self, request_id, entry, language, path, error):
        if request_id != self._request_id:
            return
        if path:
            self._play_file(path, self._speech_text(entry, language), language)
        else:
            self._play_generated(entry, language, request_id, error)

    def _on_player_error(self, _error, text: str):
        logger.warning(f"Could not play the audio file: {text}")
        self._report(self._request_id, f"The audio file could not be played: {text}")

    def _play_file(self, path, fallback_text, language):
        try:
            from PyQt6.QtMultimedia import QMediaDevices
            player = self._get_media_player()
            if QMediaDevices.defaultAudioOutput().isNull():
                self._report(self._request_id, "This computer has no audio output device, so nothing was played.")
                return
            self._audio_output.setVolume(self._settings.volume / 100.0)
            player.setSource(QUrl())  # force a reload even when the same file plays twice
            player.setSource(QUrl.fromLocalFile(path))
            player.play()
        except Exception as e:
            logger.warning(f"Could not play audio file, using the system voice instead: {e}")
            self._speak_instead(fallback_text, language, self._request_id, f"The audio file could not be played: {e}.")
