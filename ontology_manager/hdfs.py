"""HDFS/Ozone 접근: `hdfs dfs` CLI(Ozone 은 ofs://) 또는 WebHDFS/HttpFS/Knox REST. 메서드는 모두 같다."""
from __future__ import annotations

import os
import posixpath
import re
import shutil
import subprocess
from dataclasses import replace
from urllib.parse import quote, urlsplit

from config import Settings
from i18n import tr


class HdfsError(RuntimeError):
    pass


def clean_path(path: str) -> str:
    p = path.strip()
    if "://" in p:
        p = urlsplit(p).path
    if not p.startswith("/"):
        raise HdfsError(tr("HDFS 경로는 / 로 시작하는 절대 경로여야 합니다."))
    if ".." in p.split("/") or re.search(r"[*?\[\]{}\\\x00-\x1f]", p):
        raise HdfsError(tr("HDFS 경로에 '..' 이나 와일드카드 문자를 쓸 수 없습니다."))
    p = re.sub(r"/+", "/", p)
    return p.rstrip("/") or "/"


def check_allowed(path: str, allowed: list) -> str:
    p = clean_path(path)
    if p == "/":
        raise HdfsError(tr("루트(/)는 지정할 수 없습니다."))
    if allowed and not any(p == a or p.startswith(a + "/") for a in map(clean_path, allowed)):
        raise HdfsError(tr("허용되지 않은 경로입니다: {0} (허용: {1})", p, ', '.join(allowed)))
    return p


def safe_filename(name: str) -> str:
    n = re.sub(r"[^\w.\-]+", "_", os.path.basename(name.replace("\\", "/"))).lstrip(".")
    return n or "upload"


LS = re.compile(r"([d-])\S{9}\S?\s+\S+\s+(\S+)(?:\s+\S.*?)?\s+(\d+)\s+(\d{4}-\d\d-\d\d)\s+(\d\d:\d\d)\s+(\S.*)")     # Ozone 볼륨은 그룹이 비어 있다


class CliHdfs:
    label = "hdfs CLI"
    prefix = ""

    def __init__(self, cfg: Settings):
        self.env = {**os.environ, "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8")}

    def uri(self, path: str) -> str:
        """Impala LOCATION 과 CLI 에 넘기는 주소."""
        return self.prefix + path

    def prepare(self, folder: str) -> None:
        """폴더를 만들기 전 확인. HDFS 는 확인할 것이 없다."""

    def _run(self, *args: str, ok=(0,)) -> tuple:
        try:
            r = subprocess.run(["hdfs", "dfs", *args], capture_output=True, text=True, env=self.env)
        except FileNotFoundError as e:
            raise HdfsError(tr("hdfs 명령을 찾을 수 없습니다.")) from e
        if r.returncode not in ok:
            err = [x for x in r.stderr.splitlines() if x.strip() and " WARN " not in x and " INFO " not in x]
            raise HdfsError("\n".join(err[-5:]) or tr("hdfs dfs {0} 실패 (코드 {1})", args[0], r.returncode))
        return r.returncode, r.stdout

    def exists(self, path: str) -> bool:
        code, _ = self._run("-test", "-e", self.uri(path), ok=(0, 1))
        if code == 1:
            # 접속/인증 실패도 코드 1 이므로, 루트가 보이는지 확인해 '없음'과 구분한다
            self._run("-test", "-e", self.uri("/"))
        return code == 0

    def mkdirs(self, path: str) -> None:
        self._run("-mkdir", "-p", self.uri(path))

    def put(self, local: str, path: str, overwrite: bool = False) -> None:
        self._run("-put", *(["-f"] if overwrite else []), local, self.uri(path))

    def put_many(self, locals_: list, folder: str, overwrite: bool = False) -> None:
        """로컬 파일 이름 그대로 폴더에 올린다. 명령마다 JVM 이 뜨므로 묶어서 보낸다."""
        for i in range(0, len(locals_), 100):
            self._run("-put", *(["-f"] if overwrite else []), *locals_[i:i + 100], self.uri(folder) + "/")

    def get(self, path: str, local: str) -> None:
        self._run("-get", self.uri(path), local)

    def listdir(self, path: str) -> list:
        _, out = self._run("-ls", self.uri(path))
        rows = []
        for line in out.splitlines():
            m = LS.fullmatch(line)
            if m:
                rows.append({"이름": posixpath.basename(m[6]) + ("/" if m[1] == "d" else ""),
                             "크기": int(m[3]), "수정 시각": f"{m[4]} {m[5]}"})
        return rows

    def delete_dir(self, path: str) -> None:
        self._run("-rm", "-r", "-f", "-skipTrash", self.uri(path))

    def owner(self, path: str) -> str:
        _, out = self._run("-ls", "-d", self.uri(path))
        return next((m[2] for m in map(LS.fullmatch, out.splitlines()) if m), "")

    def move(self, src: str, dst: str) -> None:
        self._run("-mv", self.uri(src), self.uri(dst))

    def remove(self, path: str) -> None:
        """파일 하나. 휴지통이 켜져 있으면 휴지통으로 간다."""
        self._run("-rm", "-f", self.uri(path))

    def private(self, path: str) -> None:
        """폴더를 만든 계정만 볼 수 있게 한다. 다른 사람에게는 Ranger 정책으로 연다."""
        self._run("-chmod", "700", self.uri(path))


