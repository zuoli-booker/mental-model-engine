# -*- coding: utf-8 -*-
"""server.py — 极简 HTTP 服务：托管验收页 + 暴露 /ask 与 /stream(SSE 流式)。
启动: python3 mvp/scripts/server.py [port=8850]
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, "..", "web")
sys.path.insert(0, HERE)
import orchestrate  # noqa: E402
import llm_client as LLM  # noqa: E402

MIME = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass  # 静默

    # ---- 静态文件 ----
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/stream":
            return self._stream(parsed)
        if parsed.path == "/" or parsed.path == "":
            return self._serve("/index.html")
        return self._serve(parsed.path)

    def _serve(self, rel):
        rel = rel.split("?")[0]
        if rel.startswith("/"):
            rel = rel[1:]
        # 防目录穿越
        rel = rel.replace("..", "")
        fp = os.path.join(WEB_DIR, rel)
        if not os.path.isfile(fp):
            self.send_error(404, "Not Found")
            return
        ext = os.path.splitext(rel)[1].lower()
        with open(fp, "rb") as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    # ---- 非流式问答 ----
    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/ask":
            return self._handle_ask()
        if parsed.path == "/test-connection":
            return self._handle_test()
        self.send_error(404)

    def _handle_ask(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            question = (body.get("question") or "").strip()
            baseline = body.get("baseline", True)
            client_config = body.get("config")  # 前端传来的配置
        except Exception:
            return self._json(400, {"error": "请求体解析失败"})
        if not question:
            return self._json(400, {"error": "缺少 question"})

        # 合并配置：config.json 为基底，前端配置覆盖
        base_cfg = LLM.load_config()
        merged_cfg = LLM.merge_config(base_cfg, client_config)

        try:
            res = orchestrate.run(question, run_baseline=baseline, config=merged_cfg)
            return self._json(200, res)
        except Exception as e:
            import traceback
            traceback.print_exc()
            return self._json(500, {"error": str(e)})

    def _handle_test(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            base_url = (body.get("base_url") or "").strip()
            api_key = (body.get("api_key") or "").strip()
            model = (body.get("model") or "").strip()
        except Exception:
            return self._json(400, {"ok": False, "error": "请求体解析失败"})
        if not base_url or not api_key or not model:
            return self._json(400, {"ok": False, "error": "缺少 base_url / api_key / model"})
        try:
            result = LLM.test_connection(base_url, api_key, model)
            return self._json(200, result)
        except Exception as e:
            return self._json(500, {"ok": False, "error": str(e)})

    # ---- SSE 流式 ----
    def _stream(self, parsed):
        q = parse_qs(parsed.query).get("q", [""])[0]
        q = unquote(q)
        if not q:
            self.send_error(400, "缺少 q")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        def emit(stage, data):
            try:
                payload = json.dumps({"stage": stage, "data": _slim(data)}, ensure_ascii=False)
                self.wfile.write(f"event: stage\ndata: {payload}\n\n".encode("utf-8"))
                self.wfile.flush()
            except Exception:
                pass

        try:
            res = orchestrate.run(q, on_event=emit, run_baseline=True)
            self.wfile.write(("event: result\ndata: " + json.dumps(res, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()
        except Exception as e:
            self.wfile.write(("event: error\ndata: " + json.dumps({"error": str(e)}, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _slim(data):
    """SSE 阶段事件精简：去掉超大字段，避免前端处理过多。"""
    if not isinstance(data, dict):
        return data
    slimmed = {}
    for k, v in data.items():
        if k in ("expertProposals",):
            continue
        slimmed[k] = v
    return slimmed


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8850
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"思维模型编排服务已启动: http://localhost:{port}")
    print("静态页: /  |  问答: POST /ask  |  流式: GET /stream?q=...")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
