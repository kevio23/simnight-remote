"""The engineer's natural voice, and understanding what the driver says.

Both run on this PC with free, open models (Supertonic for the voice, Moonshine
for listening) through sherpa-onnx. No internet, no account, and no sound is ever
sent or saved: what the mic hears is held in memory until it's been understood.

The models are a separate download, the voice pack, so updates to the app stay
small. Without it the coach uses Windows' built-in voice and can't listen.

There's a second, bigger download, the listening pack (Parakeet, by NVIDIA). With it
she makes about half as many mistakes, and knows racing words. She uses it if it's there.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import sys
import threading
import time
import wave
from collections import OrderedDict
from pathlib import Path

from .config import DATA_DIR, ROOT
from .talk import num

SPEAKER = 0          # the voice picked for the coach, number 0 of the model's ten
SPEED = 1.05
TAKES = 3            # goes at a sentence until every word is clear
SOFT_END = 0.12      # seconds the last word should take to fade away
THREADS = 2                # leave the rest of the PC to iRacing
MIC_RATE = 16000
MAX_TALK_S = 25            # the mic closes by itself after this long
MIN_TALK_S = 0.25
EARS = ("encoder.int8.onnx", "encoder.int8.weights", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt", "bpe.vocab")
# Said often in a race car and seldom anywhere else, so the listening pack leans towards them
RACING_WORDS = """understeer|oversteer|hairpin|inside front|inside rear|wheelspin|short shift|trail brake|trail braking|brake bias|apex|
late apex|brake marker|backmarker|chicane|marbles|lock up|locking up|slipstream|undercut|double stint|kerb|turn in|ABS|traction control|
rotation|mid corner|lift and coast|brake release|off the brake|throttle|downshift|minimum speed|tyres|box this lap|delta""".replace("\n", "").split("|")


def pack_dir() -> Path | None:
    """Where the voice pack is, if it's been installed."""
    places = [Path(os.environ["SIMNIGHT_VOICE"])] if os.environ.get("SIMNIGHT_VOICE") else [
        DATA_DIR.parent / "voice", DATA_DIR / "voice", ROOT / "voice"]
    for p in places:
        if (p / "speak" / "vocoder.int8.onnx").is_file() and (p / "listen" / "tokens.txt").is_file():
            return p
    return None


def ears_dir() -> Path | None:
    """Where the better listening pack is, if it's been installed."""
    places = [Path(os.environ["SIMNIGHT_LISTENING"])] if os.environ.get("SIMNIGHT_LISTENING") else [
        DATA_DIR.parent / "listening", DATA_DIR / "listening"]
    return next((p for p in places if all((p / f).is_file() for f in EARS)), None)


def sentences(text: str) -> list[str]:
    return [p for p in re.split(r"(?<=[.?!])\s+", text.strip()) if p]


def to_mic(x, rate: int) -> bytes:
    """Our own speech in the form the listening model takes."""
    import numpy as np
    k = rate // MIC_RATE + 1                     # smooth first, or it hisses
    y = np.interp(np.arange(0, len(x), rate / MIC_RATE), np.arange(len(x)), np.convolve(x, np.ones(k) / k, "same"))
    return (y / max(1e-6, float(np.abs(y).max())) * 0.9 * 32767).astype("<i2").tobytes()


def clear(text: str, heard: str) -> float:
    """1.0 when every number came through and nearly all the words did, otherwise less."""
    def words(t):
        return re.findall(r"[a-z]+", re.sub(r"\d+", lambda m: f" {num(m[0])} ", re.sub(r"\babs\b", "a b s", t.lower().replace("'", ""))))
    want, got = words(text), words(heard)
    numbers = {w for n in range(1, 100) for w in num(n).split()} - {"one"}
    share = sum(w in got for w in want) / max(1, len(want))
    missing = sum(1 for w in want if w in numbers and w not in got) + (want.count("one") > got.count("one"))
    return 1.0 if share >= 0.7 and not missing else share / (2 + missing)


