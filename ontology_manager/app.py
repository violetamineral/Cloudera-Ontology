"""Cloudera Ontology Manager: 적재 → 온톨로지 구성 → 권한 설정 → 그래프. 화면은 static/, 업무 로직은 각 모듈에 있다."""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import uuid

from flask import Flask, abort, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

import bulk
import docs_api
import files
import governance as gov
import graph
import autogen
import ontology
import settings_store as store
import origins
from bulk import Entry, Options
from config import Settings
from ddl import Column, TableSpec, _partition, build_ddl, check_ident, normalize_names, parse_ddl
from governance import Atlas, GovError, Ranger
from hdfs import check_folder, get_store
from i18n import lang, pick, set_lang, tr, tr_values
from impala_client import Impala, ImpalaError
from services import LoadError, LoadRequest, check_db, load

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("OM_DATA_DIR") or os.path.join(os.path.expanduser("~"), ".ontology_manager")
ERRORS = (*bulk.ERRORS, GovError, ontology.OntologyError, store.SettingsError)
MAX_MB = int(os.environ.get("MAX_UPLOAD_MB") or 2048)
app = Flask(__name__, static_folder=None)
app.json.sort_keys = False
app.config["MAX_CONTENT_LENGTH"] = MAX_MB << 20
ENV = Settings.from_env()
LOCK = threading.RLock()
CREDS: dict = {}        # 사용자 → Atlas·Ranger 로그인 정보. 메모리에만 둔다
SECRETS: dict = {}      # 직접 접속 비밀번호. 메모리에만 둔다
STAGES: dict = {}
JOBS: dict = {}
log = logging.getLogger("om")


# ---------------------------------------------------------------- 공통
def user() -> str:
    u = (request.headers.get("Remote-User") or os.environ.get("LOCAL_DEV_USER") or "").split("@")[0].strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", u):
        abort(401, tr("로그인 사용자 정보가 없습니다. Cloudera AI 의 앱 주소로 접속하세요."))
    return u


def is_admin(u: str, strict: bool = False) -> bool:
    """적재와 연결 설정은 앱을 배포한 사람의 권한으로 실행되므로 관리자만 할 수 있다."""
    names = {x.strip().lower() for x in os.environ.get("ADMIN_USERS", "").split(",") if x.strip()}
    owner = os.environ.get("PROJECT_OWNER", "").strip().lower()
    names |= {owner} if owner else set()
    return u.lower() in names or (not names and not strict)


def need_admin() -> None:
    if not is_admin(user()):
        abort(403, tr("이 작업은 앱 관리자만 할 수 있습니다."))


@app.before_request
def guard():
    set_lang(pick(request.headers.get("X-OM-Lang", ""), request.headers.get("Accept-Language", "")))
    # 다른 사이트에서 보낸 요청(CSRF)을 막는다: 이 헤더는 같은 사이트의 스크립트만 붙일 수 있다
    if request.method != "GET" and request.headers.get("X-OM") != "1":
        abort(403, tr("잘못된 요청입니다."))


@app.after_request
def headers(r):
    r.headers.update({"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Cache-Control": "no-store" if request.path.startswith("/doc-image/") else "no-cache",
                      "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'"})
    return r


@app.errorhandler(Exception)
def on_error(e):
    if isinstance(e, HTTPException):
        return jsonify(error=e.description), e.code
    if isinstance(e, ERRORS):
        return jsonify(error=str(e), samples=getattr(e, "samples", [])), 400
    log.exception("unhandled")
    return jsonify(error=tr("처리 중 오류가 났습니다 ({0}). 앱 로그를 확인하세요.", type(e).__name__)), 500


def body() -> dict:
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else abort(400, tr("요청 형식이 올바르지 않습니다."))


def conf() -> dict:
    return store.load(ENV)


def cfg(conn: str = "") -> Settings:
    return store.effective(ENV, conf(), conn, SECRETS)


def login(u: str) -> dict | None:
    """지금 인증 방식으로 이 사용자가 쓸 수 있는 로그인 정보. 없으면 None"""
    kind = conf()["gov"]["auth"]
    if kind == "kerberos":
        # 배포자의 티켓을 쓰므로, 관리자가 명시되지 않았으면 누구에게도 열지 않는다
        return {"kind": "kerberos", "name": u} if is_admin(u, strict=True) else None
    c = CREDS.get(u)
    if c and (c["kind"] != kind or (c.get("exp") and c["exp"] < time.time())):
        CREDS.pop(u, None)
        return None
    return c


def cred(u: str) -> dict:
    c = login(u)
    if not c:
        raise GovError(tr("Atlas·Ranger 를 앱 배포자의 Kerberos 권한으로 쓰고 있어 앱 관리자(ADMIN_USERS)만 사용할 수 있습니다.")
                       if conf()["gov"]["auth"] == "kerberos" else tr("Atlas·Ranger 로그인이 필요합니다. 오른쪽 위의 로그인 단추를 누르세요."))
    return c


def atlas(u: str) -> Atlas:
    g = conf()["gov"]
    return Atlas(gov.clean_url(g["atlas_url"], "/api/atlas"), cred(u), g["ca_bundle"])


def ranger(u: str) -> Ranger:
    g = conf()["gov"]
    return Ranger(gov.clean_url(g["ranger_url"]), cred(u), g["ca_bundle"], g["tag_service"], g["hive_service"])


def start(u: str, fn):
    """오래 걸리는 일은 스레드로 돌리고 화면이 /api/jobs 로 진행 상황을 묻는다."""
    now, jid = time.time(), uuid.uuid4().hex
    job = {"user": u, "at": now, "done": False, "step": tr("시작"), "log": [], "result": None, "error": None, "samples": []}
    with LOCK:
        for k in [k for k, v in JOBS.items() if v["done"] and now - v["at"] > 7200]:
            JOBS.pop(k)
        JOBS[jid] = job

    def step(m):
        job["step"] = m
        job["log"] = [*job["log"], m][-300:]

    speak = lang()                          # 스레드는 요청의 언어를 물려받지 않는다

    def main():
        set_lang(speak)
        try:
            job["result"] = fn(step)
        except ERRORS as e:
            job.update(error=str(e), samples=getattr(e, "samples", []))
        except Exception as e:          # noqa: BLE001  스레드 예외를 화면에 알린다
            log.exception("job")
            job["error"] = tr("처리 중 오류가 났습니다 ({0}). 앱 로그를 확인하세요.", type(e).__name__)
        job["done"] = True
    threading.Thread(target=main, daemon=True).start()
    return jsonify(job=jid)


