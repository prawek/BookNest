import io, wave, unittest
from unittest.mock import patch
from backend.app import speech_engine as engine

class VoiceTests(unittest.TestCase):
    def test_mixed(self):
        with patch.object(engine,'render_pcm',return_value=bytes(48000)) as render:
            data, marks = engine.synthesize("Как дела? All good!", engine.AUTO)
        self.assertEqual([x.args[1] for x in render.call_args_list], ['kseniya','lj'])
        with wave.open(io.BytesIO(data)) as wav:
            self.assertEqual((wav.getframerate(),wav.getnframes()),(24000,48000))
        self.assertAlmostEqual(marks[2]["start"],1)
    def test_grouping(self):
        self.assertEqual(engine.groups('Hello. Nice! Привет.', engine.AUTO),[['lj','Hello. Nice!'],['kseniya','Привет.']])
    def test_no_unknown_profiles(self):
        with self.assertRaises(engine.VoiceNotReady):
            engine.synthesize('Hello','unknown')

    def test_tokenizer(self):
        from backend.app.silero import encode, SYMBOLS
        for profile,lang,word in [('kseniya','ru','Ёж'),('aidar','ru','Текст'),('lj','en','Read')]:
            ids = next(encode(word,profile))
            self.assertEqual(''.join(SYMBOLS[lang][i] for i in ids),word.lower()+'.~')
            self.assertTrue(all(len(seq)<=102 for seq in encode((word+' ')*120,profile)))

    def test_process_protocol_and_language_switch(self):
        import subprocess, sys
        real = subprocess.Popen
        code = """import sys
for line in sys.stdin.buffer:
    sys.stdout.buffer.write(bytes([2,0,0,0,1,2]))
    sys.stdout.buffer.flush()
"""
        def launch(args,**kw):
            return real([sys.executable,'-c',code],**kw)
        self.addCleanup(engine.shutdown)
        with patch('backend.app.silero.exceptions',return_value={'тест':(1,-1)}), patch('subprocess.Popen',side_effect=launch) as children:
            for lang in ['kseniya','kseniya','lj']:
                self.assertEqual(engine.render_pcm('Тест' if lang!='lj' else 'Test',lang,1),bytes([1,2]))
            self.assertEqual(children.call_count,2)

    def test_v5_tones(self):
        from backend.app.silero import tone
        self.assertEqual([tone(t) for t in ['тихо.', 'где он?', 'идём?', 'чай или кофе?', 'это ты, да?', 'беги!']],list(range(6)))

    def test_v5_stress(self):
        from backend.app.silero import stressed
        with patch('backend.app.silero.exceptions',return_value={'идет':(2,2)}):
            self.assertEqual(stressed('идет ёж, зам+ок.',None),'ид+ёт +ёж, зам+ок.')
