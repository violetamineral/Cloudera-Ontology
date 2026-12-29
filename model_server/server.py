"""문서 검색용 모델 서버: 텍스트 임베딩, 이미지 임베딩, 리랭커를 한 프로세스에서 CPU 또는 GPU 로 실행한다.

주소와 요청 형식은 vLLM 과 같아서, 나중에 GPU 서버의 vLLM 으로 바꿀 때 앱에서는 주소와 모델 ID 만 바꾸면 된다.
  POST /v1/embeddings  {"model", "input": [글]}  또는  {"model", "messages": [{"role": "user", "content": [글 또는 image_url]}]}
  POST /v1/rerank      {"model", "query", "documents": [글]}
"""
from __future__ import annotations

import base64
import io
import os
import re
import threading
import traceback

from flask import Flask, jsonify, request

NAMES = {"text": os.environ.get("EMBED_MODEL", "BAAI/bge-m3"),              # 허깅페이스 ID 또는 폴더 경로. 비우면 띄우지 않는다
         "image": os.environ.get("IMAGE_EMBED_MODEL", "google/siglip2-base-patch16-224"),
         "rerank": os.environ.get("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")}
MAX_ITEMS = 256
MAX_TOKENS = int(os.environ.get("MAX_TOKENS", "1024"))
BATCH = int(os.environ.get("BATCH", "8"))
M: dict = {}                    # 종류 → (모델, 전처리)
ERR: dict = {}
RUN = threading.Lock()          # CPU 를 나눠 쓰면 더 느려지므로 한 번에 하나씩 계산한다
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 32 << 20