@app.get("/api/jobs/<jid>")
def job_status(jid):
    j = JOBS.get(jid)
    if not j or j["user"] != user():
        abort(404, tr("작업을 찾을 수 없습니다. 앱이 재시작되었을 수 있습니다."))
    return jsonify({k: j[k] for k in ("done", "step", "log", "result", "error", "samples")})


# ---------------------------------------------------------------- 작업(적재 → 온톨로지 → 권한을 잇는 단위)
def work_path(wid: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{12}", wid or ""):
        abort(404, tr("작업을 찾을 수 없습니다."))
    return os.path.join(DATA, "works", f"{wid}.json")


def get_work(wid: str, u: str) -> dict:
    try:
        with open(work_path(wid), encoding="utf-8") as f:
            w = json.load(f)
    except (OSError, ValueError):
        abort(404, tr("작업을 찾을 수 없습니다."))
    if w["owner"] != u:
        abort(404, tr("작업을 찾을 수 없습니다."))
    if "docs" not in w:                     # 문서를 하나만 두던 예전 형식
        old = w.pop("doc", None)
        w["docs"] = [old] if old else []
    return w


def update_work(wid: str, u: str, fn) -> dict:
    with LOCK:
        w = get_work(wid, u)
        fn(w)
        w["updated"] = time.time()
        store.save(w, work_path(wid))
        return w


def add_tables(wid: str, u: str, names: list) -> None:
    update_work(wid, u, lambda w: w.update(tables=list(dict.fromkeys([*w["tables"], *names]))))


def record_sources(wid: str, u: str, loaded: dict, step=lambda m: None, wait: int = 0) -> str:
    """{테이블: [원본 경로]} 를 작업에 적어 두고 Atlas 에 리니지로 남긴다. 못 남긴 것은 그래프를 열 때 다시 시도한다 → 안내 문구"""
    if loaded:
        update_work(wid, u, lambda w: w.update(sources={**(w.get("sources") or {}), **{t: sorted({*(w.get("sources") or {}).get(t, []), *p}) for t, p in loaded.items()}}))
    left, end, why = dict(get_work(wid, u).get("sources") or {}), time.time() + wait, ""
    while left:
        try:
            a = atlas(u)
            for t in list(left):
                step(tr("{0} 원본 리니지 등록 중", t))
                if origins.register(a, t, left[t]):
                    done = left.pop(t)
                    # 그 사이 더해진 원본은 남겨 둔다
                    update_work(wid, u, lambda w, t=t, done=done: w.update(sources={k: x for k, v in (w.get("sources") or {}).items()
                                                                                   if (x := [p for p in v if k != t or p not in done])}))
        except GovError as e:
            why = str(e)
            break
        if not left or time.time() >= end:
            break
        time.sleep(3)                       # 새 테이블이 Atlas 에 나타나기까지 몇 초 걸린다
    if not left:
        return ""
    return tr("원본 파일 리니지를 아직 Atlas 에 남기지 못했습니다. 온톨로지 그래프를 열 때 다시 시도합니다.") + (f" ({why})" if why else "")


@app.get("/api/works")
def works():
    u, out, folder = user(), [], os.path.join(DATA, "works")
    for n in os.listdir(folder) if os.path.isdir(folder) else []:
        try:
            with open(os.path.join(folder, n), encoding="utf-8") as f:
                w = json.load(f)
        except (OSError, ValueError):
            continue
        if w.get("owner") == u:
            out.append({k: w[k] for k in ("id", "name", "updated")})
    return jsonify(sorted(out, key=lambda w: -w["updated"]))


@app.post("/api/works")
def new_work():
    u = user()
    name = str(body().get("name") or "").strip()[:80] or tr("작업 {0}", time.strftime('%m-%d %H:%M'))
    w = {"id": uuid.uuid4().hex[:12], "name": name, "owner": u, "updated": time.time(), "tables": [],
         "docs": [], "plan": None, "applied": [], "policies": []}
    store.save(w, work_path(w["id"]))
    return jsonify(w)


@app.get("/api/works/<wid>")
def one_work(wid):
    return jsonify(get_work(wid, user()))


@app.delete("/api/works/<wid>")
def del_work(wid):
    get_work(wid, user())
    os.unlink(work_path(wid))
    return jsonify(ok=True)


@app.post("/api/works/<wid>/tables")
def set_tables(wid):
    names = []
    for t in body().get("tables") or []:
        db, _, table = str(t).partition(".")
        names.append(f"{check_ident(db, tr('데이터베이스'))}.{check_ident(table, tr('테이블'))}")
    return jsonify(update_work(wid, user(), lambda w: w.update(tables=list(dict.fromkeys(names)))))


# ---------------------------------------------------------------- 적재: 파일
def stage(sid: str, u: str, create: bool = False) -> dict:
    with LOCK:
        for k in [k for k, v in STAGES.items() if time.time() - v["at"] > 24 * 3600]:
            STAGES.pop(k)["dir"].cleanup()
        if create and not sid:
            sid = uuid.uuid4().hex
            STAGES[sid] = {"id": sid, "user": u, "dir": tempfile.TemporaryDirectory(prefix="om_"), "files": {}, "plan": None}
        s = STAGES.get(sid)
        if not s or s["user"] != u:
            abort(404, tr("올린 파일을 찾을 수 없습니다. 파일을 다시 올려 주세요."))
        s["at"] = time.time()
        return s


def stage_view(s: dict) -> dict:
    return {"stage": s["id"], "files": [{"id": k, "name": e.name, "size": e.size, "ddl": e.is_ddl, "remote": e.remote}
                                        for k, e in s["files"].items()]}


@app.post("/api/stage")
def upload():
    need_admin()
    s = stage(request.form.get("stage", ""), user(), create=True)
    skipped = []
    for f in request.files.getlist("files"):
        name = os.path.basename((f.filename or "").replace("\\", "/"))
        if name.rsplit(".", 1)[-1].lower() not in files.EXTENSIONS + bulk.DDL_EXTENSIONS:
            skipped.append(name)
            continue
        fid = uuid.uuid4().hex[:10]
        path = os.path.join(s["dir"].name, fid)
        f.save(path)
        s["files"][fid] = Entry(name, path, os.path.getsize(path))
    return jsonify(**stage_view(s), skipped=skipped)


@app.post("/api/stage/remove")
def unstage():
    d = body()
    s = stage(d.get("stage"), user())
    e = s["files"].pop(d.get("id"), None)
    if e:
        os.unlink(e.local)
    return jsonify(stage_view(s))


@app.post("/api/folder")
def folder_list():
    need_admin()
    d = body()
    c = cfg()
    folder = check_folder(c, d.get("storage"), d.get("folder") or "")
    st = get_store(c, d.get("storage"))
    if not st.exists(folder):
        return jsonify(exists=False, items=[])
    return jsonify(exists=True, items=[{"name": i["이름"], "size": i["크기"], "time": i["수정 시각"],
                                        "ok": i["이름"].rsplit(".", 1)[-1].lower() in files.EXTENSIONS + bulk.DDL_EXTENSIONS}
                                       for i in st.listdir(folder)])


@app.post("/api/folder/fetch")
def folder_fetch():
    """저장소에 이미 있는 파일을 검증하려고 앱으로 내려받는다."""
    need_admin()
    d, u = body(), user()
    c = cfg()
    folder = check_folder(c, d.get("storage"), d.get("folder") or "")
    names = [str(n) for n in d.get("names") or []]
    if any("/" in n or re.search(r"[*?\[\]{}\\]", n) for n in names):
        raise LoadError(tr("파일 이름에 쓸 수 없는 문자가 있습니다."))
    s = stage(d.get("stage") or "", u, create=True)

    def go(step):
        st = get_store(c, d["storage"])
        for i, n in enumerate(names, 1):
            step(tr("{0} 내려받는 중 ({1}/{2})", n, i, len(names)))
            fid = uuid.uuid4().hex[:10]
            path = os.path.join(s["dir"].name, fid)
            st.get(f"{folder}/{n}", path)
            s["files"][fid] = Entry(n, path, os.path.getsize(path), f"{folder}/{n}")
        return stage_view(s)
    return start(u, go)


# ---------------------------------------------------------------- 적재: 일괄
@app.post("/api/bulk/inspect")
def bulk_inspect():
    s = stage(body().get("stage"), user())
    ddls, ignored = [], []
    for e in s["files"].values():
        if e.is_ddl:
            try:
                items, skip = bulk.split_ddl(bulk.read_sql(e.local), e.name)
            except bulk.ERRORS as err:
                raise LoadError(f"{e.name}: {err}") from err
            ddls += items
            ignored += [f"{e.name}: {x}" for x in skip]
    names = list(dict.fromkeys(d.table for d in ddls))
    data = [(k, e) for k, e in s["files"].items() if not e.is_ddl]
    return jsonify(ddl_tables=names, ignored=ignored, data=[
        {"id": k, "name": e.name, "size": e.size, "table": bulk.guess_table(e.name, names, i)}
        for i, (k, e) in enumerate(data, 1)])


def options(d: dict) -> Options:
    def one(key, allowed):
        return d.get(key) if d.get(key) in allowed else allowed[0]
    return Options(str(d.get("db") or "").strip().lower(), one("storage", ("hdfs", "ozone")), str(d.get("folder") or ""),
                   one("on_conflict", ("rename", "overwrite", "fail")), one("exists", ("skip", "append", "overwrite")),
                   one("bad_values", ("fail", "null")), nulls(d), d.get("has_header") is not False,
                   one("timezone", ("Asia/Seoul", "UTC")), bool(d.get("create_db")), bool(d.get("stop_on_error")),
                   str(d.get("location") or "").strip())


def nulls(d: dict) -> list:
    return [x.strip() for x in str(d.get("nulls") or "").split(",") if x.strip()]


@app.post("/api/bulk/plan")
def bulk_plan():
    need_admin()
    d, u = body(), user()
    s, opt, c = stage(d.get("stage"), u), options(d.get("options") or {}), cfg(d.get("conn") or "")
    opt.folder = check_folder(c, opt.storage, opt.folder)
    ddls = [i for e in s["files"].values() if e.is_ddl for i in bulk.split_ddl(bulk.read_sql(e.local), e.name)[0]]
    picked = [(s["files"][a["id"]], a.get("table")) for a in d.get("assigned") or [] if a.get("id") in s["files"]]
    if not ddls and not picked:
        raise LoadError(tr("적재할 파일이 없습니다."))

    def go(step):
        plans = bulk.make_plans(c, ddls, picked, opt, step)
        used = {e.local for e, _ in picked}
        pid = uuid.uuid4().hex
        s["plan"] = {"id": pid, "cfg": c, "opt": opt, "plans": plans,
                     "entries": [e for e in s["files"].values() if e.is_ddl or e.local in used]}
        return {"plan": pid, "tables": [{
            "table": p.table, "origin": p.origin, "columns": len(p.spec.columns) if p.spec else 0,
            "files": [e.name for e, _ in p.parts], "notes": p.notes, "converted": p.converted, "error": p.error,
            "ddl": build_ddl(p.spec) + ";" if p.spec and not p.error else ""} for p in plans]}
    return start(u, go)


def report(r) -> dict | None:
    return r and {"file_rows": r.file_rows, "table_rows": r.table_rows, "warnings": r.warnings, "nulled": r.nulled,
                  "samples": r.samples, "sql": r.sql, "path": r.hdfs_path, "format_version": r.format_version}


@app.post("/api/bulk/run")
def bulk_run():
    need_admin()
    d, u = body(), user()
    s = stage(d.get("stage"), u)
    get_work(d.get("work"), u)
    with LOCK:
        p, s["plan"] = s["plan"], None          # 같은 점검 결과를 두 번 실행하지 않는다
    if not p or p["id"] != d.get("plan"):
        raise LoadError(tr("점검 결과가 바뀌었습니다. 다시 점검하세요."))

    def go(step):
        res = bulk.run(p["cfg"], p["entries"], p["plans"], p["opt"], step, lambda i, r: step(f"{r.table}: {r.status}"))
        # 건너뛴 테이블도 이미 있는 테이블이므로 다음 단계의 대상이 된다
        add_tables(d["work"], u, [f"{p['opt'].db}.{r.table}" for r in res if r.status in ("완료", "건너뜀")])
        got = {f"{p['opt'].db}.{r.table}": r.report.hdfs_path.split(", ") for r in res if r.status == "완료" and r.report and r.report.hdfs_path}
        note = record_sources(d["work"], u, got, step, 30) if got else ""
        for r in res:
            if note and f"{p['opt'].db}.{r.table}" in got:
                r.report.warnings.append(note)
        return {"results": [{"table": r.table, "status": r.status, "message": r.message, "report": report(r.report),
                             "samples": getattr(r.error, "samples", []), "warnings": getattr(r.error, "warnings", [])}
                            for r in res]}
    return start(u, go)


# ---------------------------------------------------------------- 적재: 단건
def single_source(s: dict, d: dict):
    e = s["files"].get(d.get("id"))
    if not e or e.is_ddl:
        raise LoadError(tr("데이터 파일을 고르세요."))
    return e, files.open_source(e.local, e.name, d.get("delimiter") or "", d.get("encoding") or "",
                                d.get("has_header") is not False, d.get("sheet") or "")


@app.post("/api/single/profile")
def single_profile():
    d, u = body(), user()
    s = stage(d.get("stage"), u)

    def go(step):
        step(tr("파일을 읽고 타입을 확인하는 중"))
        e, src = single_source(s, d)
        p = files.profile(src, nulls(d), 20)
        norm = normalize_names(src.headers)
        return {"rows": p.rows, "headers": src.headers, "preview": [[None if v is None else str(v) for v in r] for r in p.preview],
                "sheets": files.sheets(e.local) if e.ext == "xlsx" else [], "kind": src.kind, "encoding": src.encoding, "records": ".".join(src.records),
                "table": bulk.guess_table(e.name, []), "columns": [
                    {"name": n, "type": t, "comment": h[:256] if h.lower() != n else ""}
                    for h, n, t in zip(src.headers, norm, p.types)]}
    return start(u, go)


@app.post("/api/single/run")
def single_run():
    need_admin()
    d, u = body(), user()
    s, c = stage(d.get("stage"), u), cfg(d.get("conn") or "")
    get_work(d.get("work"), u)
    opt, how = options(d.get("options") or {}), d.get("how")
    e, src = single_source(s, d)
    db, table = check_db(c, opt.db), str(d.get("table") or "").strip().lower()
    if how == "ddl":
        spec = parse_ddl(str(d.get("ddl") or ""), db)
        spec.db, spec.location, mode = db, "", "create"
    elif how == "new":
        cols = [(i, x) for i, x in enumerate(d.get("columns") or []) if x.get("use")]
        spec = TableSpec(db, check_ident(table, tr("테이블")), [Column(str(x["name"]), str(x["type"]), str(x.get("comment") or "")) for _, x in cols],
                         [_partition(p) for p in re.split(r",(?![^(]*\))", str(d.get("partitions") or "")) if p.strip()])
        mode = "create"
    else:
        spec, mode = TableSpec(db, check_ident(table, tr("테이블")), []), "overwrite" if how == "overwrite" else "append"
    if mode == "create":
        ddl = build_ddl(spec)
        if d.get("preview"):
            return jsonify(ddl=ddl + ";", notes=spec.notes)

    def go(step):
        columns = spec.columns
        if mode != "create":
            with Impala(c) as imp:
                if not imp.exists(db, spec.table):
                    raise LoadError(tr("{0}.{1} 테이블이 없습니다.", db, spec.table))
                columns = imp.describe(db, spec.table).columns
        notes = [] if how == "new" else bulk.mapping_notes(e.name, columns, src)
        mapping = {str(x["name"]).strip().lower(): i for i, x in cols} if how == "new" else bulk._mapping(columns, src)
        r = load(c, LoadRequest(src, e.name, opt.folder, spec, mapping, mode, opt.on_conflict, opt.bad_values,
                                opt.null_tokens, opt.timezone, opt.storage, stored=[e.remote] if e.remote else []), step)
        add_tables(d["work"], u, [r.table])
        note = record_sources(d["work"], u, {r.table: r.hdfs_path.split(", ")}, step, 30) if r.hdfs_path else ""
        if note:
            r.warnings.append(note)
        return {"results": [{"table": spec.table, "status": "완료", "message": " / ".join(notes), "report": report(r),
                             "samples": [], "warnings": []}]}
    return start(u, go)


@app.get("/api/dbs")
def dbs():
    c = cfg(request.args.get("conn", ""))
    with Impala(c) as imp:
        got = imp.databases()
    return jsonify([d for d in got if not c.allowed_dbs or d.lower() in c.allowed_dbs])


@app.get("/api/tables")
def tables():
    c = cfg(request.args.get("conn", ""))
    db = check_db(c, request.args.get("db", ""))
    with Impala(c) as imp:
        return jsonify([t for t in imp.tables(db) if not t.startswith("stg_2")])


# ---------------------------------------------------------------- 온톨로지
def table_info(c: Settings, names: list, step=lambda m: None) -> list:
    out = []
    with Impala(c) as imp:
        for n in names:
            step(tr("{0} 구조 읽는 중", n))
            db, table = n.split(".", 1)
            rows = imp.query(f"DESCRIBE `{check_db(c, db)}`.`{check_ident(table, tr('테이블'))}`")
            out.append({"db": db, "table": table, "columns": [
                {"name": r[0].lower(), "type": r[1], "comment": (r[2] or "") if len(r) > 2 else ""} for r in rows]})
    return out


@app.post("/api/works/<wid>/doc")
def set_doc(wid):
    u = user()
    get_work(wid, u)
    f = request.files.get("file")
    if f:
        name = os.path.basename((f.filename or "").replace("\\", "/"))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "doc")
            f.save(path)
            text = ontology.read_doc(path, name)
            raw = ontology.read_sheets(path) if name.lower().endswith(".xlsx") else {}
    else:
        text, name, raw = str(body().get("text") or "").strip(), tr("직접 입력"), {}
        if not text:
            raise ontology.OntologyError(tr("업무지시서 내용을 입력하세요."))
    doc = {"name": name, "text": text[:400_000], "raw": raw}
    return jsonify(update_work(wid, u, lambda w: w.update(docs=[*[d for d in w["docs"] if d["name"] != name], doc][-20:], plan=None)))


