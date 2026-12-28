import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import ontology

T = [{"db": "d", "table": "t", "columns": [{"name": "a", "type": "string", "comment": ""}, {"name": "b", "type": "string", "comment": ""}]}]
ANS = json.dumps({"classifications": [], "tags": [{"table": "d.t", "column": "b", "classification": "PII", "evidence": "컬럼 b 는 개인정보"}]}, ensure_ascii=False)


@pytest.fixture
def llm():
    st = {"mode": "ok", "seen": []}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_POST(self):
            b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            st["seen"].append(b)
            if st["mode"] == "short" and b["max_tokens"] > 8000:
                self.send_response(400); self.end_headers(); return
            js = st["mode"] == "json"
            self.send_response(200); self.send_header("Content-Type", "application/json" if js else "text/event-stream"); self.end_headers()
            if js:
                self.wfile.write(json.dumps({"choices": [{"message": {"content": ANS}}]}).encode()); return
            for i in range(0, len(ANS), 9):
                self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": ANS[i:i + 9]}}]}, ensure_ascii=False) + "\n\n").encode()); self.wfile.flush(); time.sleep(.005)
            if st["mode"] == "drop":
                return
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "length" if st["mode"] == "cut" else "stop"}]}) + "\n\ndata: [DONE]\n\n").encode())
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    st["cfg"] = {"base_url": f"http://127.0.0.1:{s.server_port}/v1", "model": "m"}
    yield st
    s.shutdown()


XLS = {"name": "x.xlsx", "text": "[시트: 태그]\n테이블 | 컬럼 | 태그\nd.t | a | PII\n\n[시트: 메모]\n남겨야 할 메모",
       "raw": {"tags": [{"table": "d.t", "column": "a", "classification": "PII", "reason": "", "evidence": "d.t | a | PII"}]}}
DOC = {"name": "w.docx", "text": "컬럼 b 는 개인정보 입니다"}


@pytest.mark.parametrize("mode", ["ok", "json", "short"])
def test_merges_and_skips_read_rows(llm, mode):
    llm["mode"] = mode
    p = ontology.propose(llm["cfg"], "", [DOC, XLS], T, [{"name": "PII", "description": ""}], {"llm:token": "x"})
    assert {(t["column"], t["proven"]) for t in p["tags"]} == {("a", True), ("b", True)}
    sent = llm["seen"][-1]["messages"][1]["content"]
    assert "d.t | a | PII" not in sent and "남겨야 할 메모" in sent and "d.t.a = PII" in sent


@pytest.mark.parametrize("mode,msg", [("cut", "잘렸"), ("drop", "끊겼")])
def test_incomplete_answer(llm, mode, msg):
    llm["mode"] = mode
    with pytest.raises(ontology.OntologyError, match=msg):
        ontology.propose(llm["cfg"], "", [DOC], T, [], {"llm:token": "x"})


def test_sheet_only_needs_no_llm(llm):
    p = ontology.propose(llm["cfg"], "", [{**XLS, "text": XLS["text"].split("\n\n")[0]}], T, [], {"llm:token": "x"})
    assert not llm["seen"] and len(p["tags"]) == 1
