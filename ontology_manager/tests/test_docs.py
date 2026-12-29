import io
import json
import zipfile

import pytest
import requests

import doc_extract as X
import fake_search
from test_app import web  # noqa: F401
from test_loader import cluster  # noqa: F401


def picture(color="#5455f0", size=(300, 200), fmt="PNG"):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", size, color)
    ImageDraw.Draw(im).line((0, 0, *size), fill="white", width=5)
    b = io.BytesIO()
    im.save(b, fmt)
    return b.getvalue()


def docx(paras, tail=""):
    """paras: 문자열 또는 이미지 bytes"""
    b, rel, body = io.BytesIO(), "", ""
    with zipfile.ZipFile(b, "w") as z:
        for n, p in enumerate(paras):
            if isinstance(p, bytes):
                z.writestr(f"word/media/i{n}.png", p)
                rel += f'<Relationship Id="r{n}" Target="media/i{n}.png"/>'
                body += f'<w:p><w:r><w:drawing><a:blip r:embed="r{n}"/></w:drawing></w:r></w:p>'
            else:
                body += f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>"
        z.writestr("word/document.xml", f'{tail}<w:document xmlns:w="w" xmlns:a="a" xmlns:r="r"><w:body>{body}</w:body></w:document>')
        z.writestr("word/_rels/document.xml.rels", f"<Relationships>{rel}</Relationships>")
    return b.getvalue()


PLAN = [("출금 업무는 영업일 16시까지 접수한다."), picture(), "한도를 넘으면 지점장이 승인한다."]


@pytest.fixture
def docs(web, monkeypatch):  # noqa: F811
    import docs_api
    monkeypatch.setenv("ADMIN_USERS", "me")
    docs_api.DLS.clear()
    web.A = __import__("app")
    web.A.SECRETS.clear()
    s = web.os = fake_search.Search()
    web("settings", {"docs": {"url": s.url, "auth": "basic", "user": "os", "embed_url": s.url + "/v1", "embed_model": "e5", "embed_input": "e5"}})
    web("secret", {"key": "docs:password", "value": "ospw"})
    web("secret", {"key": "docs:embed_token", "value": "t"})
    web("docs/classes", {"classes": [{"name": "공개", "roles": ["doc_public"]}, {"name": "기밀", "roles": ["doc_secret"]}, {"name": "미정", "roles": []}]})

    def put(files, cls="기밀", code=200, **kw):
        r = web.c.post("/api/docs/stage", data={"files": [(io.BytesIO(v), k) for k, v in files.items()]}, headers=web.h).get_json()
        web.up = r
        return web("docs/load", {"stage": r["stage"], "files": [f["id"] for f in r["files"]], "index": "docs_t", "classification": cls, "size": 200, "overlap": 0, "confirm": True, **kw}, code)
    web.put = put
    yield web
    web.A.SECRETS.clear()


def all_docs(s):
    return [d for ix in ("docs_t", "docs_t_images") for d in s.docs.get(ix, {}).values()]


def test_image_goes_with_its_text_and_link_opens(docs):
    r = docs.put({"출금 지침[1].docx": docx(PLAN)})["results"][0]
    assert (r["status"], r["images"]) == ("완료", 1)
    hit = docs("docs/search", {"index": "docs_t", "q": "출금 접수 시간"})["hits"][0]
    url = hit["images"][0]["url"]
    assert f"]({url})" in hit["text"] and hit["text"].count("[") == 1 and "vector" not in hit
    img = docs.c.get(url, headers=docs.h)
    assert img.data.startswith(b"\x89PNG") and img.mimetype == "image/png" and img.headers["Cache-Control"] == "no-store"
    assert not any("doc-image" in t for b in docs.os.inputs for t in b["input"])        # 링크는 임베딩하지 않는다
    assert docs.os.inputs[-1]["input"][0].startswith("query: ") and docs.os.inputs[0]["input"][0].startswith("passage: ")


def test_every_stored_item_has_roles_and_dls_hides_text_and_image(docs):
    docs.put({"a.docx": docx(PLAN)})
    assert all(d["ranger_role"] == ["doc_secret"] for d in all_docs(docs.os)) and len(all_docs(docs.os)) >= 2
    url = docs("docs/search", {"index": "docs_t", "q": "출금"})["hits"][0]["images"][0]["url"]
    docs.os.roles = ["doc_public"]
    assert docs("docs/search", {"index": "docs_t", "q": "출금"})["hits"] == []
    assert docs.c.get(url, headers=docs.h).status_code == 404