@app.post("/api/works/<wid>/doc/remove")
def del_doc(wid):
    name = body().get("name")
    return jsonify(update_work(wid, user(), lambda w: w.update(docs=[d for d in w["docs"] if d["name"] != name], plan=None)))


@app.post("/api/works/<wid>/propose")
def propose(wid):
    u, d = user(), body()
    w, c, s = get_work(wid, u), cfg(d.get("conn") or ""), conf()
    if not w["docs"]:
        raise ontology.OntologyError(tr("업무지시서를 먼저 올리세요."))
    a = atlas(u)

    def go(step):
        info = table_info(c, w["tables"], step)
        step(tr("Atlas 의 기존 분류 읽는 중"))
        known = a.classifications()
        step(tr("업무지시서와 테이블을 매핑하는 중"))
        p = ontology.propose(s["llm"], s["gov"]["ca_bundle"], w["docs"], info, known, SECRETS)
        p.update(known=sorted(k["name"] for k in known), schema=info)
        update_work(wid, u, lambda x: x.update(plan=p))
        return p
    return start(u, go)


def sample_rows(c: Settings, info: list, step) -> tuple:
    """테이블마다 몇 행만 읽는다 → ({테이블: 행}, 읽지 못한 테이블)"""
    out, bad = {}, []
    with Impala(c) as imp:
        for t in info:
            n = f"{t['db']}.{t['table']}"
            step(tr("{0} 데이터 읽는 중", n))
            cols = [x["name"] for x in t["columns"] if "<" not in x["type"] and "`" not in x["name"]]
            try:
                out[n] = imp.query(f"SELECT {', '.join(f'`{x}`' for x in cols)} FROM `{t['db']}`.`{t['table']}` LIMIT {autogen.SAMPLE}") if cols else []
            except ImpalaError:
                bad.append(n)
    return out, bad


