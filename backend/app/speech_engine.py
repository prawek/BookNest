"""Serialized, lazy Silero inference; no model imports during web startup."""
import io
import re
import threading
import wave
from . import silero_ru

VOICES = silero_ru.VOICES
VOICE_IDS = set(silero_ru.IDS)
AUTO = 'silero56-xenia'
_lock = threading.Lock()

class VoiceNotReady(RuntimeError):
    pass

def sentence_parts(text):
    return [p.strip() for p in re.split(r'(?<=[.!?…])\s+', text) if p.strip()]

def approximate_boundaries(sentence, start, duration):
    tokens = re.findall(r'\S+', sentence)
    total = sum(len(t)+1 for t in tokens)
    result = []
    for token in tokens:
        length = duration * (len(token)+1) / total
        result.append(dict(text=token, start=start, duration=length))
        start += length
    return result

def synthesize(text, voice, rate=1.0):
    with _lock:
        output = io.BytesIO()
        with wave.open(output, 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            boundaries = silero_ru.render(text, voice, rate, wav)
        if not boundaries:
            raise VoiceNotReady('Нет слов для чтения.')
        return output.getvalue(), boundaries
