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


def load(language="ru"):
    from . import speech_engine as base
    global _model, _language
    with _lock:
        if _language != language:
            _model = None
            _language = None
            import gc
            gc.collect()
        if _model is None:
            path = PATH if language == "ru" else EN_PATH
            if not path.is_file():
                raise base.VoiceNotReady("Запустите setup_booknest.bat для установки Silero v5.6 RU.")
            import torch
            torch.set_num_threads(max(1, int(os.environ.get("BOOKNEST_TTS_THREADS", "1"))))
            model = torch.package.PackageImporter(str(path)).load_pickle("tts_models", "model")
            model.to(torch.device("cpu"))
            _model = model
            _language = language
        return _model


def install(path=PATH, url=URL):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not zipfile.is_zipfile(path):
        partial = path.with_suffix(".part")
        try:
            print("Downloading Silero v5.6 RU", flush=True)
            with urlopen(url, timeout=120) as src, partial.open("wb") as target:
                shutil.copyfileobj(src, target)
            if not zipfile.is_zipfile(partial):
                raise ValueError("Incomplete Silero model")
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)


def parts(sentence):
    while len(sentence) > 400:
        end = sentence.rfind(" ", 0, 401)
        if end <= 0:
            end = 400
        yield sentence[:end]
        sentence = sentence[end:].lstrip()
    if sentence:
        yield sentence


def pcm(sentence, speaker, rate, language="ru"):
    import numpy as np
    import torch
    from num2words import num2words
    model = load(language)
    sentence = re.sub(r"\d+", lambda m: num2words(int(m[0]), lang=language) if len(m[0]) < 13
                      else " ".join(num2words(int(d), lang=language) for d in m[0]), sentence)
    with torch.inference_mode():
        audio = np.concatenate([model.apply_tts(text=part, speaker=speaker, sample_rate=24000)
                                .detach().cpu().numpy().reshape(-1) for part in parts(sentence)])
    if rate != 1:
        audio = np.interp(np.arange(0, len(audio), rate), np.arange(len(audio)), audio)
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


EN_PATH = PATH.with_name("v3_en.pt")
EN_URL = "https://models.silero.ai/models/tts/en/v3_en.pt"
_language = None

def english_pcm(sentence, rate):
    return pcm(sentence, "en_0", rate, language="en")

def render(text, voice, rate, wav):
    from . import speech_engine as base
    wav.setframerate(24000)
    boundaries = []
    previous = "ru"
    for sentence in base.sentence_parts(text):
        if not re.search(r"\w", sentence):
            continue
        ru = len(re.findall(r"[А-Яа-яЁё]", sentence))
        en = len(re.findall(r"[A-Za-z]", sentence))
        if ru or en:
            previous = "ru" if ru >= en else "en"
        data = (english_pcm(sentence, rate) if previous == "en"
                else pcm(sentence, IDS[voice], rate))
        if not data:
            raise RuntimeError("Empty audio")
        boundaries.extend(base.approximate_boundaries(sentence, wav.getnframes()/24000, len(data)/48000))
        wav.writeframesraw(data)
    return boundaries


if __name__ == "__main__":
    install()
    install(EN_PATH, EN_URL)