@app.post("/api/works/<wid>/auto")
def auto_onto(wid):
    """업무지시서 없이 테이블만 보고 제안한다. 업무지시서 제안(plan)과 따로 둔다."""
    u, d = user(), body()
    w, c, s = get_work(wid, u), cfg(d.get("conn") or ""), conf()
    if d.get("sample"):                     # 데이터는 앱 배포자의 권한으로 읽는다
        need_admin()
    a = atlas(u)

    def go(step):
        info = table_info(c, w["tables"], step)
        step(tr("Atlas 의 기존 분류 읽는 중"))
        known, notes = a.classifications(), []
        try:
            r = ranger(u)
            who, lost = {k: v for k, v in r.principals().items() if k != "users"}, {"roles", "groups"} <= set(r.missing)
        except GovError:
            who, lost = {}, True
        if lost:
            notes.append(tr("Ranger 에서 역할과 그룹을 읽지 못해 권한의 대상은 비워 두었습니다."))
        rows, bad = sample_rows(c, info, step) if d.get("sample") else ({}, [])
        if bad:
            notes.append(tr("데이터를 읽지 못해 구조만 본 테이블: {0}", ", ".join(bad)))
        p = autogen.generate(s["llm"], s["gov"]["ca_bundle"], info, known, who, rows, SECRETS, step)
        p.update(known=sorted(k["name"] for k in known), schema=info, notes=notes + p["notes"])
        update_work(wid, u, lambda x: x.update(auto=p))
        return p
    return start(u, go)


