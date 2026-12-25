"""One reusable model process at a time."""
import io
import re
import subprocess
import sys, time, os, atexit
from .silero import requests, model_path
import threading
import wave
from pathlib import Path

AUTO = 'kseniya'
VOICES = [dict(id=key,name=name,language=language,description='Silero V3' if key=='en_lj' else 'Silero V5.6',gender='male' if key in ('aidar','eugene') else 'female')
          for key,name,language in [('xenia','Ксения (Xenia)','Русский'),('eugene','Евгений','Русский'),('baya','Бая','Русский'),(AUTO,'Ксения','Русский'),('aidar','Айдар','Русский'),('en_lj','en_0','English')]]
VOICE_IDS = {v['id'] for v in VOICES}
_lock = threading.Lock()
RATE = 24000
MAX_BYTES = 4 * 1024 * 1024

class VoiceNotReady(RuntimeError):
    pass

def groups(text, voice):
    ru = AUTO if voice == 'en_lj' else voice
    en = 'lj'
    chosen = en if voice == 'en_lj' else ru
    result = []
    for part in re.split(r'(?<=[.!?…])\s+', text):
        russian = len(re.findall('[а-яёА-ЯЁ]', part))
        english = len(re.findall('[a-zA-Z]', part))
        if russian or english:
            chosen = ru if russian >= english else en
        if result and result[-1][0] == chosen:
            result[-1][1] += ' ' + part
        else:
            result.append([chosen, part])
    return result

_child = None
_language = None

def shutdown():
    global _child, _language
    if _child is not None:
        if _child.poll() is None:
            _child.kill()
        _child.wait()
        _child.stdin.close()
        _child.stdout.close()
    _child = _language = None

atexit.register(shutdown)

def over_budget(pid):
    if sys.platform != 'linux':
        return False
    try:
        pages = int(Path(f'/proc/{pid}/statm').read_text().split()[1])
        if pages * os.sysconf('SC_PAGE_SIZE') > 300*1024**2:
            return True
        root = Path('/sys/fs/cgroup')
        limit = (root/'memory.max').read_text().strip()
        if limit != 'max':
            used = int((root/'memory.current').read_text())
            stats = dict(line.split() for line in (root/'memory.stat').read_text().splitlines())
            return used-int(stats.get('inactive_file',0)) > int(limit)-48*1024**2
    except (OSError,ValueError,IndexError):
        pass
    return False

def render_pcm(text, profile, rate):
    global _child, _language
    if _language != profile or _child is None or _child.poll() is not None:
        shutdown()
        binary = os.getenv('BOOKNEST_RUNNER')
        command = [binary,str(model_path(profile))] if binary else [sys.executable,'-m','backend.app.silero',profile]
        _child = subprocess.Popen(command,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            env={**os.environ,'MALLOC_MMAP_THRESHOLD_':'65536','MALLOC_TRIM_THRESHOLD_':'65536','OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1'})
        _language = profile
    child = _child
    done = threading.Event()
    reason = []
    def monitor():
        deadline = time.monotonic()+70
        while not done.wait(0.03):
            if time.monotonic()>deadline or over_budget(child.pid):
                reason.append('Диктор превысил лимит времени или памяти. Попробуйте короткий фрагмент.')
                child.kill()
                return
    watcher = threading.Thread(target=monitor,daemon=True)
    watcher.start()
    try:
        chunks = bytearray()
        for line in requests(text,profile,child):
            child.stdin.write((line+'\n').encode())
            child.stdin.flush()
            length = int.from_bytes(child.stdout.read(4),'little')
            if not 0<length<=MAX_BYTES-len(chunks):
                raise ValueError('Missing audio')
            data = child.stdout.read(length)
            if len(data)!=length:
                raise ValueError('Truncated audio')
            chunks.extend(data)
        source = RATE
        if source*rate!=RATE and chunks:
            import audioop
            return audioop.ratecv(bytes(chunks),2,1,round(source*rate),RATE,None)[0]
        return bytes(chunks) or bytes(1600)
    except (OSError,ValueError) as exc:
        shutdown()
        raise VoiceNotReady(reason[0] if reason else 'Ошибка Silero. Проверьте журнал сервера.') from exc
    finally:
        done.set()
        watcher.join()

def synthesize(text, voice, rate=1.0):
    if voice not in VOICE_IDS:
        raise VoiceNotReady('Неизвестный голос')
    with _lock:
        output = io.BytesIO()
        marks = []
        with wave.open(output, 'wb') as wav:
            wav.setparams((1,2,RATE,0,'NONE','not compressed'))
            for profile, part in groups(text, voice):
                if not re.search(r'\w',part):
                    continue
                pcm = render_pcm(part, profile, rate)
                if output.tell()+len(pcm)>MAX_BYTES:
                    raise VoiceNotReady('Слишком длинная запись. Выберите более короткий фрагмент.')
                position = wav.getnframes()/RATE
                tokens = part.split()
                unit = len(pcm)/(2*RATE*sum(len(t)+1 for t in tokens))
                for token in tokens:
                    duration = (len(token)+1)*unit
                    marks.append(dict(text=token, start=position, duration=duration))
                    position += duration
                wav.writeframesraw(pcm)
            if not marks:
                wav.writeframesraw(bytes(3200))
        return output.getvalue(), marks

if __name__ == '__main__':
    for voice in VOICES:
        sample = 'Hello, world!' if voice['id'].startswith('en_') else 'Добрый день! Как вам сегодняшняя погода?'
        audio, marks = synthesize(sample,voice['id'])
        if not marks or not any(audio[44:]):
            raise RuntimeError('Voice smoke test failed: '+voice['id'])
        print('Voice OK:',voice['name'],len(audio))
        shutdown()
        if sys.platform == 'linux':
            import resource
            print('Peak voice RSS KiB:',resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
