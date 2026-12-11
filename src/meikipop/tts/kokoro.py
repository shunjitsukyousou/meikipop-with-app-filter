# meikipop/tts/kokoro.py
"""
Local neural text-to-speech with Kokoro-82M (hexgrad, Apache-2.0), run directly
with onnxruntime on the CPU. Uses the sherpa-onnx "kokoro-multi-lang-v1_0"
model package (model.onnx, voices.bin, tokens.txt, lexicon-zh.txt).

The text front ends are done here instead of in sherpa-onnx, because its Kokoro
front end only understands Chinese and English:
  * Japanese: the dictionary reading (kana) -> phonemes with misaki's kana table
    (the phonemizer the Japanese voices were trained with), plus the long-vowel
    rules MeCab applies to pronunciations (とうきょう -> toːkʲoː).
  * Chinese: longest-match lookup in the model's own lexicon-zh.txt.
"""
from __future__ import annotations

import logging
import os
import shutil
import tarfile
import threading

from meikipop.tts.ja_table import KANA_PHONEMES

logger = logging.getLogger(__name__)

MODEL_NAME = "kokoro-multi-lang-v1_0"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{MODEL_NAME}.tar.bz2"
MODEL_FILES = ("model.onnx", "voices.bin", "tokens.txt", "lexicon-zh.txt")
SAMPLE_RATE = 24000
STYLE_ROWS = 510

VOICES = {
    'japanese': {
        'jf_alpha': 'Alpha (woman)',
        'jf_gongitsune': 'Gongitsune (woman)',
        'jf_nezumi': 'Nezumi (woman)',
        'jf_tebukuro': 'Tebukuro (woman)',
        'jm_kumo': 'Kumo (man)',
    },
    'chinese': {
        'zf_xiaoxiao': 'Xiaoxiao (woman)',
        'zf_xiaoyi': 'Xiaoyi (woman)',
        'zf_xiaobei': 'Xiaobei (woman)',
        'zf_xiaoni': 'Xiaoni (woman)',
        'zm_yunxi': 'Yunxi (man)',
        'zm_yunjian': 'Yunjian (man)',
        'zm_yunyang': 'Yunyang (man)',
        'zm_yunxia': 'Yunxia (man)',
    },
}
DEFAULT_VOICES = {'japanese': 'jf_alpha', 'chinese': 'zf_xiaoxiao'}


def model_ready(model_dir: str) -> bool:
    return bool(model_dir) and all(os.path.isfile(os.path.join(model_dir, f)) for f in MODEL_FILES)


# ── Japanese front end ─────────────────────────────────────────────────────────

SUTEGANA = frozenset('ゃゅょぁぃぅぇぉ')
# vowel of the previous mora -> kana that lengthen it (MeCab writes these as ー)
LONG_VOWELS = {'a': 'あ', 'i': 'い', 'ɯ': 'う', 'ɨ': 'う', 'e': 'いえ', 'o': 'うお'}


def kata_to_hira(text: str) -> str:
    return ''.join(chr(ord(c) - 0x60) if 0x30A1 <= ord(c) <= 0x30F6 else c for c in text)


def japanese_phonemes(reading: str, keep_final_u: bool = False) -> str:
    """
    Kana reading -> Kokoro phonemes, following misaki's cutlet port.
    keep_final_u: don't merge a final う into a long vowel (godan verbs like 思う).
    """
    hira = kata_to_hira(reading)
    out = ''
    n = len(hira)
    for i, kk in enumerate(hira):
        pk = hira[i - 1] if i > 0 else None
        nk = hira[i + 1] if i < n - 1 else None

        if pk and (pk + kk) in KANA_PHONEMES:  # second half of a digraph, already emitted
            continue
        if nk and (kk + nk) in KANA_PHONEMES:
            out += KANA_PHONEMES[kk + nk]
            continue
        if nk and nk in SUTEGANA and kk in KANA_PHONEMES and kk != 'っ':
            out += KANA_PHONEMES[kk][:-1] + KANA_PHONEMES[nk]
            continue
        if kk in SUTEGANA and pk and pk != 'っ':
            continue
        if kk == 'ー':
            out += 'ː'
            continue
        if kk == 'っ':
            out += 'ʔ'
            continue
        if kk == 'ん':
            tnk = KANA_PHONEMES.get(nk) if nk else None
            if nk and nk in 'ゃゅょ':
                tnk = None
            if tnk:
                if tnk[0] in 'mpb':
                    out += 'm'
                elif tnk[0] in 'kɡ':
                    out += 'ŋ'
                elif tnk.startswith(('ɲ', 'ʨ', 'ʥ')):
                    out += 'ɲ'
                elif tnk[0] in 'ntdɾz':
                    out += 'n'
                else:
                    out += 'ɴ'
            else:
                out += 'ɴ'
            continue
        # long vowels: おう/おお -> oː, えい/ええ -> eː, うう -> ɯː, いい -> iː, ああ -> aː
        if out and out[-1] in LONG_VOWELS and kk in LONG_VOWELS[out[-1]]:
            if not (keep_final_u and kk == 'う' and i == n - 1):
                out += 'ː'
                continue
        out += KANA_PHONEMES.get(kk, '')
    return out


# ── Chinese front end ──────────────────────────────────────────────────────────