@app.post("/api/works/<wid>/apply")
def apply(wid):
    u, d = user(), body()
    w, key = get_work(wid, u), "auto" if d.get("source") == "auto" else "plan"
    if not w.get(key):
        raise ontology.OntologyError(tr("매핑 제안을 먼저 만드세요."))
    cols = {f"{t['db']}.{t['table']}": {c["name"] for c in t["columns"]} for t in w[key]["schema"]}
    p = copy.deepcopy(w[key])
    for k in ("classifications", "tags", "terms", "relations", "policies"):          # 화면에서 고친 내용
        if isinstance(d.get(k), list):
            p[k] = d[k]
    for t in p["tags"]:
        if t["table"] not in cols or (t["column"] and t["column"] not in cols[t["table"]]):
            raise ontology.OntologyError(tr("없는 테이블이나 컬럼입니다: {0}.{1}", t['table'], t['column']))
    for r in p.get("relations") or []:
        for t, c in ((r["from_table"], r["from_column"]), (r["to_table"], r["to_column"])):
            if c not in cols.get(t, ()):
                raise ontology.OntologyError(tr("없는 테이블이나 컬럼입니다: {0}.{1}", t, c))
    a, g = atlas(u), conf()["gov"]

    def go(step):
        res = ontology.apply(a, p, g["glossary"], bool(d.get("propagate")), step, g["relation_tag"])
        tags = [f"{t['classification']}" for t in p["tags"] if t.get("use")]
        ok = {r["target"].split(" ← ")[1] for r in res if r["kind"] == "태그" and r["status"] != "실패"}
        update_work(wid, u, lambda x: x.update({key: {**p, "done": True}}, applied=[t for t in dict.fromkeys([*x["applied"], *tags])
                                                                if t in ok or t in x["applied"]]))
        return {"results": res}
    return start(u, go)