def test_refuses_document_without_role(docs):
    r = docs.put({"a.txt": "본문".encode()}, cls="미정", code=400)
    assert "역할" in r["error"] and not docs.os.docs
    assert "등급" in docs.put({"a.txt": b"x"}, cls="없는등급", code=400)["error"]


def test_change_roles_updates_everything_without_embedding(docs):
    docs.put({"a.docx": docx(PLAN)})
    n, rid = len(docs.os.inputs), docs("docs")["docs"][0]["id"]
    docs.os.roles = []                                   # 앱 계정이 못 보는 문서도 바꿀 수 있어야 한다
    assert docs("docs/access", {"ids": [rid], "classification": "공개"})["results"][0]["status"] == "완료"
    assert {tuple(d["ranger_role"]) for d in all_docs(docs.os)} == {("doc_public",)} and len(docs.os.inputs) == n
    assert docs("docs")["docs"][0]["roles"] == ["doc_public"]
    docs.os.fail_ids = lambda op, i: op == "update" and i.endswith("-0")
    assert docs("docs/access", {"ids": [rid], "classification": "기밀"})["results"][0]["status"] == "실패"
    assert docs("docs")["docs"][0]["state"] == "bad"


def test_failed_load_leaves_nothing_and_keeps_old_version(docs):
    docs.put({"a.docx": docx(PLAN)})
    before = {k: dict(v) for k, v in docs.os.docs.items()}
    docs.os.fail_ids = lambda op, i: op == "index" and i.endswith("-0")
    assert docs.put({"a.docx": docx(["새 내용", picture("#000")])})["results"][0]["status"] == "실패"
    assert docs.os.docs == before
    docs.os.fail_ids = lambda op, i: False
    assert docs.put({"a.docx": docx(["새 내용"])}, cls="공개")["results"][0]["replaced"]
    assert [d["text"] for d in all_docs(docs.os)] == ["새 내용"] and len(docs("docs")["docs"]) == 1


def test_delete_removes_text_and_images(docs):
    docs.put({"a.docx": docx(PLAN)})
    assert docs("docs/delete", {"ids": [docs("docs")["docs"][0]["id"]]})["results"][0]["status"] == "완료"
    assert not all_docs(docs.os) and not docs("docs")["docs"]


def test_dls_check_and_confirmation(docs):
    assert "확인" in docs.put({"a.txt": "가나다".encode()}, code=400, confirm=False)["error"]
    assert docs("docs/check", {})["on"] is True
    docs.put({"a.txt": "가나다".encode()}, confirm=False)
    docs.os.dls = False
    assert docs("docs/check", {})["on"] is False and not docs.os.docs["docs_om_probe"]
    docs.put({"b.txt": "가나다".encode()}, code=400, confirm=False)


def test_dls_check_needs_a_visible_document_too(docs):
    docs.os.roles = []                                   # 아무것도 안 보이는 것을 '권한이 켜졌다'고 하면 안 된다
    assert "doc_public, doc_secret" in docs("docs/check", {}, code=400)["error"]
    assert docs("docs")["dls"] is None and not docs.os.docs["docs_om_probe"]
    docs.os.roles, docs.os.mget_dls = ["doc_public"], False
    assert docs("docs/check", {})["on"] is True


def test_server_error_without_reason_shows_its_type():
    import vectors as V
    def msg(body):
        r = requests.Response()
        r.status_code, r._content = 500, json.dumps(body).encode()
        return V.Search._message(r)
    npe = {"type": "null_pointer_exception", "reason": None}
    assert msg({"error": {**npe, "root_cause": [npe]}, "status": 500}) == "null_pointer_exception"
    assert msg({"error": {**npe, "caused_by": {"type": "x", "reason": "why"}}}) == "null_pointer_exception / x: why"
    assert msg({"error": {"type": "a", "reason": "plain", "root_cause": [{"type": "a", "reason": "plain"}]}}) == "plain"
    assert "Server Error" in msg({"servlet": "s", "message": "Server Error", "status": "500"})


