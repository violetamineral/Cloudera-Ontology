"""PDF 쪽에서 그림을 찾아 보이는 그대로 오려 낸다.

매뉴얼의 도면은 사진 파일이 아니라 선과 도형 수백 개로 그려져 있어, 파일로 든 이미지만 꺼내면 빠지거나 조각난다.
그래서 쪽을 글자 없이 그린 뒤 가까이 모인 부분을 한 그림으로 묶고, 그 자리를 글자까지 포함해 다시 그린다."""
from __future__ import annotations

import io
import threading

CELL = 2                # 그림을 찾을 때 쓰는 격자
GAP = 4                 # 이만큼 떨어진 선과 도형까지 한 그림으로 본다 (pt)
MIN_W, MIN_H = 44, 36   # 이보다 작으면 글 사이의 단추나 아이콘으로 본다 (pt)
WHOLE = .6              # 쪽의 이만큼을 덮으면 쪽 전체를 한 그림으로 둔다 (표지, 스캔한 쪽)
DPI = 200
PAD = 3
LOCK = threading.Lock()     # PDFium 은 여러 스레드에서 동시에 쓸 수 없다


def _cells(page, scale: float) -> set:
    """바탕색이 아닌 격자 칸"""
    from PIL import Image, ImageChops
    im = page.render(scale=scale).to_pil().convert("RGB")
    small = im.resize((max(1, im.width // 4), max(1, im.height // 4)))
    back = max(small.getcolors(small.width * small.height))[1]
    diff = ImageChops.difference(im, Image.new("RGB", im.size, back)).convert("L").point(lambda v: 255 if v > 10 else 0).reduce(CELL)
    w = diff.width
    return {(n % w, n // w) for n, v in enumerate(diff.tobytes()) if v}


def _groups(cells: set, reach: int) -> list:
    """가까운 칸끼리 묶은 네모 [(왼쪽, 위, 오른쪽, 아래)]. 칸 단위"""
    near = [(dx, dy) for dx in range(-reach, reach + 1) for dy in range(-reach, reach + 1) if dx or dy]
    left, out = set(cells), []
    while left:
        todo = [left.pop()]
        (x0, y0), (x1, y1) = todo[0], todo[0]
        while todo:
            x, y = todo.pop()
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for dx, dy in near:
                c = (x + dx, y + dy)
                if c in left:
                    left.discard(c)
                    todo.append(c)
        out.append((x0, y0, x1 + 1, y1 + 1))
    return out


def _lines(page, h: float) -> list:
    """쪽의 글 [(왼쪽, 위, 오른쪽, 아래, 글)]"""
    tp, out = page.get_textpage(), []
    for i in range(tp.count_rects()):
        x0, b, x1, t = tp.get_rect(i)
        s = " ".join(tp.get_text_bounded(x0, b, x1, t).split())
        if s:
            out.append((x0, h - t, x1, h - b, s))
    return out


def _area(a) -> float:
    return max(0, a[2] - a[0]) * max(0, a[3] - a[1])


def _over(a, b) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _around(box, lines: list) -> str:
    """그림이 무엇인지 알려 주는 글: 바로 아래의 짧은 이름, 그다음 그림과 나란한 글"""
    x0, y0, x1, y1 = box
    rest = [t for t in lines if _over(t, box) <= .5 * _area(t)]
    name = [t for t in rest if -4 <= t[1] - y1 <= 24 and min(t[2], x1) - max(t[0], x0) > .5 * (t[2] - t[0]) and len(t[4]) <= 40]
    side = [t for t in rest if t not in name and t[3] > y0 - 18 and t[1] < y1 + 4]
    inside = [t for t in lines if t not in rest]
    return " ".join(t[4] for g in (name, inside, sorted(side, key=lambda t: (t[1], t[0]))) for t in g)[:600]


def _find(page, bare) -> list:
    """bare: 글자를 지운 같은 쪽 → [(네모(pt, 왼쪽 위 기준), 주변 글)]. 위에서 아래 순서"""
    w, h = page.get_size()
    scale = min(1, 900 / max(w, h))
    unit = CELL / scale
    lines, found = _lines(page, h), []
    for g in _groups(_cells(bare, scale), max(1, round(GAP / unit))):
        box = tuple(v * unit for v in g)
        if box[2] - box[0] < MIN_W or box[3] - box[1] < MIN_H:
            continue
        if _area(box) >= WHOLE * w * h:
            return [((0, 0, w, h), " ".join(t[4] for t in lines)[:600])]
        inside = [t for t in lines if _over(t, box) > .5 * _area(t)]
        if sum(len(t[4]) for t in inside) > 60 and sum(map(_area, inside)) > .2 * _area(box):
            continue                            # 글을 담은 상자. 글은 본문으로 이미 들어간다
        found.append(box)
    found = [b for b in found if not any(b != o and _over(b, o) > .9 * _area(b) for o in found)]     # 테두리 안의 그림은 테두리째 한 장으로
    return [(b, _around(b, lines)) for b in sorted(found, key=lambda b: (round(b[1] / 20), b[0]))]


def pages(path: str):
    """쪽마다 [(PNG, 주변 글)] 을 차례로 돌려준다. 읽지 못한 쪽은 None"""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    with LOCK:
        pdf, bare = pdfium.PdfDocument(path), pdfium.PdfDocument(path)
        count = len(pdf)
    try:
        for n in range(count):
            out = []
            with LOCK:
                try:
                    page, blank = pdf[n], bare[n]
                    for o in [o for o in blank.get_objects(max_depth=1) if o.type == raw.FPDF_PAGEOBJ_TEXT]:
                        blank.remove_obj(o)
                    w, h = page.get_size()
                    for (x0, y0, x1, y1), near in _find(page, blank):
                        crop = tuple(max(0, v) for v in (x0 - PAD, h - y1 - PAD, w - x1 - PAD, y0 - PAD))        # 왼쪽, 아래, 오른쪽, 위에서 잘라 낼 폭
                        scale = min(DPI / 72, 2400 / max(x1 - x0, y1 - y0))
                        b = io.BytesIO()
                        page.render(scale=scale, crop=crop).to_pil().convert("RGB").save(b, "PNG")
                        out.append((b.getvalue(), near))
                    page.close()
                    blank.close()
                except Exception:       # noqa: BLE001  한 쪽이 깨져도 나머지는 읽는다
                    out = None
            yield out
    finally:
        with LOCK:
            pdf.close()
            bare.close()
