import io, wave, unittest
from unittest.mock import patch
from backend.app import speech_engine, silero_ru as silero

class SileroTests(unittest.TestCase):
    def test_silero_mixed(self):
        with patch.object(silero,'pcm',return_value=b'\0'*48000) as ru, patch.object(silero,'english_pcm',return_value=b'\0'*24000) as en:
            data, marks = speech_engine.synthesize("Как дела? All good!", "silero56-xenia")
        ru.assert_called_once_with("Как дела?", "xenia", 1.0)
        en.assert_called_once_with("All good!", 1.0)
        with wave.open(io.BytesIO(data)) as wav:
            self.assertEqual((wav.getframerate(),wav.getnframes()),(24000,36000))
        self.assertAlmostEqual(marks[2]["start"],1)
        self.assertEqual(len(silero.IDS),5)

    def test_long_sentence(self):
        parts = list(silero.parts("слово " * 200))
        self.assertTrue(all(len(part)<=400 for part in parts))
        self.assertEqual(sum(part.count("слово") for part in parts),200)
