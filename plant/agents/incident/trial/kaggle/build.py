"""캐글에서 돌릴 비교 시험 노트북을 만든다. 시험 코드는 `trial/`의 파일을 그대로 옮겨 담는다(따로 고치지 않는다).

    cd plant/agents/incident; uv run python trial/kaggle/build.py

캐글은 외부 서비스다. 담는 것은 꾸민 사고와 시험 코드뿐이고, 키·실습망 기록·실제 자료는 담지 않는다.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
AGENT = HERE.parent.parent
OUT = HERE / "gemma4_31b.ipynb"
FILES = {"trial/world.py": "trial/world.py", "trial/compare.py": "trial/compare.py", "trial/gemini.py": "trial/gemini.py", "trial/local.py": "trial/local.py",
         "incident/judge.py": "incident/judge.py", "incident/__init__.py": "incident/__init__.py"}

INTRO = """# 사내 모델 후보로 경보 조사하기: Gemma 4 31B

꾸민 사고 12건을 `Gemma 4 31B`(4비트)가 조사한다. 도구·지시·채점은 Gemini와 3B 모델을 잰 것과 같다.

**돌리기 전에** 오른쪽 설정에서
1. Accelerator: **GPU T4 x2**
2. Internet: **On**
3. 노트북은 **Private**로 둔다

그다음 **Save Version → Save & Run All (Commit)**. 창을 닫아도 계속 돈다(화면에서 직접 돌리면 20분 동안 손대지 않을 때 끊긴다).

끝나면 Output에서 **`gemma4_31b.jsonl`** 과 **`gemma4_31b.txt`** 를 내려받는다. 시간이 모자라 덜 끝났으면 그 Output을 Input으로 붙이고 다시 돌리면 이어서 한다.

자료는 모두 꾸민 것이다. 실제 회사 자료나 키는 들어 있지 않다.
"""

CHECK = """import subprocess, time, os, pathlib, shutil, sys
BEGAN = time.monotonic()
WORK, OUT = pathlib.Path('/tmp/incident'), pathlib.Path('/kaggle/working')
(WORK / 'trial').mkdir(parents=True, exist_ok=True); (WORK / 'incident').mkdir(exist_ok=True)
gpus = subprocess.run(['nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader'], capture_output=True, text=True).stdout.strip()
subprocess.run([sys.executable, '-c', 'import httpx']).returncode and subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'httpx'], check=True)
print(gpus or 'GPU 없음'); print(shutil.disk_usage('/tmp'))
assert gpus.count('T4') == 2, '설정에서 Accelerator를 GPU T4 x2로 바꾸십시오'"""

LLAMA = """# llama.cpp b13171: 3B를 잰 것과 같은 버전. 빌드된 파일이 이 리눅스에서 안 열리면 같은 버전을 직접 빌드한다(20분쯤)
import hashlib
TAG, BIN = 'b13171', pathlib.Path('/tmp/llama')
BASE = f'https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/'
ASSETS = {f'llama-{TAG}-bin-ubuntu-cuda-12.8-x64.tar.gz': 'cf3216ad10c759152cefae78fd99ed06c3463a0fbe0ca90d03acf237cf666742',
          f'cudart-llama-{TAG}-bin-ubuntu-cuda-12.8-x64.tar.gz': 'ae71fc04fd352174d58f64280ffec8fef0b082e78abab54cf32b711581878699'}

def fetch(url, path, sha):
    subprocess.run(['curl', '-fL', '--retry', '5', '-C', '-', '-sS', '-o', str(path), url], check=True)
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while b := f.read(1 << 24):
            h.update(b)
    assert h.hexdigest() == sha, f'{path.name}: 해시가 다릅니다'

def gpu_ok(exe):
    r = subprocess.run([str(exe), '--list-devices'], capture_output=True, text=True, env={**os.environ, 'LD_LIBRARY_PATH': f"{exe.parent}:{os.environ.get('LD_LIBRARY_PATH', '')}"})
    print((r.stdout + r.stderr)[-600:])
    return r.returncode == 0 and (r.stdout + r.stderr).count('Tesla T4') >= 2

BIN.mkdir(exist_ok=True)
for name, sha in ASSETS.items():
    fetch(BASE + name, pathlib.Path('/tmp') / name, sha)
    subprocess.run(['tar', 'xzf', f'/tmp/{name}', '-C', str(BIN), '--strip-components=1'], check=True)