class ChineseLexicon:
    def __init__(self, path: str):
        self.words: dict[str, list[str]] = {}
        self.max_len = 1
        with open(path, encoding='utf-8') as f:
            for line in f:
                parts = line.split()
                if len(parts) < 2:
                    continue
                self.words[parts[0]] = parts[1:]
                self.max_len = max(self.max_len, len(parts[0]))

    def phonemes(self, text: str) -> list[str]:
        out, i = [], 0
        while i < len(text):
            for L in range(min(self.max_len, len(text) - i), 0, -1):
                ph = self.words.get(text[i:i + L])
                if ph:
                    out.extend(ph)
                    i += L
                    break
            else:
                i += 1  # unknown character: skip it
        return out


# ── Engine ───────────────────────────────────────────────────────────────────

class KokoroEngine:
    def __init__(self, model_dir: str, threads: int | None = None):
        import numpy as np
        import onnxruntime as ort

        self.model_dir = model_dir
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads or max(1, min(4, (os.cpu_count() or 2) // 2))
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(os.path.join(model_dir, 'model.onnx'), opts,
                                            providers=['CPUExecutionProvider'])
        meta = self.session.get_modelmeta().custom_metadata_map
        self.sample_rate = int(meta.get('sample_rate', SAMPLE_RATE))
        self.speakers = {}
        for pair in meta.get('speaker2id', '').split(','):
            if '->' in pair:
                name, sid = pair.split('->')
                self.speakers[name.strip()] = int(sid)

        voices = np.fromfile(os.path.join(model_dir, 'voices.bin'), dtype=np.float32)
        self.voices = voices.reshape(-1, STYLE_ROWS, 256)

        self.token_ids = {}
        with open(os.path.join(model_dir, 'tokens.txt'), encoding='utf-8') as f:
            for line in f:
                line = line.rstrip('\n')
                if not line:
                    continue
                cut = line.rindex(' ')
                self.token_ids[line[:cut]] = int(line[cut + 1:])

        self._zh = None
        self._lock = threading.Lock()

    def _chinese(self) -> ChineseLexicon:
        if self._zh is None:
            self._zh = ChineseLexicon(os.path.join(self.model_dir, 'lexicon-zh.txt'))
        return self._zh

    def phoneme_ids(self, text: str, language: str, keep_final_u: bool = False) -> list[int]:
        if language == 'japanese':
            symbols = list(japanese_phonemes(text, keep_final_u))
        else:
            symbols = self._chinese().phonemes(text)
        return [self.token_ids[s] for s in symbols if s in self.token_ids]

    def synthesize(self, text: str, language: str, voice: str | None = None, speed: float = 1.0,
                   keep_final_u: bool = False):
        """Returns float32 mono samples at self.sample_rate (empty if nothing could be read)."""
        import numpy as np
        ids = self.phoneme_ids(text, language, keep_final_u)[:STYLE_ROWS - 2]
        if not ids:
            return np.zeros(0, dtype=np.float32)
        voice = voice if voice in self.speakers else DEFAULT_VOICES.get(language)
        sid = self.speakers.get(voice, 0)
        style = self.voices[sid, len(ids)][None, :]
        tokens = np.array([[0, *ids, 0]], dtype=np.int64)
        with self._lock:
            audio = self.session.run(None, {'tokens': tokens, 'style': style,
                                            'speed': np.array([speed], dtype=np.float32)})[0]
        out = trim_silence(np.asarray(audio, dtype=np.float32).reshape(-1), self.sample_rate)
        peak = float(np.abs(out).max()) if len(out) else 0.0
        if peak > 0:  # Kokoro is fairly quiet; bring words up to a consistent level
            out *= min(3.0, 0.85 / peak)
        return out


def trim_silence(samples, rate: int, keep: float = 0.04):
    import numpy as np
    loud = np.flatnonzero(np.abs(samples) > 0.01)
    if not len(loud):
        return samples[:0]
    pad = int(keep * rate)
    out = samples[max(0, loud[0] - pad):loud[-1] + pad].copy()
    fade = min(len(out) // 4, int(0.01 * rate))
    if fade:
        out[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
        out[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    return out


def write_wav(path: str, samples, rate: int):
    import wave
    import numpy as np
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype('<i2').tobytes()
    tmp = path + '.tmp'
    with wave.open(tmp, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    os.replace(tmp, path)


def download_model(target_parent: str, progress=None, stop: threading.Event | None = None) -> str:
    """
    Download and unpack the model package into target_parent/MODEL_NAME (only the files we need).
    progress(done_bytes, total_bytes) is called while downloading. Returns the model folder.
    """
    import requests
    os.makedirs(target_parent, exist_ok=True)
    archive = os.path.join(target_parent, MODEL_NAME + '.tar.bz2.part')
    model_dir = os.path.join(target_parent, MODEL_NAME)
    try:
        with requests.get(MODEL_URL, stream=True, timeout=30) as r:
            r.raise_for_status()
            total = int(r.headers.get('content-length') or 0)
            done = 0
            with open(archive, 'wb') as f:
                for chunk in r.iter_content(1 << 20):
                    if stop is not None and stop.is_set():
                        raise RuntimeError("Download cancelled.")
                    f.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
        os.makedirs(model_dir, exist_ok=True)
        with tarfile.open(archive, 'r:bz2') as tar:
            for member in tar:
                name = os.path.basename(member.name)
                if member.isfile() and name in MODEL_FILES:
                    src = tar.extractfile(member)
                    with open(os.path.join(model_dir, name), 'wb') as dst:
                        shutil.copyfileobj(src, dst)
        if not model_ready(model_dir):
            raise RuntimeError("The downloaded package did not contain the expected model files.")
        return model_dir
    finally:
        if os.path.exists(archive):
            os.remove(archive)
