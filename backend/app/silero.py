"""Silero V5.6 Russian and V3 English. No inference-time network access."""
import os, hashlib, json
from functools import lru_cache
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile
from urllib.request import urlopen

ROOT = Path(os.getenv('BOOKNEST_VOICE_DIR',Path(__file__).resolve().parents[2]/'voices'))
SPEAKERS = {'xenia':4,'eugene':3,'baya':1,'kseniya':2,'aidar':0}
LANGS = {**dict.fromkeys(SPEAKERS,'ru'),'lj':'en'}
ABC = '_~|!+,-.:;?абвгдежзийклмнопрстуфхцчшщъыьэюяё–… '
SYMBOLS = {'ru':'_~абвгдеёжзийклмнопрстуфхцчшщъыьэюя +-.,!?…:;–',
           'en':"_~abcdefghijklmnopqrstuvwxyz .,!?':;-"}

def model_path(profile):
    if profile not in LANGS:
        raise ValueError('Unknown voice')
    return ROOT / ('v5_6_ru.jit' if profile in SPEAKERS else 'v3_en.jit')

PACKAGES = {
    'kseniya': ('v5_6_ru.pt','04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e'),
    'lj': ('v3_en.pt','02b71034d9f13bc4001195017bac9db1c6bb6115e03fea52983e8abcff13b665'),
}

def ready(profile):
    path = model_path(profile)
    if not zipfile.is_zipfile(path):
        return False
    if profile in SPEAKERS:
        if not zipfile.is_zipfile(str(path)+'.acc'):
            return False
        try:
            values = json.loads((ROOT/'exc.json').read_text(encoding='utf8'))
            return isinstance(values,dict) and bool(values)
        except (OSError,ValueError):
            return False
    return True

def verified(path,digest):
    if not path.is_file():
        return False
    with path.open('rb') as src:
        return hashlib.file_digest(src,'sha256').hexdigest()==digest

def convert(profile):
    # PackageImporter can retain file handles until interpreter shutdown.
    name,digest = PACKAGES[profile]
    tmp = ROOT / (name+'.part')
    if not verified(tmp,digest):
        raise ValueError('Unexpected model checksum: '+name)
    import torch
    path = model_path(profile)
    package = torch.package.PackageImporter(str(tmp)).load_pickle('tts_models','model')
    if profile in SPEAKERS:
        package = package.packages[0]
        if package.symbols != ABC:
            raise ValueError('Unexpected alphabet')
        accent = package.accentor.accentor
        acc = Path(str(path)+'.acc.new')
        torch.jit.save(accent.model,str(acc))
        acc.replace(str(path)+'.acc')
        exc = ROOT/'exc.json.new'
        exc.write_text(json.dumps(accent.exceptions,ensure_ascii=False),encoding='utf8')
        exc.replace(ROOT/'exc.json')
    else:
        package.unpack_q_model()
    output = Path(str(path)+'.new')
    torch.jit.save(package.models[0] if profile in SPEAKERS else package.model,str(output))
    output.replace(path)

def install():
    ROOT.mkdir(parents=True,exist_ok=True)
    for profile,(name,digest) in PACKAGES.items():
        tmp = ROOT / (name+'.part')
        if not ready(profile):
            if not verified(tmp,digest):
                print('Downloading',name,flush=True)
                url = f'https://models.silero.ai/models/tts/{LANGS[profile]}/{name}'
                with urlopen(url,timeout=180) as src, tmp.open('wb') as out:
                    shutil.copyfileobj(src,out)
            print('Converting',name,flush=True)
            subprocess.run([sys.executable,'-m','backend.app.silero','convert',profile],
                           check=True,env={**os.environ,'BOOKNEST_VOICE_DIR':str(ROOT.resolve())})
            if not ready(profile):
                raise RuntimeError('Incomplete voice: '+name)
        print('Ready',name,flush=True)
        # Only clean up after successful export and worker exit, even on retry.
        try:
            tmp.unlink(missing_ok=True)
        except OSError as error:
            print(f'Warning: temporary file retained: {error}',file=sys.stderr)

@lru_cache(maxsize=1)
def exceptions():
    return json.loads((ROOT/'exc.json').read_text(encoding='utf8'))

def stressed(text,child):
    words = re.findall(r'[а-яё+]+',text)
    unknown = list(dict.fromkeys(w for w in words if '+' not in w and 'ё' not in w and w not in exceptions()))
    predictions = {}
    if unknown:
        child.stdin.write(('ACC '+' '.join(unknown)+'\n').encode())
        child.stdin.flush()
        values = list(map(int,child.stdout.readline(4096).split()))
        n = len(unknown)
        if len(values)!=2*n:
            raise ValueError('Missing accent predictions')
        predictions = dict(zip(unknown,zip(values[:n],values[n:])))
    def restore(match):
        w = match[0]
        if '+' in w:
            return w
        vowels = [i for i,c in enumerate(w) if c in 'ауоыиэяюёе']
        if not vowels:
            return w
        if 'ё' in w:
            idx = yo = w.index('ё')
        elif w in exceptions():
            idx,yo = exceptions()[w]
        else:
            stress,y = predictions[w]
            idx = vowels[0] if len(vowels)==1 else vowels[stress] if 0<=stress<len(vowels) else -1
            es = [i for i,c in enumerate(w) if c=='е']
            yo = es[y-1] if 0<y<=len(es) else -1
        if idx<0 or idx>=len(w):
            return w
        if idx==yo:
            w = w[:idx]+'ё'+w[idx+1:]
        return w[:idx]+'+'+w[idx:]
    return re.sub(r'[а-яё+]+',restore,text)

