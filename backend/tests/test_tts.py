import base64
import os
import unittest
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"

from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app import speech_engine


class TtsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.payload = {"text": "  Привет,\n мир!  ", "voice": speech_engine.AUTO, "rate": 1.2}
        self.boundaries = [
            {"text": "Привет,", "start": 0.0, "duration": 0.6},
            {"text": "мир!", "start": 0.6, "duration": 0.4},
        ]
        self.patcher = patch("backend.app.speech_engine.synthesize", return_value=(b"RIFFfakeWAVE", self.boundaries))
        self.synth = self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_narration_returns_wav_and_boundaries(self):
        response = self.client.post("/api/tts/narration", json=self.payload)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(base64.b64decode(result["audio"]), b"RIFFfakeWAVE")
        self.assertEqual(result["boundaries"], self.boundaries)
        self.assertEqual(result["mime_type"], "audio/wav")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.synth.assert_called_once_with("Привет, мир!", speech_engine.AUTO, 1.2)

    def test_audio_endpoint_returns_wav(self):
        response = self.client.post("/api/tts/speech", json=self.payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertEqual(response.content, b"RIFFfakeWAVE")

    def test_voice_list_is_local_and_bilingual(self):
        response = self.client.get("/api/tts/voices")
        self.assertEqual(response.status_code, 200)
        self.assertEqual({voice["id"] for voice in response.json()}, set(speech_engine.VOICE_IDS))

    def test_missing_models_is_actionable(self):
        self.synth.side_effect = speech_engine.VoiceNotReady("Установите голоса")
        response = self.client.post("/api/tts/narration", json=self.payload)
        self.assertEqual(response.status_code, 409)
        self.assertIn("Установите голоса", response.json()["detail"])

    def test_provider_failure_is_a_service_error(self):
        self.synth.side_effect = RuntimeError("unavailable")
        self.assertEqual(self.client.post("/api/tts/narration", json=self.payload).status_code, 503)

    def test_unknown_voice_and_whitespace_are_rejected(self):
        for payload in [dict(self.payload, voice="unknown"), dict(self.payload, text=" \n ")]:
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/tts/narration", json=payload).status_code, 400)
        self.synth.assert_not_called()

    def test_text_and_speed_limits_are_validated(self):
        for payload in [dict(self.payload, text="x" * 3001), dict(self.payload, rate=2)]:
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/tts/narration", json=payload).status_code, 422)


if __name__ == "__main__":
    unittest.main()
