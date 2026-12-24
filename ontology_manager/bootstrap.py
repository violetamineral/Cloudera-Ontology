"""requirements 파일을 최초 1회만 설치한다 (성공 시 .deps/ 에 마커를 남김)."""
from __future__ import annotations

import fcntl
import hashlib
import importlib
import os
import site
import subprocess
import sys


def ensure_requirements(app_dir: str, filename: str = "requirements.txt") -> None:
    if os.environ.get("SKIP_PIP_INSTALL") == "1":
        print("[bootstrap] SKIP_PIP_INSTALL=1 → 설치 생략")
        return

    req = os.path.join(app_dir, filename)
    with open(req, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()[:12]
    deps = os.path.join(app_dir, ".deps")
    os.makedirs(deps, exist_ok=True)
    marker = os.path.join(deps, f"py{sys.version_info[0]}{sys.version_info[1]}-{digest}.ok")
    force = os.environ.get("FORCE_PIP_INSTALL") == "1"

    with open(os.path.join(deps, ".install.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.exists(marker) and not force:
            print(f"[bootstrap] {filename}: 이미 설치됨 → 건너뜀")
            return
        cmd = [sys.executable, "-m", "pip", "install", "-r", req]
        if sys.prefix == sys.base_prefix:  # 가상환경에서는 --user 를 쓸 수 없음
            cmd.insert(4, "--user")
        print("[bootstrap]", " ".join(cmd), flush=True)
        subprocess.check_call(cmd)
        with open(marker, "w") as f:
            f.write("ok\n")

    # 첫 설치로 ~/.local 이 새로 생긴 경우 현재 프로세스에서도 보이게 한다
    user_site = site.getusersitepackages()
    if os.path.isdir(user_site) and user_site not in sys.path:
        site.addsitedir(user_site)
    importlib.invalidate_caches()
