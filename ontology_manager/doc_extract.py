"""비정형 문서에서 본문과 이미지를 꺼내 검색용 조각으로 나눈다 (PDF, Word, PowerPoint, 한글 HWPX, 텍스트, 이미지)."""
from __future__ import annotations

import base64
import hashlib
import io
import posixpath
import re
import warnings
import xml.etree.ElementTree as ET
import zipfile

import image_info as I
import pdf_figures
from i18n import tr

PICTURES = ["png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff"]
EXT = ["pdf", "docx", "pptx", "hwpx", "txt", "md", *PICTURES]
MAX_PART = 200 << 20            # 압축을 푼 파일 하나의 상한 (압축 폭탄 방지)
MAX_TOTAL = 600 << 20
MAX_IMAGES = 500
MAX_SIDE = 1600                 # 화면에 보여줄 크기로 줄여 저장한다
MIN_SIDE = 48                   # 글머리 기호나 아이콘 같은 작은 그림은 뺀다
MARK = re.compile("\x00(\\w+)\x00")


class DocError(ValueError):
    pass


class Doc:
    def __init__(self, name: str):
        self.name, self.pages, self.images, self.notes, self.skipped, self.meta = name, [], {}, [], 0, []      # meta: 이미지 목록의 항목

    def image(self, raw: bytes, page, near: str = "") -> str:
        """그림을 줄여 보관하고 본문에 넣을 표시를 돌려준다. 못 쓰는 그림이면 빈 문자열"""
        if len(self.images) >= MAX_IMAGES:
            self.skipped += 1
            return ""
        got = shrink(raw)
        if not got:
            self.skipped += 1
            return ""
        data, mime, w, h = got
        iid = hashlib.sha256(data).hexdigest()[:16]
        im = self.images.setdefault(iid, {"id": iid, "data": data, "mime": mime, "width": w, "height": h, "page": page, "caption": "", "read": {}, "near": near, "uses": 0})
        im["uses"] += 1
        return f"\x00{iid}\x00"


def shrink(raw: bytes):
    from PIL import Image, ImageOps
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            im = Image.open(io.BytesIO(raw))
            if min(im.size) < MIN_SIDE:
                return None
            im = ImageOps.exif_transpose(im)
            im.thumbnail((MAX_SIDE, MAX_SIDE))
            photo = im.mode in ("CMYK", "YCbCr") or im.format in ("JPEG", "MPO")
            alpha = im.mode in ("RGBA", "LA") or "transparency" in im.info
            im = im.convert("RGBA" if alpha else "RGB")
            png, jpg = io.BytesIO(), io.BytesIO()
            if not photo:
                im.save(png, "PNG")
            if photo or png.tell() > 700_000:       # 사진이나 큰 그림은 JPEG 가 훨씬 작다
                flat = im
                if im.mode == "RGBA":
                    flat = Image.new("RGB", im.size, "white")
                    flat.paste(im, mask=im.getchannel("A"))
                flat.save(jpg, "JPEG", quality=85)
                return jpg.getvalue(), "image/jpeg", *im.size
            return png.getvalue(), "image/png", *im.size
    except Exception:       # noqa: BLE001  깨진 그림이나 EMF 같은 형식 때문에 문서 전체가 실패하지 않게 한다
        return None


# ---------------------------------------------------------------- 압축된 XML 문서
class Zip:
    def __init__(self, path):
        try:
            self.z = zipfile.ZipFile(path)
        except zipfile.BadZipFile as e:
            raise DocError(tr("파일이 손상되었거나 암호가 걸려 있습니다.")) from e
        if sum(i.file_size for i in self.z.infolist()) > MAX_TOTAL:
            raise DocError(tr("압축을 풀었을 때 너무 큰 문서입니다."))
        self.names = set(self.z.namelist())

    def read(self, name) -> bytes:
        if name not in self.names or self.z.getinfo(name).file_size > MAX_PART:
            return b""
        try:
            return self.z.read(name)
        except (RuntimeError, zipfile.BadZipFile) as e:
            raise DocError(tr("암호가 걸렸거나 손상된 문서입니다.")) from e

    def xml(self, name):
        raw = self.read(name)
        if b"<!DOCTYPE" in raw[:2000] or b"<!ENTITY" in raw[:4000]:
            raise DocError(tr("허용하지 않는 XML 선언이 있는 문서입니다."))
        try:
            return ET.fromstring(raw) if raw else None
        except ET.ParseError as e:
            raise DocError(tr("문서 구조를 읽을 수 없습니다: {0}", name)) from e

    def rels(self, name) -> dict:
        x = self.xml(posixpath.join(posixpath.dirname(name), "_rels", posixpath.basename(name) + ".rels"))
        base = posixpath.dirname(name)
        return {r.get("Id"): (r.get("Target", "").lstrip("/") if r.get("Target", "").startswith("/") else posixpath.normpath(posixpath.join(base, r.get("Target", ""))))
                for r in (x if x is not None else []) if r.get("TargetMode") != "External"}


