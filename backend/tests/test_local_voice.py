import io
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend.app import piper_speech as piper


class LocalVoiceTests(unittest.TestCase):
    def test_bilingual_auto_and_manual_voice(self):
        self.assertEqual(piper.select_voice("Русский текст", piper.AUTO), piper.RU)
        self.assertEqual(piper.select_voice("English text", piper.AUTO), piper.EN)
        self.assertEqual(piper.select_voice("123", piper.AUTO, piper.EN), piper.EN)
        self.assertEqual(piper.select_voice("English", piper.RU), piper.RU)

    def test_synthesis_combines_real_wav_frames_across_languages(self):
        chunk = SimpleNamespace(sample_rate=22050, sample_width=2, sample_channels=1,
                                audio_int16_bytes=b"\x00\x01" * 22050)
        model = Mock()
        model.synthesize.return_value = [chunk]
        with patch.object(piper, "piper_api", return_value=(Mock(), Mock())), \
             patch.object(piper, "load_voice", return_value=model) as load:
            audio, boundaries = piper.synthesize("Привет мир! Hello world.", piper.AUTO)
        self.assertEqual([call.args[0] for call in load.call_args_list], [piper.RU, piper.EN])
        with wave.open(io.BytesIO(audio), "rb") as wav:
            self.assertEqual(wav.getframerate(), 22050)
            self.assertEqual(wav.getnframes(), 44100)
            self.assertEqual(wav.readframes(1), b"\x00\x01")
        self.assertEqual([b["text"] for b in boundaries], ["Привет", "мир!", "Hello", "world."])
        self.assertAlmostEqual(boundaries[2]["start"], 1.0)
        self.assertAlmostEqual(boundaries[-1]["start"] + boundaries[-1]["duration"], 2.0)

    def test_missing_model_never_triggers_download(self):
        with patch.object(piper, "model_present", return_value=False), \
             patch.object(piper, "urlopen") as download, patch.dict(piper._models, {}, clear=True):
            with self.assertRaises(piper.VoiceNotReady):
                piper.load_voice(piper.RU)
            download.assert_not_called()


if __name__ == "__main__":
    unittest.main()

class SileroTests(unittest.TestCase):
    def test_silero_mixed(self):
        silero = piper.silero_ru
        with patch.object(silero,'pcm',return_value=b'\0'*48000) as ru, patch.object(silero,'english_pcm',return_value=b'\0'*24000) as en:
            data, marks = piper.synthesize("Как дела? All good!", "silero56-xenia")
        ru.assert_called_once_with("Как дела?", "xenia", 1.0)
        en.assert_called_once_with("All good!", 1.0)
        with wave.open(io.BytesIO(data)) as wav:
            self.assertEqual((wav.getframerate(),wav.getnframes()),(24000,36000))
        self.assertAlmostEqual(marks[2]["start"],1)
        self.assertEqual(len(silero.IDS),5)

    def test_long_sentence(self):
        parts = list(piper.silero_ru.parts("слово " * 200))
        self.assertTrue(all(len(part)<=400 for part in parts))
        self.assertEqual(sum(part.count("слово") for part in parts),200)
