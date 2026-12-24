"""CAI Application 의 Script 로 지정하는 파일. 설치 → 포트 결정 → 웹 서버 기동."""
import os
import subprocess
import sys

try:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
except NameError:
    APP_DIR = os.path.join(os.environ.get("CDSW_PROJECT_DIR", "/home/cdsw"), os.environ.get("CURRENT_DIR", "ontology_manager"))
os.chdir(APP_DIR)
sys.path.insert(0, APP_DIR)

from bootstrap import ensure_requirements  # noqa: E402

ensure_requirements(APP_DIR)
if os.environ.get("IMPALA_AUTH", "").upper() == "GSSAPI" or os.environ.get("WEBHDFS_AUTH", "").lower() == "kerberos":
    try:
        ensure_requirements(APP_DIR, "requirements-kerberos.txt")
    except subprocess.CalledProcessError as e:
        print(f"[run] Kerberos 패키지 설치 실패: {e}", flush=True)

code = subprocess.call([sys.executable, os.path.join(APP_DIR, "app.py")], cwd=APP_DIR)
if code:
    raise SystemExit(code)