def _tag(e) -> str:
    return e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""


def _ref(e) -> str:
    return next((v for k, v in e.attrib.items() if k.rsplit("}", 1)[-1] in ("embed", "binaryItemIDRef")), "")


def walk(e, image) -> str:
    """docx·pptx·hwpx 는 이름공간만 다르고 문단(p)·글(t)·표(tbl/tr/tc)·그림 구조가 같아 한 함수로 읽는다."""
    t = _tag(e)
    if t in ("Fallback", "delText", "instrText", "sectPr", "secPr"):
        return ""
    if t == "t":
        return "".join(e.itertext())
    if t in ("tab",):
        return "\t"
    if t in ("br", "cr", "lineBreak"):
        return "\n"
    if t in ("blip", "img") and _ref(e):
        return image(_ref(e))
    if t == "tbl":
        rows = []
        for r in e.iter():
            if _tag(r) == "tr":
                rows.append(" | ".join(re.sub(r"\s*\n\s*", " ", walk(c, image)).strip() for c in r if _tag(c) == "tc"))
        return "\n" + "\n".join(rows) + "\n"
    s = "".join(walk(c, image) for c in e)
    return s + "\n" if t == "p" else s


def _docx(path, d):
    z = Zip(path)
    x = z.xml("word/document.xml")
    if x is None:
        raise DocError(tr("Word 문서가 아닙니다."))
    rel = z.rels("word/document.xml")
    d.pages = [(None, walk(x, lambda i: d.image(z.read(rel.get(i, "")), None)))]


def _pptx(path, d):
    z = Zip(path)
    x = z.xml("ppt/presentation.xml")
    if x is None:
        raise DocError(tr("PowerPoint 문서가 아닙니다."))
    rel = z.rels("ppt/presentation.xml")
    ids = [next((v for k, v in s.attrib.items() if k.endswith("}id")), "") for s in x.iter() if _tag(s) == "sldId"]
    for n, rid in enumerate(ids, 1):
        name = rel.get(rid, "")
        s = z.xml(name)
        if s is not None:
            r = z.rels(name)
            d.pages.append((n, walk(s, lambda i, r=r, n=n: d.image(z.read(r.get(i, "")), n))))


