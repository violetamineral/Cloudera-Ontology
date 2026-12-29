"""아주 작은 무작위 모델을 만들어 실제 transformers 경로를 끝까지 실행한다 (검색 품질은 보지 않는다)."""
import base64
import io
import os
import sys

import pytest

torch = pytest.importorskip("torch")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    import transformers as T
    from tokenizers import Tokenizer, models, pre_tokenizers, processors, trainers
    import server as S
    root = tmp_path_factory.mktemp("m")
    tk = Tokenizer(models.WordLevel(unk_token="<unk>"))
    tk.pre_tokenizer = pre_tokenizers.Whitespace()
    tk.train_from_iterator(["벨트 쏠림 조치 사출 은줄 펌프 a b c"], trainers.WordLevelTrainer(special_tokens=["<s>", "<pad>", "</s>", "<unk>"]))
    tk.post_processor = processors.TemplateProcessing(single="<s> $A </s>", pair="<s> $A </s> $B </s>", special_tokens=[("<s>", 0), ("</s>", 2)])
    tok = T.PreTrainedTokenizerFast(tokenizer_object=tk, unk_token="<unk>", pad_token="<pad>", bos_token="<s>", eos_token="</s>", model_max_length=512)
    small = dict(hidden_size=16, num_hidden_layers=1, num_attention_heads=2, intermediate_size=16)
    x = T.XLMRobertaConfig(vocab_size=64, max_position_embeddings=600, pad_token_id=1, bos_token_id=0, eos_token_id=2, num_labels=1, type_vocab_size=1, **small)
    sig = T.SiglipConfig(text_config=dict(vocab_size=64, max_position_embeddings=64, pad_token_id=1, bos_token_id=0, eos_token_id=2, projection_size=16, **small), vision_config=dict(image_size=32, patch_size=16, **small))
    for k, m in (("text", T.XLMRobertaModel(x)), ("rerank", T.XLMRobertaForSequenceClassification(x)), ("image", T.SiglipModel(sig))):
        m.save_pretrained(root / k)
        tok.save_pretrained(root / k)
        S.NAMES[k] = str(root / k)
    T.SiglipImageProcessor(size={"height": 32, "width": 32}).save_pretrained(root / "image")
    S.ERR.clear()
    S.load_all()
    assert not S.ERR, S.ERR
    return S.app.test_client()


def img(color, fmt="PNG"):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (50, 40), color).save(b, fmt)
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def msg(**part):
    return {"model": "image", "messages": [{"role": "user", "content": [part]}]}


def test_text_embeddings_are_unit_and_do_not_depend_on_batch(web):
    ts = ["벨트", "벨트 쏠림 조치 사출 은줄 펌프"]
    v = [d["embedding"] for d in web.post("/v1/embeddings", json={"model": "text", "input": ts}).get_json()["data"]]
    one = web.post("/v1/embeddings", json={"model": "text", "input": ts[0]}).get_json()["data"][0]["embedding"]
    assert abs(sum(x * x for x in v[0]) - 1) < 1e-4 and max(abs(a - b) for a, b in zip(v[0], one)) < 1e-4 and v[0] != v[1]


def test_image_and_text_share_dimension(web):
    a, b = (web.post("/v1/embeddings", json=msg(type="image_url", image_url={"url": img(c)})).get_json()["data"][0]["embedding"] for c in ("red", "blue"))
    t = web.post("/v1/embeddings", json=msg(type="text", text="펌프")).get_json()["data"][0]["embedding"]
    assert len(a) == len(b) == len(t) and a != b


def test_rerank_order_and_top_n(web):
    r = web.post("/v1/rerank", json={"model": "rerank", "query": "벨트", "documents": ["a b c", "벨트 쏠림", "펌프"]}).get_json()["results"]
    s = [x["relevance_score"] for x in r]
    assert sorted(x["index"] for x in r) == [0, 1, 2] and s == sorted(s, reverse=True)
    assert len(web.post("/v1/rerank", json={"model": "rerank", "query": "벨트", "documents": ["a", "b"], "top_n": 1}).get_json()["results"]) == 1


def test_bad_requests(web):
    post = lambda b, p="embeddings": web.post("/v1/" + p, json=b).status_code  # noqa: E731
    assert post({"model": "none", "input": "a"}) == 404 and post({"model": "text", "input": []}) == 400
    assert post(msg(type="image_url", image_url={"url": "http://10.0.0.1/x.png"})) == 400
    assert post({**msg(type="image_url", image_url={"url": img("red")}), "model": "text"}) == 400
    assert post(msg(type="image_url", image_url={"url": "data:image/png;base64,AAAA"})) == 400
    assert post({"model": "rerank", "query": "a", "documents": [1]}, "rerank") == 400
    assert all(m["ready"] for m in web.get("/v1/models").get_json()["data"])