def test_role_simulation(docs):
    docs.os.dls = False
    docs.put({"p.txt": "공개 안내문".encode()}, cls="공개")
    docs.put({"s.txt": "기밀 안내문".encode()})
    names = lambda r: {h["doc_name"] for h in docs("docs/search", {"index": "docs_t", "q": "안내문", "roles": r})["hits"]}  # noqa: E731
    assert (names(["doc_public"]), names([])) == ({"p.txt"}, {"p.txt", "s.txt"})


def test_only_named_admin(docs, monkeypatch):
    other = docs.new("kim")
    for p, b in (("docs", None), ("docs/load", {}), ("docs/access", {}), ("docs/delete", {}), ("docs/search", {}), ("docs/check", {}), ("docs/inspect", {})):
        assert other.raw(p, b).status_code == 403, p
    assert other.c.get("/doc-image/docs_t/x", headers=other.h).status_code == 403
    monkeypatch.delenv("ADMIN_USERS")
    monkeypatch.delenv("PROJECT_OWNER", raising=False)
    assert docs.raw("docs").status_code == 403


def test_index_rules_and_model_mismatch(docs):
    for bad in ("other", "docs_x_images", "docs_x/../y", "docs_*"):
        docs.put({"a.txt": b"x"}, code=400, index=bad)
    docs.put({"a.txt": b"abc"})
    docs("settings", {"docs": {"embed_model": "other"}})
    assert "임베딩 설정" in docs.put({"b.txt": b"abc"})["results"][0]["error"]


def test_url_change_forgets_secrets_and_needs_https(docs):
    assert "https" in docs("settings", {"docs": {"url": "http://evil.example"}}, 400)["error"]
    assert docs.A.SECRETS["docs:password"]
    docs("settings", {"docs": {"url": "https://other.example/os", "embed_url": "https://other.example/v1"}})
    assert not {"docs:password", "docs:embed_token"} & set(docs.A.SECRETS)


def test_embed_token_not_sent_to_other_host(docs):
    docs.A.SECRETS.pop("docs:embed_token")
    assert "토큰" in docs("test", {"what": "embed"}, 400)["error"]


def test_caption_is_searchable(docs, monkeypatch):
    seen = []
    monkeypatch.setattr("ontology.ask_llm", lambda llm, ca, m, *a: seen.append(m) or "<think>x</think>출금 승인 흐름도")
    docs.put({"a.docx": docx(PLAN)}, caption=True)
    h = docs("docs/search", {"index": "docs_t", "q": "승인 흐름도"})["hits"][0]
    assert "[이미지 설명] 출금 승인 흐름도" in h["text"] and seen[0][0]["content"][1]["image_url"]["url"].startswith("data:image/png")


def drawing(tmp_path):
    """43쪽처럼 테두리 안에 선으로 그린 그림 둘과 옆의 글이 있는 PDF"""
    def text(x, y, t):
        return f"BT /F1 10 Tf {x} {y} Td ({t}) Tj ET\n"
    ops = ""
    for y, word in ((500, "condenser water drops"), (300, "drain hose slope angle")):
        ops += f"1 w 40 {y} 160 120 re S\n" + "".join(f"{50 + i * 15} {y + 10} m {60 + i * 14} {y + 100} l S\n" for i in range(9)) + text(90, y + 60, "15 deg")
        ops += "".join(text(230, y + 100 - i * 14, f"{word} line {i}") for i in range(7))
    ops += "0.5 w 40 250 500 0 re S\n" + text(40, 200, "plain text only") + "20 100 12 12 re f\n"
    objs = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
            "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            f"<</Length {len(ops)}>>stream\n{ops}endstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = "%PDF-1.4\n", []
    for n, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{n} 0 obj{o}endobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{a:010d} 00000 n \n" for a in at) + f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{x}\n%%EOF"
    return out.encode("latin-1")


def test_line_drawings_are_cut_whole_and_joined_to_their_text(tmp_path):
    from PIL import Image
    d = read(tmp_path, "m.pdf", drawing(tmp_path))
    ims = list(d.images.values())
    assert [i["page"] for i in ims] == [1, 1] and all("15 deg" in i["near"] for i in ims)       # 구분선과 작은 아이콘은 뺀다
    assert "condenser" in ims[0]["near"] and "drain" not in ims[0]["near"]
    assert 400 < Image.open(io.BytesIO(ims[0]["data"])).width < 520                             # 테두리째 한 장
    parts = X.chunks(d, 100, 0)
    assert parts[0]["images"] == [ims[0]["id"]] and "condenser" in parts[0]["text"]
    assert next(c for c in parts if "drain hose slope angle line 5" in c["text"])["images"] == [ims[1]["id"]]