def _hwpx(path, d):
    z = Zip(path)
    man = z.xml("Contents/content.hpf")
    files = {}
    for i in man.iter() if man is not None else []:
        if _tag(i) == "item":
            h = i.get("href", "")
            files[i.get("id")] = h if h in z.names else "Contents/" + h
    secs = sorted((n for n in z.names if re.fullmatch(r"Contents/section\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))
    if not secs:
        raise DocError(tr("한글(HWPX) 문서가 아닙니다."))
    d.pages = [(None, "\n".join(walk(z.xml(n), lambda i: d.image(z.read(files.get(i, "")), None)) for n in secs))]


def _pdf(path, d):
    from pypdf import PdfReader
    try:
        r = PdfReader(path)
        if r.is_encrypted and not r.decrypt(""):
            raise DocError(tr("암호가 걸린 PDF 입니다. 암호를 푼 뒤 올려 주세요."))
        pages = list(r.pages)
    except DocError:
        raise
    except Exception as e:      # noqa: BLE001  pypdf 는 손상된 파일에서 여러 예외를 낸다
        raise DocError(tr("PDF 를 읽을 수 없습니다 ({0}).", type(e).__name__)) from e
    empty, figures = 0, _figures(path, d)
    for n, p in enumerate(pages, 1):
        try:
            text = p.extract_text() or ""
        except Exception:       # noqa: BLE001
            text = ""
            d.notes.append(tr("{0}쪽의 글을 읽지 못했습니다.", n))
        empty += not text.strip()
        marks, drawn = "", next(figures, None)
        if drawn is not None:
            d.pages.append((n, text + "\n" + "".join(d.image(raw, n, near) for raw, near in drawn)))
            continue
        try:                            # 쪽을 그리지 못했으면 파일로 든 이미지만 꺼낸다
            for im in p.images:
                try:
                    marks += d.image(im.data, n)
                except Exception:       # noqa: BLE001
                    d.skipped += 1
        except Exception:       # noqa: BLE001
            d.notes.append(tr("{0}쪽의 이미지를 읽지 못했습니다.", n))
        d.pages.append((n, text + "\n" + marks))
    if pages and empty / len(pages) > .5:
        d.notes.append(tr("글자가 없는 쪽이 {0}쪽입니다. 스캔한 문서라면 글로 검색되지 않습니다. '이미지 설명 만들기'를 켜면 LLM 이 그림을 읽어 검색에 넣습니다.", empty))


def _figures(path, d):
    """쪽마다 그림 목록. 그리지 못하는 PDF 는 빈 채로 끝난다."""
    try:
        yield from pdf_figures.pages(path)
    except Exception:       # noqa: BLE001
        d.notes.append(tr("쪽을 그리지 못해, 파일로 들어 있는 이미지만 꺼냈습니다. 선으로 그린 도면은 빠질 수 있습니다."))


def _picture(path, d):
    with open(path, "rb") as f:
        mark = d.image(f.read(MAX_PART), None)
    if not mark:
        raise DocError(tr("이미지를 읽을 수 없거나 너무 작습니다 (한 변 {0}픽셀 이상).", MIN_SIDE))
    im = next(iter(d.images.values()))
    im["palette"] = I.palette(im["data"])
    d.pages = [(None, mark)]


def read(path: str, name: str) -> Doc:
    ext, d = name.rsplit(".", 1)[-1].lower(), Doc(name)
    if ext not in EXT:
        raise DocError(tr("한글 문서는 HWPX 로 저장해 올려 주세요.") if ext == "hwp" else tr("지원하지 않는 형식입니다: ") + ext)
    if ext in ("txt", "md"):
        with open(path, "rb") as f:
            raw = f.read(MAX_PART)
        for enc in ("utf-8-sig", "cp949"):
            try:
                d.pages = [(None, raw.decode(enc))]
                break
            except UnicodeDecodeError:
                continue
        else:
            raise DocError(tr("글자 인코딩을 알 수 없습니다. UTF-8 로 저장해 주세요."))
    else:
        {"pdf": _pdf, "docx": _docx, "pptx": _pptx, "hwpx": _hwpx}.get(ext, _picture)(path, d)
    logo = {i for i, m in d.images.items() if m["uses"] >= 4 and m["uses"] >= len(d.pages) * .4}      # 쪽마다 반복되는 로고
    for i in logo:
        del d.images[i]
    d.skipped += len(logo)
    if not d.images and not any(MARK.sub("", t).strip() for _, t in d.pages):
        raise DocError(tr("문서에서 글이나 이미지를 찾지 못했습니다."))
    return d


# ---------------------------------------------------------------- 조각 나누기
def _split(text: str, size: int) -> list:
    """문단 → 문장 → 글자 순으로 size 이하가 되게 자른다."""
    out = []
    for para in re.split(r"\n", text):
        para = re.sub(r"[ \t\u00a0]+", " ", para).strip()
        while len(MARK.sub("", para)) > size:
            cut = max(para.rfind(x, size // 3, size) + 1 for x in (". ", "다. ", "? ", "! ", "。", ", ", " "))
            cut = cut if cut > 0 else size
            m = next((m for m in MARK.finditer(para) if m.start() < cut < m.end()), None)
            cut = m.end() if m else cut
            out.append(para[:cut].strip())
            para = para[cut:].strip()
        if para:
            out.append(para)
    return out


def _grams(s: str) -> set:
    s = re.sub(r"\s+", "", s)
    return {s[i:i + 3] for i in range(len(s) - 2)}


def _attach(parts: list, ids: list, images: dict) -> None:
    """PDF 의 그림을 주변 글이 가장 많이 겹치는 조각에 붙인다. 주변 글이 없으면 같은 쪽의 조각 모두에 붙인다."""
    grams = [_grams(c["text"]) for c in parts]
    for i in ids:
        near = _grams(images[i]["near"])
        fit = [len(near & g) / len(near) if near else 0 for g in grams]
        top = max(fit)
        for c, v in zip(parts, fit):
            if (top < .1 or v >= .7 * top) and len(c["images"]) < 6:
                c["images"].append(i)


def about(im: dict) -> str:
    """이미지에서 읽은 설명과 특징을 검색할 글로 만든다."""
    rows = I.features(im)
    return "\n".join(filter(None, [im["caption"] and tr("[이미지 설명] {0}", im["caption"]), rows and tr("[이미지 특징] {0}", I.lines(rows))]))


def listed(d: Doc) -> str:
    return tr("[목록 정보] {0}", I.lines(d.meta)) if d.meta else ""


def is_picture(d: Doc) -> bool:
    return d.name.rsplit(".", 1)[-1].lower() in PICTURES


def chunks(d: Doc, size: int = 500, overlap: int = 80) -> list:
    """→ [{page, text, images: [이미지 id]}]. 이미지는 본문에서 나온 자리의 조각에 붙인다."""
    if is_picture(d):                   # 이미지 파일은 이름, 목록 정보, 읽은 특징이 곧 본문이다
        title = re.sub(r"[_\s]+", " ", d.name.rsplit(".", 1)[0])
        return [{"page": None, "text": "\n".join(filter(None, [title, listed(d), about(im)])), "images": [i]} for i, im in d.images.items()]
    out = []
    for page, text in d.pages:
        pdf = d.name.lower().endswith(".pdf")
        on_page = [i for i in dict.fromkeys(MARK.findall(text)) if i in d.images]
        cur, cur_img, first = "", [], len(out)

        def flush():
            nonlocal cur, cur_img
            if cur.strip() or cur_img:
                out.append({"page": page, "text": cur.strip(), "images": list(dict.fromkeys(cur_img))})
            tail = cur.strip()[-overlap:] if overlap else ""
            cur, cur_img = (tail[tail.find(" ") + 1:] + "\n" if tail and " " in tail else ""), []
        fresh = False
        for piece in _split(text, size):
            imgs, plain = [i for i in MARK.findall(piece) if i in d.images], MARK.sub("", piece).strip()
            if fresh and len(cur) + len(plain) > size:
                flush()
            cur += plain + "\n" if plain else ""
            cur_img += [] if pdf else imgs
            fresh = True
        if fresh:
            flush()
        if pdf and on_page:
            if len(out) == first:
                out.append({"page": page, "text": "", "images": []})
            _attach(out[first:], on_page, d.images)
    for c in out:                       # 그림뿐인 조각도 찾을 수 있게 설명이나 자리를 글로 넣는다
        extra = [about(d.images[i]) for i in c["images"] if d.images[i]["caption"]]
        if extra and not (pdf_like(d) and c["text"]):
            c["text"] = "\n".join([c["text"], *extra]).strip()
        elif not c["text"]:
            c["text"] = tr("{0} {1}이미지", d.name, tr("{0}쪽 ", c['page']) if c['page'] else '')
    if pdf_like(d):                     # 설명이 있는 그림은 본문과 섞지 않고 따로 찾을 수 있는 조각으로 둔다
        out += [{"page": m["page"], "text": about(m), "images": [i]} for i, m in d.images.items() if m["caption"]]
    if d.meta:                          # 목록에 있는 문서면 그림이 있는 조각(없으면 첫 조각)에 목록 정보를 붙인다
        for c in [c for c in out if c["images"]] or out[:1]:
            c["text"] = (c["text"] + "\n" + listed(d)).strip()
    return out


def pdf_like(d: Doc) -> bool:
    return d.name.lower().endswith(".pdf")


def data_url(im: dict) -> str:
    return f"data:{im['mime']};base64,{base64.b64encode(im['data']).decode()}"