def fade_out(x, rate: int) -> float:
    """How long the last word takes to die away, in seconds."""
    import numpy as np
    n = rate // 100
    level = np.sqrt((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(1))
    peak = float(np.abs(x).max()) if len(x) else 0.0
    if peak <= 0:
        return 0.0
    last = [np.flatnonzero(level > peak * 10 ** (db / 20)) for db in (-20, -45)]
    return (last[1][-1] - last[0][-1]) / 100 if len(last[0]) else 0.0


def soften(x, rate: int):
    """A faint, short room sound so words trail off instead of stopping dead. Kept low:
    much more and it sounds like an echo."""
    import numpy as np
    n = int(0.22 * rate)
    t = np.arange(n) / rate
    room = np.random.default_rng(3).normal(0, 1, n) * np.exp(-t / 0.045)
    room[:int(0.008 * rate)] = 0
    size = len(x) + n
    f = np.fft.rfftfreq(size, 1 / rate)
    tail = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(room, size) / (1 + (f / 3000) ** 2), size)[:len(x)]
    level = float(np.sqrt((x ** 2).mean())) / max(1e-9, float(np.sqrt((tail ** 2).mean())))
    return (x + 0.13 * level * tail).astype(np.float32)


class Speaker:
    """Turns lines into sound. Lines said before come from memory, so on track
    the usual tips cost nothing. The model is only loaded while the coach is on."""

    def __init__(self, pack: Path, radio: bool = True, keep: int = 80, ears=None):
        self.ears = ears                      # a Listener: she checks her own lines
        self.pack, self.radio, self.keep = pack, radio, keep
        self._tts = None
        self._lock = threading.Lock()         # one line at a time
        self._made: OrderedDict = OrderedDict()

    def _load(self):
        if self._tts is None:
            import sherpa_onnx as s
            d = self.pack / "speak"
            self._tts = s.OfflineTts(s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(
                supertonic=s.OfflineTtsSupertonicModelConfig(
                    duration_predictor=str(d / "duration_predictor.int8.onnx"),
                    text_encoder=str(d / "text_encoder.int8.onnx"),
                    vector_estimator=str(d / "vector_estimator.int8.onnx"),
                    vocoder=str(d / "vocoder.int8.onnx"), tts_json=str(d / "tts.json"),
                    unicode_indexer=str(d / "unicode_indexer.bin"), voice_style=str(d / "voice.bin")),
                num_threads=THREADS)))
        return self._tts

    def _key(self, text: str):
        return text, self.radio

    def ready(self, text: str) -> bool:
        return self._key(text) in self._made

    def make(self, text: str):
        """(samples from -1 to 1, samples a second)"""
        import numpy as np
        with self._lock:
            key = self._key(text)
            if key not in self._made:
                self._made[key] = self._line(text)
                while len(self._made) > self.keep:
                    self._made.popitem(last=False)
            self._made.move_to_end(key)
            return self._made[key]

    def _sentence(self, text: str):
        import numpy as np
        import sherpa_onnx as s
        c = s.GenerationConfig()
        c.sid, c.num_steps, c.speed, c.extra = SPEAKER, 10, SPEED, {"lang": "en"}
        # The model says a line a little differently each time, and now and then blurs a
        # number or clips the last word. Clear words matter most, then a soft ending.
        x, best = None, (-1.0, -1.0)
        for go in range(TAKES):
            a = self._load().generate(text, c)
            rate, y = a.sample_rate, np.asarray(a.samples, dtype=np.float32)
            score = (clear(text, self.ears.understand(to_mic(y, rate))) if self.ears else 1.0, fade_out(y, rate))
            if score > best:
                x, best = y, score
            if best[0] == 1.0 and (best[1] >= SOFT_END or go):
                break                            # clear, and soft or already tried again
        loud = np.flatnonzero(np.abs(x) > 0.004)
        if not len(loud):
            raise OSError("the voice made no sound")
        # keep the breath at each end and fade it, so nothing starts or stops dead
        x = x[max(0, loud[0] - int(0.05 * rate)):loud[-1] + int(0.12 * rate)].copy()
        a, b = min(len(x), int(0.03 * rate)), min(len(x), int(0.12 * rate))
        x[:a] *= np.linspace(0, 1, a)
        x[-b:] *= np.linspace(1, 0, b) ** 2
        return x * (0.1 / max(1e-6, float(np.sqrt((x ** 2).mean())))), rate

    def _line(self, text: str):
        """Sentences said one at a time and joined with an even, natural pause. Left to
        itself the model runs some together and leaves others hanging."""
        import numpy as np
        out, rate = [], 0
        for i, part in enumerate(sentences(text)):
            x, rate = self._sentence(part)
            if i:
                out.append(np.zeros(int((0.2 + 0.03 * (len(part) % 4)) * rate), dtype=np.float32))
            out.append(x)
        edge = np.zeros(int(0.12 * rate), dtype=np.float32)
        x = soften(np.concatenate([edge, *out, edge]), rate)
        x = x * min(1.0, 0.95 / float(np.abs(x).max()))
        return (self._radio(x, rate) if self.radio else x), rate

    @staticmethod
    def _radio(x, rate: int):
        """A light team radio sound: a little narrower, with an open channel that
        carries on under the pauses instead of dropping to dead silence."""
        import numpy as np
        rng = np.random.default_rng(7)
        hiss = rng.normal(0, 1, len(x))
        f = np.fft.rfftfreq(len(x), 1 / rate)
        band = 1 / (1 + (180 / np.maximum(f, 1)) ** 4) / (1 + (f / 5500) ** 6)
        voice = np.fft.irfft(np.fft.rfft(x) * band, len(x))
        hiss = np.fft.irfft(np.fft.rfft(hiss) * band / (1 + (f / 2500) ** 2), len(x))
        n = min(len(x) // 2, int(0.1 * rate))
        fade = np.ones(len(x))
        fade[:n], fade[-n:] = np.linspace(0, 1, n), np.linspace(1, 0, n)
        y = 0.75 * np.tanh(1.5 * voice / max(1e-6, np.abs(voice).max()))
        return (y + 0.004 * hiss / hiss.std() * fade).astype(np.float32)

    def unload(self) -> None:
        with self._lock:
            self._tts = None


def wav_bytes(samples, rate: int, volume: int) -> bytes:
    import numpy as np
    pcm = (np.clip(samples * (volume / 100), -1, 1) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


class NaturalVoice:
    """The same small interface as voice.SapiVoice. Plays through Windows'
    default sound output with Windows' own player."""

    def __init__(self, speaker: Speaker, folder: Path | None = None):
        self.speaker, self.folder = speaker, folder or DATA_DIR / "voice-lines"
        self.volume, self.end = 90, 0.0

    def set(self, rate: int, volume: int) -> None:
        self.volume = volume

    def speak(self, text: str) -> None:
        x, rate = self.speaker.make(text)
        data = wav_bytes(x, rate, self.volume)
        self.folder.mkdir(parents=True, exist_ok=True)
        # Windows holds the file open while it plays, so two take turns
        name = hashlib.sha1(data).hexdigest()[0]
        path = self.folder / f"line-{int(name, 16) % 2}.wav"
        try:
            path.write_bytes(data)
        except OSError:
            path = self.folder / f"line-{1 - int(name, 16) % 2}.wav"
            path.write_bytes(data)
        self._play(str(path))
        self.end = time.monotonic() + len(x) / rate + 0.05

    @staticmethod
    def _play(path: str | None) -> None:
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
                           if path else 0)

    def silence(self) -> None:
        self._play(None)
        self.end = 0.0

    def done(self, ms: int) -> bool:
        left = self.end - time.monotonic()
        if left > 0:
            time.sleep(min(left, ms / 1000))
        return time.monotonic() >= self.end

    def close(self) -> None:
        pass


class Mic:
    """Open only while the talk button is held."""

    def __init__(self):
        self._stream = None
        self._parts: list = []

    def open(self) -> None:
        import sounddevice as sd
        self._parts = []
        limit = MIC_RATE * 2 * MAX_TALK_S
        got = [0]

        def on_sound(data, frames, t, status):
            if got[0] < limit:
                got[0] += len(data)
                self._parts.append(bytes(data))
        try:
            s = sd.RawInputStream(samplerate=MIC_RATE, channels=1, dtype="int16", callback=on_sound)
        except Exception:
            # a headset plugged in since the app started isn't on the list until it's read again
            sd._terminate()
            sd._initialize()
            s = sd.RawInputStream(samplerate=MIC_RATE, channels=1, dtype="int16", callback=on_sound)
        s.start()
        self._stream = s

    def close(self) -> bytes:
        s, self._stream = self._stream, None
        if s is not None:
            s.stop()
            s.close()
        data, self._parts = b"".join(self._parts), []
        return data


class Listener:
    """Press, talk, let go. Works on its own thread; the words come back through
    `words()` so nothing here ever holds up telemetry."""

    def __init__(self, pack: Path, mic=None, recogniser=None, ears: Path | None = None):
        self.pack, self.ears = pack, ears     # ears: the listening pack, if there is one
        self.mic = mic or Mic()
        self._rec = recogniser
        self._cv = threading.Condition()
        self._loading = threading.Lock()
        self._held = False
        self._results: list = []
        self._thread = None
        self.error = None

    def _load(self):
        if self._rec is None:
            import sherpa_onnx as s
            if self.ears:
                try:
                    d = self.ears
                    words = DATA_DIR / "racing-words.txt"
                    words.parent.mkdir(parents=True, exist_ok=True)
                    words.write_text("\n".join(RACING_WORDS) + "\n", encoding="utf-8")
                    self._rec = s.OfflineRecognizer.from_transducer(
                        encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
                        joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"), model_type="nemo_transducer",
                        decoding_method="modified_beam_search", hotwords_file=str(words), hotwords_score=2.0,
                        modeling_unit="bpe", bpe_vocab=str(d / "bpe.vocab"), num_threads=THREADS)
                    return self._rec
                except Exception as e:           # she can still listen the lighter way
                    print(f"! listening pack: {e}")
                    self.ears = None
            d = self.pack / "listen"
            self._rec = s.OfflineRecognizer.from_moonshine(
                preprocessor=str(d / "preprocess.onnx"), encoder=str(d / "encode.int8.onnx"),
                uncached_decoder=str(d / "uncached_decode.int8.onnx"),
                cached_decoder=str(d / "cached_decode.int8.onnx"),
                tokens=str(d / "tokens.txt"), num_threads=THREADS)
        return self._rec

    def warm(self) -> None:
        """Load it now, so the first question doesn't wait for it."""
        if self.ears:
            threading.Thread(target=self._warm, daemon=True).start()

    def _warm(self) -> None:
        with self._loading:
            try:
                self._load()
            except Exception as e:
                print(f"! engineer listening: {e}")

    def unload(self) -> None:
        """The coach is off: give back the memory the big one uses."""
        if self.ears:
            self._rec = None

    @property
    def listening(self) -> bool:
        return self._held

    def press(self) -> None:
        with self._cv:
            if self._held:
                return
            self._held = True
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="listen", daemon=True)
                self._thread.start()
            self._cv.notify_all()

    def release(self) -> None:
        with self._cv:
            self._held = False
            self._cv.notify_all()

    def words(self) -> str | None:
        """What was said, once per press. "" means nothing could be made out."""
        return self._results.pop(0) if self._results else None

    def understand(self, pcm: bytes) -> str:
        import numpy as np
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        if len(x) < MIC_RATE * MIN_TALK_S or np.abs(x).max() < 0.003:
            return ""
        x = x / np.abs(x).max() * 0.9
        with self._loading:
            rec = self._load()
        st = rec.create_stream()
        st.accept_waveform(MIC_RATE, x)
        rec.decode_stream(st)
        return st.result.text.strip()

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._held:
                    self._cv.wait()
            try:
                self.mic.open()
                self.error = None
                with self._cv:
                    self._cv.wait_for(lambda: not self._held, timeout=MAX_TALK_S)
                    self._held = False
                time.sleep(0.15)               # the end of the last word
                self._results.append(self.understand(self.mic.close()))
            except Exception as e:
                self._held = False
                self.error = "I can't hear your mic"
                print(f"! engineer mic: {e}")
                try:
                    self.mic.close()
                except Exception:
                    pass