class Bad(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def device() -> str:
    import torch
    return "cuda" if torch.cuda.is_available() else "cpu"


def load(kind: str) -> None:
    import torch
    import transformers as T
    path = NAMES[kind]
    kw = {"dtype" if int(T.__version__.split(".")[0]) >= 5 else "torch_dtype": torch.float16 if device() == "cuda" else torch.float32}
    if kind == "image":
        prep, cls = T.AutoProcessor.from_pretrained(path), T.AutoModel
    else:
        prep, cls = T.AutoTokenizer.from_pretrained(path), T.AutoModel if kind == "text" else T.AutoModelForSequenceClassification
    M[kind] = cls.from_pretrained(path, **kw).eval().to(device()), prep


def load_all() -> None:
    import torch
    cores = int(os.environ.get("CDSW_CPU_MILLICORES") or 0) // 1000 or len(os.sched_getaffinity(0))
    torch.set_num_threads(max(1, cores))        # 노드 전체 코어 수가 아니라 이 앱에 배정된 만큼만 쓴다
    for kind, name in NAMES.items():
        if name:
            print(f"[model] {kind}: {name} 준비 중 ({device()})", flush=True)
            try:
                load(kind)
                print(f"[model] {kind}: 준비됨", flush=True)
            except Exception as e:  # noqa: BLE001  하나가 실패해도 나머지는 쓸 수 있게 한다
                ERR[kind] = f"{type(e).__name__}: {e}"[:500]
                traceback.print_exc()


def ids(kind: str) -> set:
    n = NAMES[kind].rstrip("/")
    return {n, n.split("/")[-1]} if n else set()


def pick(name, kinds: tuple):
    kind = next((k for k in kinds if name in ids(k)), None)
    if not kind:
        raise Bad(f"model not found: {name}. available: {[NAMES[k] for k in kinds if NAMES[k]]}", 404)
    if kind in ERR:
        raise Bad(f"{NAMES[kind]} failed to load: {ERR[kind]}", 500)
    if kind not in M:
        raise Bad(f"{NAMES[kind]} is still loading", 503)
    return kind, *M[kind]


def unit(v) -> list:
    import torch
    v = getattr(v, "pooler_output", v)          # transformers 5 는 벡터 대신 출력 객체를 돌려준다
    return torch.nn.functional.normalize(v.float(), dim=-1).cpu().tolist()


def picture(url: str):
    from PIL import Image
    m = re.fullmatch(r"data:image/[a-z+.-]+;base64,(.+)", url or "", re.S)
    if not m:                                   # 서버가 다른 주소로 요청을 보내지 않게 data: 만 받는다
        raise Bad("image_url must be a base64 data URL")
    try:
        return Image.open(io.BytesIO(base64.b64decode(m[1]))).convert("RGB")
    except Exception as e:  # noqa: BLE001
        raise Bad("cannot read image") from e


def texts(v) -> list:
    v = [v] if isinstance(v, str) else v
    if not isinstance(v, list) or not v or len(v) > MAX_ITEMS or not all(isinstance(x, str) for x in v):
        raise Bad(f"expected 1 to {MAX_ITEMS} strings")
    return v


def embed_texts(kind, model, prep, items: list) -> list:
    out = []
    for i in range(0, len(items), BATCH):
        part = items[i:i + BATCH]
        if kind == "text":                      # bge-m3 는 첫 토큰의 벡터를 쓴다
            x = prep(part, padding=True, truncation=True, max_length=MAX_TOKENS, return_tensors="pt").to(model.device)
            out += unit(model(**x).last_hidden_state[:, 0])
        else:                                   # SigLIP 2 는 소문자와 64토큰 고정 길이로 학습했다
            x = prep(text=[t.lower() for t in part], padding="max_length", truncation=True, max_length=64, return_tensors="pt").to(model.device)
            out += unit(model.get_text_features(**x))
    return out


@app.post("/v1/embeddings")
def embeddings():
    import torch
    b = request.get_json(force=True)
    kind, model, prep = pick(b.get("model"), ("text", "image"))
    with RUN, torch.inference_mode():
        if "messages" in b:
            try:
                (part,) = b["messages"][-1]["content"]
                img = picture(part["image_url"]["url"]) if part["type"] == "image_url" else None
                text = None if img else part["text"]
            except (KeyError, TypeError, ValueError, IndexError) as e:
                raise Bad("messages must hold one text or one image_url") from e
            if img and kind != "image":
                raise Bad(f"{NAMES[kind]} does not take images")
            if img:
                x = prep(images=[img], return_tensors="pt").to(model.device)
                x["pixel_values"] = x["pixel_values"].to(model.dtype)
                out = unit(model.get_image_features(**x))
            else:
                out = embed_texts(kind, model, prep, texts(text))
        else:
            out = embed_texts(kind, model, prep, texts(b.get("input")))
    return jsonify(object="list", model=b["model"], data=[{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(out)])


@app.post("/v1/rerank")
def rerank():
    import torch
    b = request.get_json(force=True)
    _, model, prep = pick(b.get("model"), ("rerank",))
    docs, (query,) = texts(b.get("documents")), texts(b.get("query"))
    order, score = sorted(range(len(docs)), key=lambda i: len(docs[i])), {}     # 길이가 비슷한 것끼리 묶으면 빈칸 계산이 줄어든다
    with RUN, torch.inference_mode():
        for i in range(0, len(order), BATCH):
            part = order[i:i + BATCH]
            x = prep([query] * len(part), [docs[j] for j in part], padding=True, truncation="only_second", max_length=512, return_tensors="pt").to(model.device)
            score.update(zip(part, torch.sigmoid(model(**x).logits.float().view(-1)).cpu().tolist()))
    best = sorted(score, key=lambda i: -score[i])[:int(b.get("top_n") or len(docs))]
    return jsonify(model=b["model"], results=[{"index": i, "relevance_score": score[i]} for i in best])


@app.get("/v1/models")
def models():
    return jsonify(object="list", data=[{"id": n, "object": "model", "kind": k, "ready": k in M, "error": ERR.get(k, "")} for k, n in NAMES.items() if n])


@app.get("/")
def index():
    return "".join(f"{n}: {'준비됨' if k in M else ERR.get(k) or '준비 중'}\n" for k, n in NAMES.items() if n), 200, {"Content-Type": "text/plain; charset=utf-8"}


@app.errorhandler(Bad)
def bad(e):
    return jsonify(error={"message": str(e)}), e.code


if __name__ == "__main__":
    from waitress import serve
    threading.Thread(target=load_all, daemon=True).start()      # 내려받는 동안에도 앱이 떠 있어야 CAI 가 실패로 보지 않는다
    port = int(os.environ.get("CDSW_APP_PORT", "8077"))
    print(f"[model] http://127.0.0.1:{port}", flush=True)
    serve(app, host="127.0.0.1", port=port, threads=8, channel_timeout=600)