SERVER = BIN / 'llama-server'
if not gpu_ok(SERVER):
    print('빌드된 파일을 쓸 수 없어 직접 빌드합니다'); src = '/tmp/llama.cpp'
    subprocess.run(['git', 'clone', '-q', '--depth', '1', '-b', TAG, 'https://github.com/ggml-org/llama.cpp', src], check=True)
    subprocess.run(f'cmake -S {src} -B {src}/build -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=75 -DLLAMA_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release > /tmp/cmake.log 2>&1 '
                   f'&& cmake --build {src}/build --target llama-server -j 4 >> /tmp/cmake.log 2>&1 || (tail -40 /tmp/cmake.log; exit 1)', shell=True, check=True)
    SERVER = pathlib.Path(src) / 'build/bin/llama-server'
    assert gpu_ok(SERVER), 'T4 두 장을 찾지 못했습니다'"""

MODEL = """# Gemma 4 31B 4비트(18.3GB). 판을 못박고 해시를 확인한다
REV = 'c1ac76e99d5513b141e8adde7288b85c3f9c32ec'
GGUF = pathlib.Path('/tmp/gemma-4-31B-it-Q4_K_M.gguf')
fetch(f'https://huggingface.co/unsloth/gemma-4-31B-it-GGUF/resolve/{REV}/{GGUF.name}', GGUF, '38bd64c852c4b460434cc7162fa9bdcf242faf86502581a754cb72956bb17f84')
print(f'{GGUF.stat().st_size / 1e9:.1f} GB, {(time.monotonic() - BEGAN) / 60:.0f}분 지남')"""

SERVE = """# 추론 서버: 이 노트북 안(127.0.0.1)에서만 듣는다. 표본 값은 구글이 권한 것
import secrets, urllib.request
os.environ['LOCAL_LLM_KEY'] = secrets.token_hex(16)
log = open('/tmp/server.log', 'w')
server = subprocess.Popen([str(SERVER), '-m', str(GGUF), '--alias', 'gemma-4-31b-it-q4', '--host', '127.0.0.1', '--port', '8600', '-c', '32768', '-np', '1', '-ngl', '99',
                           '--jinja', '--temp', '1.0', '--top-p', '0.95', '--top-k', '64', '--no-webui', '--no-slots', '--offline', '--api-key', os.environ['LOCAL_LLM_KEY']],
                          stdout=log, stderr=log, env={**os.environ, 'LD_LIBRARY_PATH': f"{SERVER.parent}:{os.environ.get('LD_LIBRARY_PATH', '')}"})
for _ in range(300):
    try:
        if b'ok' in urllib.request.urlopen('http://127.0.0.1:8600/health', timeout=3).read():
            break
    except Exception:
        pass
    if server.poll() is not None:
        break
    time.sleep(2)
else:
    server.kill()
if server.poll() is not None:
    print(open('/tmp/server.log').read()[-4000:]); raise RuntimeError('추론 서버가 뜨지 않았습니다')
print(subprocess.run(['nvidia-smi', '--query-gpu=index,memory.used,memory.total', '--format=csv'], capture_output=True, text=True).stdout)"""

RUN = """# 한 건으로 속도를 재고, 이어서 스스로 고르는 방식 → 한 번에 주는 방식 순서로 세 번씩
import json
RES, TXT = OUT / 'gemma4_31b.jsonl', OUT / 'gemma4_31b.txt'
for old in sorted(pathlib.Path('/kaggle/input').rglob('gemma4_31b.jsonl')):
    if not RES.exists():
        shutil.copy(old, RES); print('이어서 함:', old)
LIMIT = 10.5 * 60  # 분. 캐글은 한 번에 12시간까지

def run(*more):
    left = LIMIT - (time.monotonic() - BEGAN) / 60
    cmd = [sys.executable, '-u', 'trial/compare.py', '--model', 'local:gemma-4-31b-it-q4', '--think', '--out', str(RES), '--resume', '--max-minutes', f'{max(left, 0.01):.2f}', *more]
    p = subprocess.Popen(cmd, cwd=WORK, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', env={**os.environ, 'PYTHONUTF8': '1'})
    with TXT.open('a', encoding='utf-8') as f:
        for line in p.stdout:
            print(line, end=''); f.write(line); f.flush()
    return p.wait()

run('--ways', 'agent', '--only', 'S01')
rows = [json.loads(x) for x in RES.read_text(encoding='utf-8').splitlines()] if RES.exists() else []
if rows:
    r = rows[-1]
    print(f"\\n한 건 {r['sec']:.0f}초, 출력 {r['out_tokens']}토큰. 서른여섯 건이면 약 {r['sec'] * 36 / 3600:.1f}시간\\n")
run('--ways', 'agent', '--repeat', '3')
run('--ways', 'agent,bundle', '--repeat', '3')"""

END = """server.terminate()
print(open('/tmp/server.log').read()[-1500:])
print('내려받을 파일:', [str(x) for x in OUT.glob('gemma4_31b.*')])"""


def cell(kind: str, text: str) -> dict:
    c = {"cell_type": kind, "metadata": {}, "source": text.splitlines(keepends=True), "id": ""}
    return c | ({"execution_count": None, "outputs": []} if kind == "code" else {})


def build() -> dict:
    cells = [cell("markdown", INTRO), cell("code", CHECK)]
    for dst, src in FILES.items():
        cells.append(cell("code", f"%%writefile /tmp/incident/{dst}\n" + (AGENT / src).read_text(encoding="utf-8").rstrip("\n") + "\n"))
    cells += [cell("code", x) for x in (LLAMA, MODEL, SERVE, RUN, END)]
    for i, c in enumerate(cells):
        c["id"] = f"c{i:02}"
    return {"cells": cells, "nbformat": 4, "nbformat_minor": 5, "metadata": {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"},
        "kaggle": {"accelerator": "nvidiaTeslaT4", "isGpuEnabled": True, "isInternetEnabled": True, "language": "python", "sourceType": "notebook", "dataSources": []}}}


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(OUT, f"{OUT.stat().st_size / 1024:.0f}KB")