@app.get("/api/works/<wid>/status")
def onto_status(wid):
    """작업의 테이블에 지금 붙어 있는 태그와 용어."""
    u = user()
    w, a, out = get_work(wid, u), atlas(u), []
    for n in w["tables"]:
        e = a.table(*n.split(".", 1))
        out.append({"table": n, "found": bool(e), "tags": e["tags"] if e else [], "terms": e["terms"] if e else [],
                    "columns": [{"name": k, "tags": v["tags"]} for k, v in e["columns"].items() if v["tags"]] if e else []})
    return jsonify(out)


# ---------------------------------------------------------------- 권한
@app.get("/api/ranger")
def ranger_view():
    u = user()
    r = ranger(u)
    return jsonify(policies=[gov.brief(p) for p in r.policies()], principals=r.principals(), missing=r.missing, masks=tr_values(gov.MASKS),
                   kinds=tr_values(gov.KINDS), service=r.service, tags=sorted(c["name"] for c in atlas(u).classifications()))


def policy_plan(r: Ranger, rules) -> tuple:
    r.now = r.policies()
    plans = gov.plan_policies([x for x in rules or [] if isinstance(x, dict)], r.now, r.service)
    return plans, hashlib.sha256(json.dumps(plans, sort_keys=True).encode()).hexdigest()


@app.post("/api/ranger/plan")
def ranger_plan():
    u, rules = user(), [x for x in body().get("rules") or [] if isinstance(x, dict)]
    r = ranger(u)
    plans, sig = policy_plan(r, rules)
    me, old = r.me(u), {p.get("id"): p for p in r.now}
    return jsonify(sig=sig, plans=[{"action": a, **gov.brief(p), "notes": gov.plan_notes(p, old.get(p.get("id")), rules, me)} for a, p in plans])


SAMPLES = {"date": "2026-12-29", "timestamp": "2026-12-29 10:20:30", "boolean": "true"}


@app.post("/api/ranger/try")
def ranger_try():
    """Custom 마스킹 식을 예시 값 하나로 계산해 본다. 배포한 사람의 권한으로 실행되므로 관리자만, 테이블을 읽지 않는 식만 받는다."""
    need_admin()
    d = body()
    expr, out = gov.check_expr(d.get("expr")), []
    if re.search(r"\bselect\b", gov.bare(expr), re.I):
        raise GovError(tr("다른 테이블을 읽는 식은 여기서 시험할 수 없습니다."))
    kinds = [t for t in dict.fromkeys(str(x).lower().replace(" ", "") for x in (d.get("types") or ["string"])[:50])
             if re.fullmatch(r"(string|(var)?char\(\d+\)|(tiny|small|big)?int|float|double|decimal(\(\d+,\d+\))?|date|timestamp|boolean)", t)][:6] or ["string"]
    with Impala(cfg(d.get("conn") or "")) as imp:
        for t in kinds:
            base = t.split("(")[0]
            v = str(d.get("sample") or "")[:200] if base in ("string", "char", "varchar") else SAMPLES.get(base, "12345" if base != "tinyint" else "123")
            lit = v.replace("\\", "\\\\").replace("'", "\\'")
            row = {"type": t, "sample": v, "value": None, "result": "", "error": ""}
            try:
                got = imp.query("SELECT CAST(x.v AS STRING), typeof(x.v) FROM (SELECT " + expr.replace("{col}", f"CAST('{lit}' AS {t.upper()})") + " AS v) x")[0]
                row.update(value=got[0], result=str(got[1]).lower())
            except ImpalaError as e:
                row["error"] = str(e)[:400]
            out.append(row)
    return jsonify(out)


@app.post("/api/ranger/apply")
def ranger_apply():
    d, u = body(), user()
    r = ranger(u)
    plans, sig = policy_plan(r, d.get("rules"))
    if sig != d.get("sig"):
        raise GovError(tr("미리 본 뒤에 Ranger 정책이 바뀌었습니다. 다시 확인하세요."))
    out = []
    for a, p in plans:
        row = {**gov.brief(p), "status": "이미 있음", "message": ""}
        try:
            if a != "none":
                got = r.call("POST", "/public/v2/api/policy", body=p) if a == "create" \
                    else r.call("PUT", f"/public/v2/api/policy/{int(p['id'])}", body=p)
                row.update(status="완료", id=got.get("id"))
        except GovError as e:
            row.update(status="실패", message=str(e))
        out.append(row)
    if d.get("work"):
        done = [{"id": x["id"], "name": x["name"], "tag": x["tag"]} for x in out if x["status"] != "실패"]
        update_work(d["work"], u, lambda w: w.update(policies=[*[p for p in w["policies"] if p["id"] not in {x["id"] for x in done}], *done]))
    return jsonify(results=out)


# ---------------------------------------------------------------- 그래프
@app.get("/api/graph/scopes")
def graph_scopes():
    a = atlas(user())
    return jsonify(dbs=a.databases(), glossaries=a.glossaries(), glossary=conf()["gov"]["glossary"], relation_tag=conf()["gov"]["relation_tag"])


@app.post("/api/graph")
def graph_build():
    d, u = body(), user()
    a, names, db = atlas(u), None, str(d.get("db") or "").strip().lower()
    if not db:
        w = get_work(d.get("work"), u)
        names = w["tables"]

    def go(step):
        if not db and w.get("sources"):
            record_sources(w["id"], u, {}, step)
        return graph.build(a, names, db, step)
    return start(u, go)


@app.post("/api/graph/source")
def source_add():
    """이미 적재한 테이블에 원본 파일을 연결한다. 실제로 있는 경로만 받는다."""
    need_admin()
    d, u, c = body(), user(), cfg()
    table, uri = str(d.get("table") or "").strip().lower(), origins.clean(d.get("path"))
    ozone = uri.startswith("ofs://")
    s = get_store(c, "ozone" if ozone else "hdfs")
    path = re.sub(r"^\w+://[^/]+", "", uri)
    folder = check_folder(c, "ozone" if ozone else "hdfs", os.path.dirname(path))
    if not s.exists(f"{folder}/{os.path.basename(path)}"):
        raise GovError(tr("그 경로에 파일이 없습니다: {0}", uri))
    if not origins.register(atlas(u), table, [uri]):
        raise GovError(tr("Atlas 에 아직 없는 테이블입니다: {0}", table))
    return jsonify(ok=True)