class CliOzone(CliHdfs):
    """Ozone. 경로는 /볼륨/버킷/폴더 로 다루고 명령과 LOCATION 에만 ofs://서비스ID 를 붙인다."""
    label = "Ozone (ofs)"

    def __init__(self, cfg: Settings):
        super().__init__(cfg)
        if not re.fullmatch(r"[\w.\-]+(:\d+)?", cfg.ozone_service):
            raise HdfsError(tr("Ozone 서비스 ID 가 없습니다. 설정 탭에서 입력하세요."))
        self.prefix = f"ofs://{cfg.ozone_service}"

    def private(self, path: str) -> None:
        """Ozone 권한은 Ranger(또는 버킷 ACL)로만 정한다."""

    def prepare(self, folder: str) -> None:
        # mkdir -p 는 볼륨·버킷까지 만들 수 있으므로, 오타로 새 버킷이 생기지 않게 먼저 확인한다
        bucket = "/" + "/".join(folder.split("/")[1:3])
        if not self.exists(bucket):
            raise HdfsError(tr("Ozone 버킷이 없습니다: {0} (경로는 /볼륨/버킷/폴더 형식입니다)", self.uri(bucket)))


class WebHdfs:
    label = "WebHDFS"

    def uri(self, path: str) -> str:
        return path

    def prepare(self, folder: str) -> None:
        pass

    def put_many(self, locals_: list, folder: str, overwrite: bool = False) -> None:
        for p in locals_:
            self.put(p, posixpath.join(folder, os.path.basename(p)), overwrite)

    def get(self, path: str, local: str) -> None:
        import requests
        r = self._call("GET", path, "OPEN", ok=(200, 307), stream=True)
        try:
            if r.status_code == 307:
                url = r.headers["Location"]
                same = urlsplit(url).netloc == urlsplit(self.base).netloc
                r = self.s.get(url, stream=True, timeout=(10, 3600)) if same \
                    else requests.get(url, stream=True, timeout=(10, 3600), verify=self.s.verify)
                self._check(r, (200,))
            with open(local, "wb") as f:
                for chunk in r.iter_content(8 << 20):
                    f.write(chunk)
        except requests.RequestException as e:
            raise HdfsError(tr("WebHDFS 다운로드 실패: {0}", e)) from e

    def __init__(self, cfg: Settings):
        import requests
        self.base = cfg.webhdfs_url
        if not self.base:
            raise HdfsError(tr("WEBHDFS_URL 이 설정되지 않았습니다."))
        if "/webhdfs/v1" not in self.base:
            self.base += "/webhdfs/v1"
        self.s = requests.Session()
        self.params = {}
        if cfg.webhdfs_ca_cert:
            self.s.verify = cfg.webhdfs_ca_cert
        if cfg.webhdfs_auth == "kerberos":
            try:
                from requests_kerberos import OPTIONAL, HTTPKerberosAuth
            except ImportError as e:
                raise HdfsError(tr("requests-kerberos 가 없습니다. DEPLOY.md 의 Kerberos 항목을 확인하세요.")) from e
            self.s.auth = HTTPKerberosAuth(mutual_authentication=OPTIONAL)
        elif cfg.webhdfs_auth == "basic":
            self.s.auth = (cfg.hdfs_user, cfg.hdfs_password)
        elif cfg.hdfs_user:
            self.params["user.name"] = cfg.hdfs_user

    def _call(self, method: str, path: str, op: str, ok=(200, 201), stream=False, **params):
        import requests
        try:
            r = self.s.request(method, self.base + quote(path), params={"op": op, **self.params, **params},
                               allow_redirects=False, timeout=(10, 120), stream=stream)
        except requests.RequestException as e:
            raise HdfsError(tr("WebHDFS 접속 실패: {0}", e)) from e
        return self._check(r, ok)

    @staticmethod
    def _check(r, ok):
        if r.status_code in ok:
            return r
        try:
            msg = r.json()["RemoteException"]["message"].splitlines()[0]
        except (ValueError, KeyError, IndexError, TypeError):
            msg = r.reason
        raise HdfsError(f"WebHDFS {r.status_code}: {msg}")

    def exists(self, path: str) -> bool:
        return self._call("GET", path, "GETFILESTATUS", ok=(200, 404)).status_code == 200

    def mkdirs(self, path: str) -> None:
        if not self._call("PUT", path, "MKDIRS").json().get("boolean"):
            raise HdfsError(tr("디렉터리를 만들지 못했습니다: {0}", path))

    def put(self, local: str, path: str, overwrite: bool = False) -> None:
        import requests
        # 1) 본문 없이 요청해 실제 쓰기 주소를 받고  2) 그 주소로 파일을 스트리밍한다
        r = self._call("PUT", path, "CREATE", ok=(307,), overwrite=str(overwrite).lower())
        url = r.headers["Location"]
        same = urlsplit(url).netloc == urlsplit(self.base).netloc
        send = self.s.put if same else requests.put
        kw = {} if same else {"verify": self.s.verify}
        try:
            with open(local, "rb") as f:
                r = send(url, data=f, headers={"Content-Type": "application/octet-stream"},
                         timeout=(10, 3600), **kw)
        except requests.RequestException as e:
            raise HdfsError(tr("WebHDFS 업로드 실패: {0}", e)) from e
        self._check(r, (200, 201))

    def listdir(self, path: str) -> list:
        import datetime as dt
        items = self._call("GET", path, "LISTSTATUS").json()["FileStatuses"]["FileStatus"]
        return [{"이름": i["pathSuffix"] + ("/" if i["type"] == "DIRECTORY" else ""), "크기": i["length"],
                 "수정 시각": dt.datetime.fromtimestamp(i["modificationTime"] / 1000).strftime("%Y-%m-%d %H:%M")}
                for i in items]

    def delete_dir(self, path: str) -> None:
        self._call("DELETE", path, "DELETE", recursive="true")

    def move(self, src: str, dst: str) -> None:
        if not self._call("PUT", src, "RENAME", destination=dst).json().get("boolean"):
            raise HdfsError(tr("파일을 옮기지 못했습니다: {0}", src))

    def owner(self, path: str) -> str:
        return str(self._call("GET", path, "GETFILESTATUS").json()["FileStatus"].get("owner") or "")

    def remove(self, path: str) -> None:
        self._call("DELETE", path, "DELETE", recursive="false")

    def private(self, path: str) -> None:
        self._call("PUT", path, "SETPERMISSION", permission="700")