def check() -> int:
    """SimNight.exe --voice-check: is everything here for the natural voice?"""
    import sherpa_onnx
    print(f"  speech engine {sherpa_onnx.__version__}")
    try:
        import sounddevice as sd              # only for the microphone, which the friends' app doesn't have
        print(f"  sound {sd.get_portaudio_version()[1]}")
    except ImportError:
        print("  no microphone support")
    pack = pack_dir()
    print(f"  voice pack: {pack or 'not installed'}")
    if not pack:
        return 0
    line = "Okay, box this lap, box this lap, and we'll put in thirty one litres of fuel."
    t = time.monotonic()
    ears = Listener(pack)
    sp = Speaker(pack, radio=False, ears=ears)
    x, rate = sp.make(line)
    t2 = time.monotonic()
    heard = ears.understand(to_mic(x, rate))
    print(f"  spoke {len(x) / rate:.1f}s of speech in {t2 - t:.1f}s, heard back: {heard}")
    big = ears_dir()
    print(f"  listening pack: {big or 'not installed'}")
    if big:
        lis = Listener(pack, ears=big)
        t = time.monotonic()
        lis._load()
        t2 = time.monotonic()
        again = lis.understand(to_mic(x, rate))
        print(f"  listening pack loaded in {t2 - t:.1f}s, took {time.monotonic() - t2:.1f}s, understood: {again}")
        if not lis.ears or clear(line, again) != 1.0:
            return 1
    return 0 if clear(line, heard) == 1.0 else 1


def available() -> bool:
    return sys.platform == "win32" and pack_dir() is not None
