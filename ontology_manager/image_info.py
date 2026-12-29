"""이미지의 정보: 함께 올린 목록(엑셀, CSV)의 줄, 계산한 색, LLM 이 읽은 특징."""
from __future__ import annotations

import colorsys
import csv
import io
import json
import re
import unicodedata

import files as F
from i18n import tr

LISTS = ["xlsx", "csv"]
MAX_ROWS = 20_000
PATHLIKE = re.compile(r"\.(png|jpe?g|webp|bmp|gif|tiff?|pdf|docx|pptx|hwpx|txt|md)$", re.I)
CODE = re.compile(r"[a-z]{1,8}[-_ ]?\d{2,}[a-z0-9-]*", re.I)
CLASS_COLS = {"등급", "문서등급", "보안등급", "classification", "class"}


def _norm(s) -> str:
    """맥은 한글 파일 이름을 자모로 풀어 쓰므로 합친 뒤, 띄어쓰기와 밑줄 차이를 없앤다."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFC", str(s)).lower())


def _base(s: str) -> str:
    return re.split(r"[/\\]", s)[-1]


# ---------------------------------------------------------------- 이미지 목록
def read_list(path: str, name: str) -> list:
    """→ [[(항목, 값), ...], ...]. 첫 줄은 항목 이름이다."""
    if name.lower().endswith(".xlsx"):
        with F.workbook(path, data_only=True) as wb:
            tables = [[["" if v is None else str(v).strip() for v in r] for _, r in zip(range(MAX_ROWS), ws.iter_rows(values_only=True))] for ws in wb.worksheets]
    else:
        enc = F.detect_encoding(path)
        with open(path, encoding="utf-8-sig" if enc == "utf-8" else enc, newline="") as f:
            tables = [[[v.strip() for v in r] for _, r in zip(range(MAX_ROWS), csv.reader(f, delimiter=F.detect_delimiter(path, enc)))]]
    out = []
    for t in tables:
        start = next((n for n, r in enumerate(t) if sum(bool(v) for v in r) >= 2), None)
        if start is not None:
            head = [re.sub(r"[\s_]+", " ", h).strip() for h in t[start]]
            out += [[(h, v) for h, v in zip(head, r) if h and v] for r in t[start + 1:] if any(r)]
    if not out:
        raise F.FileError(tr("이미지 목록에 내용이 없습니다. 첫 줄에 항목 이름, 다음 줄부터 값을 적어 주세요."))
    return out


def find_row(name: str, rows: list) -> list | None:
    """파일 이름이 적힌 줄을 찾는다. 없으면 파일 이름에 든 번호(EQ-001)로 찾는다. 여러 줄이 맞으면 고르지 않는다."""
    full, stem = _norm(_base(name)), _norm(_base(name).rsplit(".", 1)[0])
    for ok in (lambda v: PATHLIKE.search(v) and _norm(_base(v)) == full, lambda v: _norm(PATHLIKE.sub("", _base(v))) == stem):
        got = [r for r in rows if any(ok(v) for _, v in r)]
        if got:
            return got[0] if len(got) == 1 else None
    low = unicodedata.normalize("NFC", name).lower()
    got = [r for r in rows if any(CODE.fullmatch(v) and re.search(rf"(?<![a-z0-9]){re.escape(v.lower())}(?![a-z0-9])", low) for _, v in r)]
    return got[0] if len(got) == 1 else None


def meta(row: list) -> list:
    """검색과 화면에 쓸 항목. 파일 경로는 뺀다."""
    return [[k[:60], v[:300]] for k, v in row if not PATHLIKE.search(v)][:30]


def row_class(row: list) -> str:
    return next((v for k, v in row if _norm(k) in CLASS_COLS), "")


# ---------------------------------------------------------------- 색
HUES = ((15, "빨간색"), (42, "주황색"), (68, "노란색"), (165, "초록색"), (200, "하늘색"), (255, "파란색"), (290, "보라색"), (345, "분홍색"), (361, "빨간색"))


def color_name(r: int, g: int, b: int) -> str:
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    if v < .22:
        return "검은색"
    if s < .26:
        return "흰색" if v > .9 else "회색"
    if s < .35 and v < .5:
        return "회색"                   # 청회색처럼 색이 옅고 어두운 금속색
    name = next(n for top, n in HUES if h * 360 < top)
    if name in ("빨간색", "주황색") and v < .55:
        return "갈색"
    return "하늘색" if name == "파란색" and s < .5 and v > .75 else name


def palette(data: bytes) -> list:
    """넓은 순서의 주요 색 이름. 바탕인 무채색은 색이 하나도 없을 때만 적는다."""
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((200, 200))
    im = im.quantize(64).convert("RGB")
    got: dict = {}
    for n, c in im.getcolors(im.width * im.height):
        k = color_name(*c)
        got[k] = got.get(k, 0) + n / (im.width * im.height)
    names = [k for k, v in sorted(got.items(), key=lambda x: -x[1]) if k not in ("흰색", "회색", "검은색") and v > .004]
    return names[:6] or ["흑백"]


# ---------------------------------------------------------------- LLM 이 읽은 특징
def parse(answer: str) -> dict:
    """LLM 의 답에서 설명과 특징을 꺼낸다. JSON 이 아니면 답 전체를 설명으로 쓴다."""
    t = re.sub(r"<think>.*?</think>", "", answer, flags=re.S).strip()
    a, b = t.find("{"), t.rfind("}")
    try:
        d = json.loads(t[a:b + 1]) if 0 <= a < b else None
    except ValueError:
        d = None

    def flat(v) -> str:
        if isinstance(v, dict):
            v = [f"{k} {flat(x)}" for k, x in v.items()]
        if isinstance(v, list):
            v = ", ".join(filter(None, map(flat, v)))
        return re.sub(r"\s+", " ", "" if v is None else str(v)).strip()
    if not isinstance(d, dict):
        return {"caption": re.sub(r"\s+", " ", t)[:900]}
    out = {k: flat(d.get(k))[:900 if k == "caption" else 400] for k in ("caption", "kind", "category", "colors", "shapes", "text", "details", "state")}
    return {k: v for k, v in out.items() if v and v.lower() not in ("없음", "none", "null", "-", "n/a")}


def features(im: dict) -> list:
    """[(이름, 값)] 읽은 특징"""
    names = {"category": tr("카테고리"), "kind": tr("종류"), "colors": tr("색상"), "shapes": tr("모양"), "text": tr("보이는 글자"), "details": tr("기타 정보"), "state": tr("상태")}
    return [[n, im["read"][k]] for k, n in names.items() if im["read"].get(k)] + ([[tr("주요 색"), ", ".join(im["palette"])]] if im.get("palette") else [])


def lines(rows: list) -> str:
    return " / ".join(f"{k}: {v}" for k, v in rows)