def check_folder(cfg: Settings, storage: str, path: str) -> str:
    """저장소에 맞게 업로드 폴더 경로를 검증한다."""
    if storage != "ozone":
        return check_allowed(path, cfg.allowed_hdfs)
    host = urlsplit(path.strip()).netloc if "://" in path else ""
    if host and host != cfg.ozone_service:
        raise HdfsError(tr("경로의 Ozone 서비스({0})가 설정({1})과 다릅니다.", host, cfg.ozone_service))
    p = check_allowed(path, cfg.allowed_ozone)
    if p.count("/") < 3:
        raise HdfsError(tr("Ozone 경로는 /볼륨/버킷/폴더 형식이어야 합니다."))
    return p


def staging_root(cfg: Settings, storage: str, folder: str) -> str:
    if storage != "ozone":
        return check_allowed(cfg.hdfs_staging_dir, [])
    if cfg.ozone_staging_dir:
        return check_folder(replace(cfg, allowed_ozone=[]), "ozone", cfg.ozone_staging_dir)
    return "/".join(folder.split("/")[:3]) + "/iceberg_loader_staging"


def check_location(cfg: Settings, loc: str) -> str:
    """테이블 LOCATION. ofs:// 는 주소를 유지하고, 그 외에는 HDFS 경로로 본다."""
    if loc.lower().startswith("ofs://"):
        return f"ofs://{urlsplit(loc).netloc}" + check_allowed(loc, cfg.allowed_ozone)
    return check_allowed(loc, cfg.allowed_hdfs)


def get_store(cfg: Settings, storage: str = "hdfs"):
    if storage == "hdfs":
        return get_hdfs(cfg)
    if not shutil.which("hdfs"):
        raise HdfsError(tr("Ozone 에는 hdfs 명령이 필요합니다. Application 에 Hadoop CLI Add-on 을 켜세요."))
    return CliOzone(cfg)


def get_hdfs(cfg: Settings):
    kind = cfg.hdfs_backend
    if kind == "auto":
        kind = "webhdfs" if cfg.webhdfs_url else "cli"
    if kind == "webhdfs":
        return WebHdfs(cfg)
    if kind != "cli":
        raise HdfsError(tr("HDFS_BACKEND 값이 올바르지 않습니다: {0}", kind))
    if not shutil.which("hdfs"):
        raise HdfsError(tr("hdfs 명령이 없고 WEBHDFS_URL 도 설정되지 않았습니다. Application 에 Hadoop CLI Runtime Add-on 을 켜거나 WEBHDFS_URL 을 지정하세요."))
    return CliHdfs(cfg)
