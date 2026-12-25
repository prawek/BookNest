"""One bounded native speech process at a time, with no persistent model cache."""
import io
import re
import subprocess
import tempfile
import threading
import wave
from pathlib import Path

AUTO = 'anna'
VOICES = [dict(id=key, name=name, language=language, description='RHVoice', gender=gender)
          for key,name,language,gender in [
              ('anna','Анна','Русский','female'),
              ('aleksandr','Александр','Русский','male'),
              ('en_alan','Alan','English','male'),
              ('en_clb','CLB','English','female')]]
VOICE_IDS = {v['id'] for v in VOICES}
_lock = threading.Lock()
RATE = 16000
MAX_BYTES = 4 * 1024 * 1024

class VoiceNotReady(RuntimeError):
    pass

def groups(text, voice):
    ru = voice if not voice.startswith('en_') else AUTO
    en = voice[3:] if voice.startswith('en_') else 'alan'
    chosen = en if voice.startswith('en_') else ru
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

def render_pcm(text, profile, rate):
    import audioop
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'speech.wav'
        command = ['prlimit', '--as=201326592', '--fsize=4194304', '--cpu=12', '--',
                   'RHVoice-test', '-p', profile, '-o', str(path)]
        try:
            subprocess.run(command, input=(text+'\n').encode(), check=True,
                           timeout=40, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with wave.open(str(path), 'rb') as wav:
                if wav.getnchannels()!=1 or wav.getsampwidth()!=2:
                    raise ValueError('Unsupported WAV format')
                pcm = wav.readframes(MAX_BYTES//2)
                if not pcm:
                    raise ValueError('Empty audio')
                return audioop.ratecv(pcm, 2, 1, round(wav.getframerate()*rate), RATE, None)[0]
        except (OSError, ValueError, EOFError, wave.Error, subprocess.SubprocessError) as error:
            raise VoiceNotReady('Диктор не смог обработать фрагмент. Попробуйте другой голос или начните со следующего слова.') from error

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
        sample = 'Hello, world!' if voice['id'].startswith('en_') else 'Добрый день!'
        audio, marks = synthesize(sample,voice['id'])
        if not marks or not any(audio[44:]):
            raise RuntimeError('Voice smoke test failed: '+voice['id'])
        print('Voice OK:',voice['name'],len(audio))