@app.get("/api/graph/terms")
def graph_terms():
    return jsonify(graph.terms(atlas(user()), request.args.get("glossary", "")))


@app.get("/api/graph/lineage")
def graph_lineage():
    return jsonify(graph.lineage(atlas(user()), request.args.get("guid", "")))


@app.post("/api/graph/policies")
def graph_policies():
    d, r = body(), ranger(user())
    name = str(d.get("table") or "").lower()
    if "." not in name:
        abort(400, tr("테이블 이름이 올바르지 않습니다."))
    tags = {str(k): [str(x) for x in v] for k, v in (d.get("tags") or {}).items()}
    return jsonify(graph.policies_for(name, tags, r.hive_policies(), r.policies(), gov.describe))


def ends(d: dict) -> list:
    v = [str(d.get(k) or "").strip().lower() for k in ("from", "from_column", "to", "to_column")]
    if not all(v) or "." not in v[0] or "." not in v[2]:
        raise GovError(tr("연결할 두 컬럼을 모두 고르세요."))
    return v


@app.post("/api/graph/relation")
def relation_add():
    d, u = body(), user()
    return jsonify(status=graph.relate(atlas(u), conf()["gov"]["relation_tag"], *ends(d), str(d.get("label") or "").strip()[:100]) or "완료")


@app.post("/api/graph/relation/remove")
def relation_remove():
    """이 앱의 관계 태그만 뗀다. 다른 이름의 분류는 건드리지 않는다."""
    d, tag = body(), conf()["gov"]["relation_tag"]
    if d.get("tag") != tag:
        raise GovError(tr("관계 태그 {0} 로 등록한 관계만 여기서 해제할 수 있습니다.", tag))
    atlas(user()).untag(tag, str(d.get("guid") or ""))
    return jsonify(ok=True)


# ---------------------------------------------------------------- 관리
@app.get("/api/me")
def me():
    u, s = user(), conf()
    k, kind = login(u), s["gov"]["auth"]
    c = cfg()
    return jsonify(user=u, admin=is_admin(u), auth=kind, login=k and k["name"], max_mb=MAX_MB,
                   conns=[p["name"] for p in s["impala"]], conn=s["default_impala"], db=s["default_db"], dbs=c.allowed_dbs,
                   folders={"hdfs": c.hdfs_default_dir, "ozone": c.ozone_default_dir}, llm=bool(s["llm"]["base_url"] and s["llm"]["model"]),
                   ext=files.EXTENSIONS, ddl_ext=bulk.DDL_EXTENSIONS, doc_ext=ontology.DOC_EXT)


@app.post("/api/login")
def login_set():
    """로그인 정보는 메모리에만 두고 화면으로 돌려보내지 않는다."""
    d, u = body(), user()
    kind = conf()["gov"]["auth"]
    if kind == "kerberos":
        raise GovError(tr("Kerberos 방식은 따로 로그인하지 않습니다."))
    if kind == "basic":
        name = str(d.get("user") or u).strip()
        c = {"kind": "basic", "user": name, "name": name, "password": str(d.get("password") or ""), "exp": time.time() + 8 * 3600}
        g = conf()["gov"]
        Atlas(gov.clean_url(g["atlas_url"], "/api/atlas"), c, g["ca_bundle"]).classifications()      # 맞는 정보인지 바로 확인한다
        CREDS[u] = c
        return jsonify(name=name)
    if d.get("password"):
        got = gov.knox_login(conf()["gov"], u, str(d["password"]))
    else:
        got = {"token": re.sub(r"\s+", "", str(d.get("token") or "")), "passcode": str(d.get("passcode") or "").strip()}
    c = gov.jwt_claims(got["token"])
    if not c:
        raise GovError(tr("Knox 토큰 형식이 아닙니다."))
    if str(c.get("sub", "")).split("@")[0].lower() != u.lower():
        raise GovError(tr("토큰의 사용자({0})가 로그인 사용자({1})와 다릅니다.", c.get('sub'), u))
    CREDS[u] = {**got, "kind": "knox", "name": c.get("sub"), "exp": c.get("exp")}
    return jsonify(name=c.get("sub"))


@app.delete("/api/login")
def login_clear():
    CREDS.pop(user(), None)
    return jsonify(ok=True)


def known_connections() -> list:
    try:
        import cml.data_v1 as cmldata
        return sorted(c["name"] for c in cmldata.get_project_dataconnections() if str(c.get("type", "")).upper() == "IMPALA")
    except Exception:           # 라이브러리 버전에 따라 함수가 없거나 조회가 막혀 있을 수 있다
        return []


@app.get("/api/settings")
def settings_get():
    c = cfg()
    return jsonify(settings=conf(), auths=tr_values(gov.AUTH), llm_auths=tr_values(ontology.LLM_AUTH), llm_status=llm_status(), docs_status=docs_api.status(), available=known_connections(), limits={"HDFS": c.allowed_hdfs, "Ozone": c.allowed_ozone, "DB": c.allowed_dbs},
                   editable=is_admin(user()) and os.environ.get("LOCK_SETTINGS") != "1")


