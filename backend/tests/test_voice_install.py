import hashlib
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from backend.app import silero as s


class InstallTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        digest = hashlib.sha256(b'cached').hexdigest()
        self.enterContext(patch.multiple(s, ROOT=self.root, PACKAGES={'lj': ('v3_en.pt',digest)}))
        self.tmp = self.root/'v3_en.pt.part'
        self.tmp.write_bytes(b'cached')
        self.download = self.enterContext(patch.object(s,'urlopen',side_effect=AssertionError))

    def ready_output(self):
        with zipfile.ZipFile(s.model_path('lj'),'w') as archive:
            archive.writestr('model','test')

    def test_locked_after_success(self):
        self.ready_output()
        with patch.object(Path,'unlink',side_effect=PermissionError('WinError 32')), patch.object(s.subprocess,'run') as worker:
            s.install()
            worker.assert_not_called()
        self.assertTrue(self.tmp.exists())
        s.install()
        self.assertFalse(self.tmp.exists())

    def test_resume_cached(self):
        def convert(*args,**kwargs):
            self.assertTrue(self.tmp.exists())
            self.ready_output()
        with patch.object(s.subprocess,'run',side_effect=convert) as worker:
            s.install()
            worker.assert_called_once()
        self.assertFalse(self.tmp.exists())

    def test_export_failure_preserves_download(self):
        with patch.object(s.subprocess,'run',side_effect=subprocess.CalledProcessError(1,'convert')):
            with self.assertRaises(subprocess.CalledProcessError):
                s.install()
        self.assertEqual(self.tmp.read_bytes(),b'cached')