def tone(sentence):
    if '?' not in sentence:
        return 5 if '!' in sentence else 0
    if re.search(r', *(правда|да|не так ли|верно) *[?]',sentence):
        return 4
    if ' или ' in sentence:
        return 3
    if re.search(r'\b(кто|что|как|где|куда|когда|почему|зачем|откуда|сколько|како[йея]|чем|кому|кого|чего|чей)\b',sentence):
        return 1
    return 2

def requests(text,profile,child):
    for ids in encode(text,profile):
        lang = LANGS[profile]
        phrase = ''.join(SYMBOLS[lang][n] for n in ids[:-1])
        if lang=='ru':
            tokens = []
            for part in re.split(r'(?<=[.!?…])(?= )',phrase):
                t = tone(part)
                tokens.extend((ABC.index(c),t) for c in stressed(part,child))
            tokens = [(ABC.index('|'),tokens[0][1]),*tokens,(ABC.index('~'),tokens[-1][1])]
            yield f'RU {SPEAKERS[profile]}||'+' '.join(f'{i} {t}' for i,t in tokens)
        else:
            clean = re.sub(r'[^a-z1-9 -]', '', phrase)
            yield f'EN 0|{phrase}|{clean}'

def encode(text, profile):
    lang = LANGS[profile]
    symbols = SYMBOLS[lang]
    if re.search(r'\d',text):
        from num2words import num2words
        text = re.sub(r'\d+',lambda m: num2words(int(m[0]),lang=lang) if len(m[0])<10 else
                      ' '.join(num2words(int(c),lang=lang) for c in m[0]),text)
    if lang=='en':
        text = text.replace('’',"'").replace('…','.').replace('—','-').replace('–','-')
    text = ''.join(c if c in symbols[2:] else ' ' for c in text.lower().replace('—','–'))
    text = ' '.join(text.split())
    if len(text)>1200:
        raise ValueError('Number expansion too long')
    limit = 68 if lang=='ru' else 38
    while text:
        end = len(text)
        if end>limit:
            end = max((i+1 for i,c in enumerate(text[:limit]) if c in '.!?…'),default=0)
            end = end or max((i+1 for i,c in enumerate(text[:limit]) if c in ',;:' and i>=limit//2),default=0)
            end = end or max(0,text.rfind(' ',0,limit+1)) or limit
        part,text = text[:end].strip(), text[end:].lstrip()
        if not any(c.isalpha() for c in part):
            continue
        if part[-1] not in '.!?,;…:' and (not text or lang=='en'):
            part += '.'
        yield [symbols.index(c) for c in part+'~']

def python_worker(profile):
    import torch
    torch.set_num_threads(1)
    model = torch.jit.load(str(model_path(profile)),map_location='cpu').eval()
    with torch.no_grad(), torch.jit.optimized_execution(False):
        for line in sys.stdin.buffer:
            if line.startswith(b'ACC '):
                if not hasattr(python_worker,'accent'):
                    python_worker.accent = torch.jit.load(str(model_path(profile))+'.acc')
                values = []
                for logits in python_worker.accent(line.decode().split()[1:]):
                    probs,idx = logits.softmax(1).max(1)
                    values.extend(idx.masked_fill(probs<=.5,-1).tolist())
                print(*values,flush=True)
                continue
            speaker, phrase, clean = line.decode().rstrip('\r\n').split('|')
            sp = torch.tensor([int(speaker[3:])])
            if profile in SPEAKERS:
                pairs = torch.tensor(list(map(int,clean.split()))).reshape(-1,2).T
                seq,kind = pairs[0:1],pairs[1:2]
                rates = torch.ones_like(seq,dtype=torch.float)
                wav = model(seq,sp,24000,{},rates,rates,None,None,'cpu',-1,False,kind,torch.zeros_like(seq))[0].flatten()
            else:
                wav = model([phrase],[clean],[None],[1.],[1.],sp,24000,'cpu')[0].flatten()
            pcm = (wav.clamp(-1,1)*32767).short().numpy().astype('<i2').tobytes()
            sys.stdout.buffer.write(len(pcm).to_bytes(4,'little')+pcm)
            sys.stdout.buffer.flush()

if __name__ == '__main__':
    if sys.argv[1]=='install':
        install()
    elif sys.argv[1]=='convert':
        convert(sys.argv[2])
    else:
        python_worker(sys.argv[1])
