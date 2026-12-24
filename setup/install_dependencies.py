"""AMP 설치 단계: 앱에 필요한 패키지를 설치하고 불러와지는지 확인한다."""
import importlib
import os
import sys

ROOT = os.environ.get("CDSW_PROJECT_DIR") or "/home/cdsw"      # CAI 세션에는 __file__ 이 없을 수 있다
APP = os.path.join(ROOT if os.path.isdir(os.path.join(ROOT, "ontology_manager")) else os.getcwd(), "ontology_manager")
sys.path.insert(0, APP)

from bootstrap import ensure_requirements  # noqa: E402

ensure_requirements(APP)
for m in ("flask", "waitress", "pyarrow", "openpyxl", "impala.dbapi", "requests", "cryptography", "pypdf", "PIL"):
    importlib.import_module(m)
print("설치 완료: 필요한 패키지를 모두 불러왔습니다.")