def test_pdf_falls_back_to_embedded_images(tmp_path, monkeypatch):
    monkeypatch.setattr("pdf_figures.pages", lambda p: (_ for _ in ()).throw(ImportError("x")))
    d = read(tmp_path, "m.pdf", drawing(tmp_path))
    assert not d.images and "도면" in d.notes[0] and "condenser" in d.pages[0][1]


LIST = "설비번호,설비명,등급,이미지,그림에만_보이는_상태\nEQ-001,CNC 선반,공개,원본/EQ-001_CNC_선반.png,\nEQ-002,머시닝센터,기밀,원본/EQ-002_머시닝센터.png,경광등이 빨간색\n"


def test_image_files_with_list(docs, monkeypatch):
    import unicodedata
    answer = '```json\n{"caption": "공작기계 위의 경광등", "kind": "그림", "category": "설비 > 공작기계", "details": "유리문", "colors": ["본체 흰색", "경광등 빨간색"], "shapes": {"본체": "네모"}, "text": "EQ-002", "state": "없음"}\n```'
    monkeypatch.setattr("ontology.ask_llm", lambda *a: answer)
    files = {unicodedata.normalize("NFD", "EQ-001_CNC_선반.png"): picture("#1565c0"), "EQ-002_머시닝센터.png": picture("#c62828"), "목록.csv": LIST.encode("cp949")}
    r = docs.put(files, cls="공개", caption=True, list_class=True)
    assert [x["status"] for x in r["results"]] == ["완료", "완료"]
    seen = docs("docs/inspect", {"stage": docs.up["stage"]})
    assert (seen["rows"], seen["used"], seen["lists"][0]["rows"]) == (2, 2, 2) and [f["cls"] for f in seen["files"]] == ["공개", "기밀"]
    assert seen["files"][0]["thumbs"][0]["src"].startswith("data:image/jpeg")
    hit = next(h for h in docs("docs/search", {"index": "docs_t", "q": "빨간색 경광등이 켜진 설비"})["hits"] if "EQ-002" in h["doc_name"])
    info = dict(hit["images"][0]["info"])
    assert (info["카테고리"], info["기타 정보"]) == ("설비 > 공작기계", "유리문")
    assert (info["설비명"], info["색상"], info["모양"], info["주요 색"]) == ("머시닝센터", "본체 흰색, 경광등 빨간색", "본체 네모", "빨간색") and "상태" not in info and "이미지" not in info
    assert "그림에만 보이는 상태: 경광등이 빨간색" in hit["text"] and hit["ranger_role"] == ["doc_secret"] and hit["images"][0]["caption"]
    assert {d["ranger_role"][0] for d in all_docs(docs.os) if "EQ-001" in unicodedata.normalize("NFC", d["doc_name"])} == {"doc_public"}
    docs.put(files, cls="공개")                                  # 목록의 등급을 쓰지 않으면 고른 등급으로
    assert {d["ranger_role"][0] for d in all_docs(docs.os)} == {"doc_public"}


def test_list_problems_stop_before_saving(docs):
    pic = {"EQ-001_CNC_선반.png": picture()}
    assert "극비" in docs.put({**pic, "l.csv": LIST.replace("공개", "극비").encode()}, code=400, list_class=True)["error"]
    assert "이미지 목록" in docs.put({**pic, "l.csv": b"a,b\n"}, code=400)["error"]
    assert "Excel" in docs.put({**pic, "l.xlsx": b"zz"}, code=400)["error"]
    assert not all_docs(docs.os)


def test_find_row_and_colors(tmp_path):
    import image_info as I
    import openpyxl
    wb = openpyxl.Workbook()
    for row in (["설비 이미지 목록"], ["번호", "이름"], ["EQ-003", "프레스"], ["EQ-030", "충방전기"], ["EQ-030", "둘째"]):
        wb.active.append(row)
    wb.save(tmp_path / "l.xlsx")
    rows = I.read_list(str(tmp_path / "l.xlsx"), "l.xlsx")
    assert dict(I.find_row("현장 EQ-003 (2).jpg", rows))["이름"] == "프레스"
    assert I.find_row("EQ-0031.jpg", rows) is None and I.find_row("EQ-030.jpg", rows) is None        # 다른 번호, 두 줄이 맞음
    assert [I.color_name(*c) for c in ((200, 30, 30), (21, 101, 192), (120, 144, 156), (76, 45, 40), (249, 168, 37), (255, 255, 255))] == ["빨간색", "파란색", "회색", "갈색", "주황색", "흰색"]
    assert I.parse("그냥 설명") == {"caption": "그냥 설명"}