@app.post("/api/settings")
def settings_set():
    need_admin()
    if os.environ.get("LOCK_SETTINGS") == "1":
        abort(403, tr("설정 변경이 잠겨 있습니다."))
    d = body()
    with LOCK:
        cur = conf()
        before, llm, docs = dict(cur["gov"]), dict(cur["llm"]), dict(cur["docs"])
        for k, v in d.items():
            if k in ("hdfs", "ozone", "gov", "llm", "docs") and isinstance(v, dict):
                cur[k].update({x: str(y).strip() for x, y in v.items() if x in cur[k]})
            elif k in ("default_impala", "default_db", "staging_db"):
                cur[k] = str(v).strip()
            elif k == "impala" and isinstance(v, list):
                keep = {"name", "kind", *store.DIRECT_KEYS}
                cur[k] = [{a: b for a, b in p.items() if a in keep} for p in v if p.get("name") and p.get("kind") in ("cml", "direct")]
        for p in cur["impala"]:
            if p["kind"] == "direct":
                p["port"] = int(p.get("port") or 21050)
        g = cur["gov"]
        for k, suffix in (("atlas_url", "/api/atlas"), ("ranger_url", ""), ("knox_url", "")):
            if g[k] != before[k]:
                g[k] = gov.clean_url(g[k], suffix)
        if g["auth"] not in gov.AUTH:
            raise store.SettingsError(tr("인증 방식이 올바르지 않습니다."))
        if not ontology.TAG_NAME.match(g["relation_tag"]):
            raise store.SettingsError(tr("관계 태그 이름은 영문으로 시작하고 영문, 숫자, 밑줄만 쓸 수 있습니다."))
        for k in ("atlas_url", "ranger_url", "knox_url"):
            if cur["gov"][k] != before[k] and cur["gov"][k] and not cur["gov"][k].startswith("https://"):
                raise store.SettingsError(tr("Atlas, Ranger, Knox 주소는 https:// 로 시작해야 합니다. 로그인 토큰이 암호화 없이 나가지 않게 하기 위해서입니다."))
        cur["llm"]["cdp_url"] = gov.clean_url(cur["llm"]["cdp_url"])
        if cur["llm"]["auth"] not in ontology.LLM_AUTH:
            raise store.SettingsError(tr("LLM 인증 방식이 올바르지 않습니다."))
        if cur["llm"]["cdp_url"] != llm["cdp_url"] and cur["llm"]["cdp_url"] and not cur["llm"]["cdp_url"].startswith("https://"):
            raise store.SettingsError(tr("CDP 콘솔 주소는 https:// 로 시작해야 합니다."))
        if cur["llm"]["base_url"] != llm["base_url"]:
            SECRETS.pop("llm:token", None)  # 토큰은 입력할 때의 주소로만 보낸다
        if any(g[k] != before[k] for k in ("atlas_url", "ranger_url", "knox_url", "auth", "ca_bundle")):
            CREDS.clear()                   # 주소가 바뀌면 이미 입력한 비밀번호가 새 주소로 나가지 않게 다시 로그인받는다
        docs_api.check_settings(cur, docs, SECRETS)
        store.save(cur)
    return jsonify(ok=True)


@app.post("/api/secret")
def secret_set():
    need_admin()
    d = body()
    key, value = str(d.get("key") or ""), str(d.get("value") or "").strip()
    if not (key.startswith("impala:") or key in ("llm:token", "llm:cdp_id", "llm:cdp_key", *docs_api.SECRET_KEYS)):
        abort(400, tr("알 수 없는 항목입니다."))
    if key in ("llm:token", "docs:token", "docs:embed_token", "docs:model_token"):
        value = re.sub(r"\s+|^Bearer\s+", "", value, flags=re.I)
        if value and gov.jwt_claims(value).get("exp", time.time() + 1) < time.time():
            raise ontology.OntologyError(tr("이미 만료된 토큰입니다. 새로 발급받은 토큰을 넣으세요."))
    SECRETS[key] = value
    return jsonify(ok=True)


def llm_status() -> dict:
    """비밀값 대신 어디서 온 값인지와 만료 시각만 알려 준다."""
    def where(key, env):
        return tr("입력함") if SECRETS.get(key) else tr("환경변수") if os.environ.get(env) else ""
    return {"token": where("llm:token", "LLM_API_KEY"), "exp": gov.jwt_claims(SECRETS.get("llm:token") or os.environ.get("LLM_API_KEY", "")).get("exp"),
            "cdp_id": where("llm:cdp_id", "CDP_ACCESS_KEY_ID"), "cdp_key": where("llm:cdp_key", "CDP_PRIVATE_KEY")}


@app.post("/api/test")
def test():
    d, u = body(), user()
    what, c = d.get("what"), cfg(d.get("conn") or "")
    if what == "impala":
        with Impala(c) as imp:
            imp.query("SELECT 1")
    elif what in ("hdfs", "ozone"):
        get_store(c, what).listdir("/")
    elif what == "atlas":
        return jsonify(message=tr("분류 {0}개", len(atlas(u).classifications())))
    elif what == "ranger":
        return jsonify(message=tr("태그 정책 {0}개", len(ranger(u).policies())))
    elif what == "llm":
        s = conf()
        ontology.ask_llm(s["llm"], s["gov"]["ca_bundle"], [{"role": "user", "content": "OK 라고만 답하세요."}], 200, SECRETS)
    elif what in ("docs", "embed", "image", "rerank"):
        return jsonify(message=docs_api.test(what))
    else:
        abort(400, tr("알 수 없는 테스트입니다."))
    return jsonify(message="")


docs_api.install(sys.modules[__name__])


# ---------------------------------------------------------------- 화면
@app.get("/")
def index():
    return send_from_directory(os.path.join(HERE, "static"), "index.html")


@app.get("/static/<path:name>")
def static_file(name):
    return send_from_directory(os.path.join(HERE, "static"), name)


@app.get("/brand-logo")
def brand_logo():
    """data-assistant 와 같은 로고 파일(cloudera_logo.png)을 앱 폴더에 두면 쓴다. 없으면 화면이 글자로 대신한다."""
    for n in ("cloudera_logo.png", "cloudera_logo.svg"):
        for folder in (HERE, os.path.dirname(HERE)):
            if os.path.isfile(os.path.join(folder, n)):
                return send_from_directory(folder, n)
    abort(404, tr("로고 파일이 없습니다."))


if __name__ == "__main__":
    from waitress import serve
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    port = int(os.environ.get("CDSW_APP_PORT") or 8100)
    log.info("http://127.0.0.1:%s", port)
    serve(app, host="127.0.0.1", port=port, threads=16, max_request_body_size=MAX_MB << 20, channel_timeout=600)
