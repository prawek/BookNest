"""Russian speech with a shared CPU model and offline inference."""
import os
import re
import shutil
import threading
import zipfile
from urllib.request import urlopen

from pathlib import Path

PATH = Path(os.environ.get("BOOKNEST_VOICE_DIR", Path(__file__).resolve().parents[2] / "voices")) / "v5_6_ru.pt"
URL = "https://models.silero.ai/models/tts/ru/v5_6_ru.pt"
SPEAKERS = ("xenia", "kseniya", "baya", "aidar", "eugene")
IDS = {"silero56-" + speaker: speaker for speaker in SPEAKERS}
VOICES = [dict(id=key, name=name.capitalize(), description="Silero v5.6 RU",
               language="Русский", gender="male" if name in ("aidar", "eugene") else "female")
          for key, name in IDS.items()]
_model = None
_lock = threading.Lock()


def load():
    from . import piper_speech as base
    global _model
    with _lock:
        if _model is None:
            if not PATH.is_file():
                raise base.VoiceNotReady("Запустите setup_booknest.bat для установки Silero v5.6 RU.")
            import torch
            torch.set_num_threads(min(4, os.cpu_count() or 1))
            model = torch.package.PackageImporter(str(PATH)).load_pickle("tts_models", "model")
            model.to(torch.device("cpu"))
            _model = model
        return _model


def install():
    PATH.parent.mkdir(parents=True, exist_ok=True)
    if not zipfile.is_zipfile(PATH):
        partial = PATH.with_suffix(".part")
        try:
            print("Downloading Silero v5.6 RU", flush=True)
            with urlopen(URL, timeout=120) as src, partial.open("wb") as target:
                shutil.copyfileobj(src, target)
            if not zipfile.is_zipfile(partial):
                raise ValueError("Incomplete Silero model")
            partial.replace(PATH)
        finally:
            partial.unlink(missing_ok=True)
    # Verify the actual installed runtime before completing setup.
    if not pcm("Привет! Как дела?", "xenia", 1):
        raise RuntimeError("Empty Silero audio")


def parts(sentence):
    while len(sentence) > 400:
        end = sentence.rfind(" ", 0, 401)
        if end <= 0:
            end = 400
        yield sentence[:end]
        sentence = sentence[end:].lstrip()
    if sentence:
        yield sentence


def pcm(sentence, speaker, rate):
    import numpy as np
    import torch
    from num2words import num2words
    model = load()
    sentence = re.sub(r"\d+", lambda m: num2words(int(m[0]), lang="ru") if len(m[0]) < 13
                      else " ".join(num2words(int(d), lang="ru") for d in m[0]), sentence)
    with torch.inference_mode():
        audio = np.concatenate([model.apply_tts(text=part, speaker=speaker, sample_rate=24000)
                                .detach().cpu().numpy().reshape(-1) for part in parts(sentence)])
    if rate != 1:
        audio = np.interp(np.arange(0, len(audio), rate), np.arange(len(audio)), audio)
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


def english_pcm(sentence, rate):
    from . import piper_speech as base
    import numpy as np
    _, config = base.piper_api()
    voice = base.load_voice(base.EN)
    raw = b"".join(chunk.audio_int16_bytes for chunk in
                   voice.synthesize(sentence, syn_config=config(length_scale=1 / rate)))
    samples = np.frombuffer(raw, dtype="<i2")
    if not samples.size:
        return b""
    return np.interp(np.arange(0, samples.size, base.SAMPLE_RATE / 24000),
                     np.arange(samples.size), samples).astype("<i2").tobytes()


def render(text, voice, rate, wav):
    from . import piper_speech as base
    wav.setframerate(24000)
    boundaries = []
    previous = base.select_voice(text, base.AUTO)
    for sentence in base.sentence_parts(text):
        if not re.search(r"\w", sentence):
            continue
        previous = base.select_voice(sentence, base.AUTO, previous)
        data = (english_pcm(sentence, rate) if previous == base.EN
                else pcm(sentence, IDS[voice], rate))
        if not data:
            raise RuntimeError("Empty audio")
        boundaries.extend(base.approximate_boundaries(sentence, wav.getnframes()/24000, len(data)/48000))
        wav.writeframesraw(data)
    return boundaries


if __name__ == "__main__":
    install()