def test_inspect_reports_problems(docs):
    r = docs.c.post("/api/docs/stage", data={"files": [(io.BytesIO(docx(PLAN)), "a.docx"), (io.BytesIO(b"zz"), "b.pdf"), (io.BytesIO(b"z"), "c.exe")]}, headers=docs.h).get_json()
    assert r["skipped"] == ["c.exe"]
    a, b = docs("docs/inspect", {"stage": r["stage"]})["files"]
    assert a["images"] == 1 and a["thumbs"] and "PDF" in b["error"]


def read(tmp_path, name, raw):
    (tmp_path / name).write_bytes(raw)
    return X.read(str(tmp_path / name), name)


def test_extract_edges(tmp_path):
    logo = picture("#111")
    d = read(tmp_path, "a.docx", docx([x for i in range(5) for x in (f"글 {i}", logo)] + [picture("#fff", (20, 20)), b"not an image"]))
    assert not d.images and d.skipped >= 3                       # 반복 로고, 아이콘, 깨진 그림
    with pytest.raises(X.DocError):
        read(tmp_path, "b.docx", docx(["x"], '<!DOCTYPE a [<!ENTITY b "c">]>'))
    with pytest.raises(X.DocError, match="HWPX"):
        read(tmp_path, "c.hwp", b"x")
    assert read(tmp_path, "d.txt", "한글".encode("cp949")).pages[0][1] == "한글"
    big = read(tmp_path, "e.docx", docx(["글", picture(size=(3000, 1000))]))
    assert max((i["width"], i["height"]) for i in big.images.values())[0] == 1600


def test_chunks_lose_no_text_and_respect_size():
    d = X.Doc("a.txt")
    src = "".join(chr(0xAC00 + i % 900) for i in range(3000)) + "\n" + "문장입니다. " * 200
    d.pages = [(None, src)]
    cs = X.chunks(d, 300, 0)
    squash = lambda s: "".join(s.split())  # noqa: E731
    assert squash("".join(c["text"] for c in cs)) == squash(src) and max(len(c["text"]) for c in cs) <= 300


def url_of(raw):
    return X.data_url(X.Doc("a").images.setdefault("i", dict(zip(("data", "mime"), X.shrink(raw)[:2]))))


def with_models(docs, **kw):
    docs("settings", {"docs": {"image_model": "vl", "rerank_model": "rr", **kw}})


def test_rrf_uses_ranks_only():
    import vectors as V
    got = V.rrf([("keyword", ["A", "C", "B"]), ("vector", ["D", "B", "A"])])
    assert {k: round(s, 4) for k, (s, _) in got.items()} == {"A": .0323, "B": .032, "C": .0161, "D": .0164} and got["A"][1] == {"keyword": 1, "vector": 3}


def test_image_vector_finds_what_text_does_not_say(docs):
    with_models(docs, rerank_model="")
    leak, belt = picture("#111"), picture("#0a0")
    docs.os.pictures = {url_of(leak): "바닥에 기름이 샌 유압 프레스", url_of(belt): "상자가 놓인 벨트"}
    docs.put({"press.docx": docx(["설비 하나", leak]), "belt.docx": docx(["설비 둘", belt])})
    q = {"index": "docs_t", "q": "기름이 샌 유압 프레스 사진"}
    h = docs("docs/search", q)["hits"][0]
    assert h["doc_name"] == "press.docx" and h["ranks"]["image"] == 1 and h["images"]
    n = len(docs.os.inputs)
    docs("docs/search", {**q, "q": "설비"})                  # 이미지를 찾는 질문이 아니면 이미지 모델을 부르지 않는다
    assert len(docs.os.inputs) == n + 1
    docs.os.roles = []
    assert docs("docs/search", q)["hits"] == []
    assert all("image_vector" in d for d in docs.os.docs["docs_t_images"].values())


