import os, unittest, subprocess
from unittest.mock import patch
os.environ.setdefault('DATABASE_URL','sqlite://')
from fastapi.testclient import TestClient
from backend.app import main, tts_routes as t

class Isolation(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(main.app)
        self.payload=dict(text='Книга',voice='kseniya',rate=1)
    def test_child_failure_then_recovery(self):
        with patch('subprocess.Popen',side_effect=t.speech_engine.VoiceNotReady('stopped')):
            self.assertEqual(self.client.post('/api/tts/narration',json=self.payload).status_code,409)
        self.assertEqual(self.client.get('/api/health').status_code,200)
        with patch.object(t.speech_engine,'render_pcm',return_value=bytes(3200)):
            self.assertEqual(self.client.post('/api/tts/narration',json=self.payload).status_code,200)
    def test_full_queue(self):
        with t.slots, t.slots:
            self.assertEqual(self.client.post('/api/tts/speech',json=self.payload).status_code,409)
            self.assertEqual(self.client.get('/api/health').status_code,200)
