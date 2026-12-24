import io
import zipfile

import pytest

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
