"""CAI Application 의 Script 로 지정하는 파일. 설치 → 모델 서버 기동."""
import os
import shutil
import subprocess
import sys

try:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
except NameError:
    APP_DIR = os.path.join(os.environ.get("CDSW_PROJECT_DIR", "/home/cdsw"), os.environ.get("CURRENT_DIR", "model_server"))
os.chdir(APP_DIR)
sys.path.insert(0, APP_DIR)

from bootstrap import ensure_requirements  # noqa: E402

ensure_requirements(APP_DIR, "requirements-gpu.txt" if shutil.which("nvidia-smi") else "requirements.txt")
code = subprocess.call([sys.executable, os.path.join(APP_DIR, "server.py")], cwd=APP_DIR)
if code:
    raise SystemExit(code)
