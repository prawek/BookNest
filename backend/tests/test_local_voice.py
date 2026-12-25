import io, wave, unittest
from unittest.mock import patch
from backend.app import speech_engine as engine

class VoiceTests(unittest.TestCase):
    def test_mixed(self):
        with patch.object(engine,'render_pcm',return_value=bytes(32000)) as render:
            data, marks = engine.synthesize("Как дела? All good!", "aleksandr")
        self.assertEqual([x.args[1] for x in render.call_args_list], ['aleksandr','alan'])
        with wave.open(io.BytesIO(data)) as wav:
            self.assertEqual((wav.getframerate(),wav.getnframes()),(16000,32000))
        self.assertAlmostEqual(marks[2]["start"],1)
    def test_grouping(self):
        self.assertEqual(engine.groups('Hello. Nice! Привет.', 'en_clb'),[['clb','Hello. Nice!'],['anna','Привет.']])
    def test_no_unknown_profiles(self):
        with self.assertRaises(engine.VoiceNotReady):
            engine.synthesize('Hello','unknown')