def test_image_result_is_not_buried_by_text_or_reranker(docs):
    import vectors as V
    assert V.weave(["p", "q"], ["a", "p", "b"]) == ["p", "a", "q", "b"] and V.weave([], ["a", "b"]) == ["a", "b"]
    with_models(docs)
    pic = picture("#123")
    docs.os.pictures = {url_of(pic): "빨간 삼각콘"}
    docs.put({"cart.docx": docx(["운반차", pic]), **{f"t{i}.txt": f"삼각콘 사진 관리 {i}".encode() for i in range(12)}})
    docs.os.rerank = lambda b: (200, {"results": [{"index": i, "relevance_score": 0.0 if t.startswith("cart") else 1.0} for i, t in enumerate(b["documents"])]})
    assert docs("docs/search", {"index": "docs_t", "q": "빨간 삼각콘 사진"})["hits"][0]["doc_name"] == "cart.docx"


def test_vector_candidates_survive_dls(docs):
    """벡터 후보를 뽑은 뒤 권한이 걸리므로, 못 보는 문서가 앞을 채워도 볼 수 있는 문서가 남아야 한다."""
    docs.put({f"s{i}.txt": "펌프 소음 조치".encode() for i in range(120)})
    docs.put({"p.txt": "펌프의 소음에 대한 조치".encode()}, cls="공개")
    docs.os.roles = ["doc_public"]
    h = docs("docs/search", {"index": "docs_t", "q": "펌프 소음 조치"})["hits"]
    assert [x["doc_name"] for x in h] == ["p.txt"] and "vector" in h[0]["ranks"]


def test_reranker_orders_and_failure_falls_back(docs):
    with_models(docs, image_model="", rerank_top="5")
    docs.put({"a.txt": "점검 점검 점검".encode(), "b.txt": "점검".encode()})
    docs.os.rerank = lambda b: (200, {"results": [{"index": i, "relevance_score": float(t.startswith("b"))} for i, t in enumerate(b["documents"])]})
    r = docs("docs/search", {"index": "docs_t", "q": "점검"})
    assert [h["doc_name"] for h in r["hits"]] == ["b.txt", "a.txt"] and r["hits"][0]["reranked"] and not r["note"]
    docs.os.rerank = lambda b: (500, {})
    r = docs("docs/search", {"index": "docs_t", "q": "점검"})
    assert len(r["hits"]) == 2 and "리랭커" in r["note"]
    docs("settings", {"docs": {"rerank_top": "0"}}, 400)


def test_index_structure_and_plugin_fallback(docs):
    with_models(docs)
    docs.put({"설비_RJ-104.txt": "본문".encode()})
    ix = docs.os.idx["docs_t"]
    assert ix["mappings"]["_meta"]["om"]["analyzer"] == "nori+icu" and ix["mappings"]["properties"]["text"]["fields"]["ident"]
    assert docs.os.idx["docs_t_images"]["mappings"]["properties"]["image_vector"]["dimension"] == 64
    assert next(iter(docs.os.docs["docs_t"].values()))["title"] == "설비_RJ-104"
    docs.os.plugins = ("nori",)
    docs.put({"a.txt": b"x"}, index="docs_n")
    docs.os.plugins = ()
    assert "nori" in docs.put({"a.txt": b"x"}, index="docs_c")["results"][0]["notes"][0]
    assert [docs.os.idx[i]["mappings"]["_meta"]["om"]["analyzer"] for i in ("docs_n", "docs_c")] == ["nori", "cjk"]


def test_code_pattern_keeps_identifiers_whole():
    import re
    import vectors as V
    p = V.analysis("cjk")["tokenizer"]["om_ident"]["pattern"]
    assert re.findall(p, "RJ-104를 CS1120 으로 바꾸고 EQ-003_유압, HB-7 abc x-y") == ["RJ-104", "CS1120", "EQ-003", "HB-7"]


def test_old_index_and_other_image_model_need_new_index(docs):
    docs.put({"a.txt": b"x"})
    with_models(docs)
    assert "이미지 모델" in docs.put({"b.txt": b"x"})["results"][0]["error"]
    docs("docs/search", {"index": "docs_t", "q": "x 사진"})     # 이미지 벡터가 없는 인덱스도 검색은 된다
    docs.os.idx["docs_t"]["mappings"]["_meta"]["om"]["v"] = 1
    assert "예전 구조" in docs.put({"b.txt": b"x"})["results"][0]["error"]


