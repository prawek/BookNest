import base64
import logging
import re
import threading
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from . import speech_engine
from .schemas import TtsSpeechIn, TtsVoiceOut, TtsNarrationOut, TtsWordBoundaryOut

router = APIRouter()
slots = threading.BoundedSemaphore(2)

@router.get("/api/tts/voices", response_model=list[TtsVoiceOut])
def tts_voices():
    return speech_engine.VOICES


async def synthesize_speech(payload: TtsSpeechIn) -> tuple[bytes, list[TtsWordBoundaryOut]]:
    if payload.voice not in speech_engine.VOICE_IDS:
        raise HTTPException(status_code=400, detail="Неизвестный голос")
    text = re.sub(r"\s+", " ", payload.text).strip()
    if not text:
        raise HTTPException(status_code=400, detail="Нет текста для озвучивания")
    if len(text) > 600:
        raise HTTPException(400, "Слишком длинный фрагмент")
    if not slots.acquire(blocking=False):
        raise HTTPException(409, "Диктор занят. Подождите и нажмите «Продолжить».")
    try:
        audio, boundaries = await run_in_threadpool(speech_engine.synthesize, text, payload.voice, payload.rate)
        return audio, [TtsWordBoundaryOut(**word) for word in boundaries]
    except HTTPException:
        raise
    except speech_engine.VoiceNotReady as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logging.getLogger(__name__).exception("RHVoice synthesis failed")
        raise HTTPException(status_code=503, detail="Не удалось создать озвучку. Проверьте установку выбранной модели.") from exc
    finally:
        slots.release()


@router.post("/api/tts/speech")
async def tts_speech(payload: TtsSpeechIn):
    audio, _ = await synthesize_speech(payload)
    return Response(
        content=audio,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/api/tts/narration", response_model=TtsNarrationOut)
async def tts_narration(payload: TtsSpeechIn):
    audio, boundaries = await synthesize_speech(payload)
    return Response(
        content=TtsNarrationOut(audio=base64.b64encode(audio).decode("ascii"), boundaries=boundaries, mime_type="audio/wav").model_dump_json(),
        media_type="application/json",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


