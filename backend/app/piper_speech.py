"""Offline neural narration. Downloads happen only in the explicit setup command."""
from __future__ import annotations

import io
import logging
import os
import re
import shutil
import threading
import wave
from pathlib import Path
from urllib.request import urlopen

log = logging.getLogger(__name__)
MODEL_DIR = Path(os.environ.get("BOOKNEST_VOICE_DIR", Path(__file__).resolve().parents[2] / "voices"))
RU = "ru_RU-denis-medium"
EN = "en_US-ljspeech-medium"
AUTO = "piper-auto"
VOICES = [
    {"id": AUTO, "name": "Автоматический язык", "language": "Русский / English", "description": "", "gender": "auto"},
    {"id": RU, "name": "Denis", "language": "Русский", "description": "", "gender": "male"},
    {"id": EN, "name": "LJ Speech", "language": "English", "description": "", "gender": "female"},
]
from . import silero_ru

VOICE_IDS = {v["id"] for v in VOICES} | set(silero_ru.IDS)
MODELS = (RU, EN)
SAMPLE_RATE = 22050
_models = {}
_load_lock = threading.Lock()
_synthesis_lock = threading.Lock()


class VoiceNotReady(RuntimeError):
    pass


def model_present(model: str) -> bool:
    weight = MODEL_DIR / f"{model}.onnx"
    config = MODEL_DIR / f"{model}.onnx.json"
    return weight.is_file() and weight.stat().st_size > 1_000_000 and config.is_file()


def piper_api():
    try:
        from piper_tts import PiperVoice, SynthesisConfig
    except ImportError:
        try:
            from piper import PiperVoice, SynthesisConfig
        except ImportError as exc:
            raise VoiceNotReady("Установите зависимости BookNest (piper-tts) и подготовьте голоса.") from exc
    return PiperVoice, SynthesisConfig


def load_voice(model: str):
    with _load_lock:
        if model not in _models:
            if not model_present(model):
                raise VoiceNotReady("Голоса не подготовлены. Выполните в каталоге BookNest: python -m backend.app.piper_speech --download")
            PiperVoice, _ = piper_api()
            _models[model] = PiperVoice.load(str(MODEL_DIR / f"{model}.onnx"), use_cuda=False)
        return _models[model]


def prewarm():
    """Load both models once at backend startup; absent weights never block the app."""
    if silero_ru.PATH.is_file():
        try:
            silero_ru.load()
        except Exception:
            log.exception("Silero startup failed")
    for model in MODELS:
        if model_present(model):
            try:
                load_voice(model)
            except Exception:
                log.exception("Failed to load local voice %s", model)


def select_voice(text: str, choice: str, previous: str = RU) -> str:
    if choice != AUTO:
        return choice
    ru = len(re.findall(r"[А-Яа-яЁё]", text))
    en = len(re.findall(r"[A-Za-z]", text))
    return (RU if ru >= en else EN) if ru or en else previous


def sentence_parts(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?…])\s+", text) if part.strip()]


def approximate_boundaries(sentence: str, start: float, duration: float) -> list[dict]:
    """Piper has no reliable word timing; distribute the measured sentence duration."""
    tokens = re.findall(r"\S+", sentence)
    weights = [max(1, len(token)) + 1 for token in tokens]
    total = sum(weights)
    result = []
    position = start
    for token, weight in zip(tokens, weights):
        length = duration * weight / total
        result.append({"text": token, "start": position, "duration": length})
        position += length
    return result


def synthesize(text: str, voice: str, rate: float = 1.0) -> tuple[bytes, list[dict]]:
    # Serialize CPU inference so speculative requests cannot saturate the machine.
    with _synthesis_lock:
        if voice in silero_ru.IDS:
            output = io.BytesIO()
            with wave.open(output, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                boundaries = silero_ru.render(text, voice, rate, wav)
            if not boundaries:
                raise VoiceNotReady("Нет слов для чтения в этом фрагменте.")
            return output.getvalue(), boundaries
        _, SynthesisConfig = piper_api()
        config = SynthesisConfig(length_scale=1.0 / rate)
        output = io.BytesIO()
        boundaries = []
        sample_count = 0
        previous = select_voice(text, voice)
        with wave.open(output, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            for sentence in sentence_parts(text):
                previous = select_voice(sentence, voice, previous)
                model = load_voice(previous)
                start = sample_count
                for chunk in model.synthesize(sentence, syn_config=config):
                    if (chunk.sample_rate, chunk.sample_width, chunk.sample_channels) != (SAMPLE_RATE, 2, 1):
                        raise RuntimeError("Unexpected local voice audio format")
                    pcm = chunk.audio_int16_bytes
                    wav.writeframesraw(pcm)
                    sample_count += len(pcm) // 2
                if sample_count > start:
                    boundaries.extend(approximate_boundaries(sentence, start / SAMPLE_RATE, (sample_count - start) / SAMPLE_RATE))
        if not sample_count:
            raise RuntimeError("Piper returned no audio")
        return output.getvalue(), boundaries


def download_models():
    """Explicit, one-time installation step, never called while reading."""
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for model in MODELS:
        language, name, quality = model.split("-")
        base = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{language.split('_')[0]}/{language}/{name}/{quality}/"
        for filename, min_size in [(f"{model}.onnx", 1_000_000), (f"{model}.onnx.json", 100), ("MODEL_CARD", 10)]:
            target = MODEL_DIR / (f"{model}.MODEL_CARD" if filename == "MODEL_CARD" else filename)
            if target.is_file() and target.stat().st_size >= min_size:
                continue
            print(f"Downloading {filename} into {MODEL_DIR}", flush=True)
            partial = target.with_suffix(target.suffix + ".part")
            try:
                with urlopen(base + filename + "?download=true", timeout=90) as response, partial.open("wb") as file:
                    shutil.copyfileobj(response, file)
                if partial.stat().st_size < min_size:
                    raise RuntimeError(f"Incomplete file: {filename}")
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
    print("Both local voices are installed. Run BookNest normally.", flush=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", required=True)
    parser.parse_args()
    download_models()