def test_other_model_server_gets_only_its_own_token(docs):
    with_models(docs, rerank_url="https://other.example/v1")
    import vectors as V
    s = docs.A.conf()
    ask = lambda base: V.model_token(s["docs"], {"auth": "token", "base_url": "https://llm.example/v1"}, "", docs.A.SECRETS, base)  # noqa: E731
    assert ask(s["docs"]["embed_url"]) == ("t", False)
    with pytest.raises(V.GovError):
        ask("https://other.example/v1")
    docs("secret", {"key": "docs:model_token", "value": "m"})
    assert ask("https://other.example/v1") == ("m", False)
    docs("settings", {"docs": {"rerank_url": "https://third.example/v1"}})
    assert "docs:model_token" not in docs.A.SECRETS


@pytest.fixture
def private_tls(tmp_path):
    """Cloudera Manager 처럼 자체 CA 로 서명한 https 서버. CA 를 함께 보낸다"""
    import shutil
    import ssl
    import subprocess
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    if not shutil.which("openssl"):
        pytest.skip("openssl 없음")
    seen, made = [], []

    def start(host="localhost"):
        d = tmp_path / str(len(made))
        d.mkdir()
        run = lambda *a: subprocess.run(["openssl", *a], cwd=d, check=True, capture_output=True)  # noqa: E731
        (d / "san").write_text(f"subjectAltName=DNS:{host}\n")
        run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "9", "-subj", "/CN=SCM Local CA", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
        run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "k.pem", "-out", "s.csr", "-subj", f"/CN={host}")
        run("x509", "-req", "-in", "s.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "9", "-out", "s.pem", "-extfile", "san")
        (d / "chain.pem").write_text((d / "s.pem").read_text() + (d / "ca.pem").read_text())

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                b = b'{"version":{"distribution":"opensearch","number":"2.19"}}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
        srv = HTTPServer(("127.0.0.1", 0), H)
        srv.handle_error = lambda *a: None
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(d / "chain.pem", d / "k.pem")
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        made.append(srv)
        return f"https://localhost:{srv.server_port}"
    yield start, seen
    for x in made:
        x.shutdown()


def test_private_ca_is_trusted_only_after_admin_confirms(docs, private_tls):
    start, seen = private_tls
    docs("settings", {"docs": {"url": start()}})
    docs("secret", {"key": "docs:password", "value": "ospw"})
    assert "서버 인증서 확인" in docs("test", {"what": "docs"}, 400)["error"]
    c = docs("docs/cert", {})
    assert c["problem"] and not c["added"] and c["server"]["issuer"] == c["ca"]["subject"] == "SCM Local CA" and "pem" not in c["ca"]
    assert "바뀌었습니다" in docs("docs/cert", {"trust": "00"}, 400)["error"]
    docs("settings", {"docs": {"ca": "-----BEGIN CERTIFICATE-----"}})            # 설정 저장으로는 CA 를 넣지 못한다
    assert docs.A.conf()["docs"]["ca"] == "" and not seen                       # 신뢰하기 전에는 비밀번호가 나가지 않는다
    c = docs("docs/cert", {"trust": c["ca"]["sha256"]})
    assert not c["problem"] and c["added"]
    assert docs("test", {"what": "docs"})["message"] == "opensearch 2.19" and len(seen) == 1
    docs("settings", {"docs": {"user": "other"}})
    assert docs.A.conf()["docs"]["ca"]
    assert docs("docs/cert", {"forget": True})["problem"]
    assert "서버 인증서 확인" in docs("test", {"what": "docs"}, 400)["error"]
    docs("docs/cert", {"trust": c["ca"]["sha256"]})
    docs("settings", {"docs": {"url": start()}})                                # 다른 서버로 바꾸면 CA 도 지운다
    assert docs.A.conf()["docs"]["ca"] == ""


def test_wrong_host_certificate_is_not_accepted(docs, private_tls):
    docs("settings", {"docs": {"url": private_tls[0]("elsewhere.example")}})
    c = docs("docs/cert", {})
    assert "맞지 않습니다" in docs("docs/cert", {"trust": c["ca"]["sha256"]}, 400)["error"] and docs.A.conf()["docs"]["ca"] == ""


def test_only_admin_sees_certificate(docs, monkeypatch):
    monkeypatch.setenv("ADMIN_USERS", "boss")
    docs("docs/cert", {}, 403)
