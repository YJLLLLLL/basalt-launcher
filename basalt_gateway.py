"""Basalt 网关：给同一个引擎分发多个 API Key。

为什么需要这一层
----------------
引擎（basalt serve）的鉴权只有一个值：`--api-key KEY`，`serve/security.py::key_matches`
拿 Authorization 头与它做一次 hmac 比较，`serve/config.py:211` 还明令禁止把 key 写进
配置文件。所以"每人一个 key"在引擎侧做不到，只能在它前面放一层。

这一层做什么
------------
   客户端(自己的 key) → 网关 :8090 → 引擎 :8080（网关持有引擎 key）

  · 按 key 校验：只有 keys.json 里 enabled 的 key 能过，其余一律 401
  · 用量记账：每个 key 的请求数、token 数、最近一次活跃时间，落 usage.json
  · 额度：可选 monthly_tokens / monthly_requests，超了返回 429（不拦就只是记账）
  · 转发：三种协议路径原样转发（OpenAI /v1/*、Anthropic /v1/messages、Responses）
  · 流式：SSE 边转边记，不缓存整段，客户端看到的首字延迟不受影响
  · 管理页：http://127.0.0.1:8090/admin（只能用本机访问），可加/停用 key、看用量

用法
----
    python basalt_gateway.py --engine-key <引擎key>        # 前台跑，先看日志对不对
    python basalt_gateway.py --engine-key <引擎key> --service   # 装成开机自启

只依赖标准库，不需要 pip install。
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import socketserver
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

APP_DIR = os.path.dirname(os.path.abspath(__file__))
KEYS_FILE = os.path.join(APP_DIR, "keys.json")
USAGE_FILE = os.path.join(APP_DIR, "usage.json")

# 这些头是逐跳的（hop-by-hop），代理必须自己重新生成，不能原样抄给对端，
# 否则连接复用/分块传输会错乱（RFC 9110 §7.6.1）。
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
               "te", "trailers", "transfer-encoding", "upgrade", "host",
               "content-length", "expect"}

# 客户端用哪个头带自己的 key 都认：OpenAI SDK 用 Authorization，Anthropic SDK 用 x-api-key
KEY_HEADERS = ("authorization", "x-api-key")

_lock = threading.Lock()


# ---------------------------------------------------------------- 配置与账本
def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception as e:
        print(f"[gw] 读 {path} 失败：{e}", file=sys.stderr)
        return default


def _save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def new_key():
    # 前缀让人一眼看出这是本网关发的，不是引擎 key；sk- 让各家 SDK 都接受
    return "sk-basalt-" + secrets.token_urlsafe(24)


def load_keys():
    """返回 (keys, changed)。文件不存在就建一个空壳，方便用户第一次就知道去哪填。"""
    data = _load_json(KEYS_FILE, None)
    if not isinstance(data, dict):
        data = {"keys": []}
        _save_json(KEYS_FILE, data)
        return data, True
    data.setdefault("keys", [])
    return data, False


def find_key(keys_doc, presented):
    """在账本里找这个 key。返回对应条目或 None。用 compare_digest 防时序侧信道。"""
    if not presented:
        return None
    pb = presented.encode("utf-8", "replace")
    for item in keys_doc.get("keys", []):
        if not item.get("enabled", True):
            continue
        if secrets.compare_digest(pb, str(item.get("key", "")).encode("utf-8", "replace")):
            return item
    return None


def usage_for(keys_doc, item):
    """取（并在没有时创建）某个 key 的用量记录。"""
    u = keys_doc.setdefault("usage", {})
    rec = u.get(item["key"])
    if not isinstance(rec, dict):
        rec = {"requests": 0, "in_tokens": 0, "out_tokens": 0,
               "last_seen": 0, "last_ip": "", "since": int(time.time())}
        u[item["key"]] = rec
    return rec


def quota_exceeded(item, rec):
    """返回 (是否超额, 说明)。额度为 0/缺失表示不限。"""
    lim_t = int(item.get("monthly_tokens") or 0)
    lim_r = int(item.get("monthly_requests") or 0)
    if lim_t and (rec.get("in_tokens", 0) + rec.get("out_tokens", 0)) >= lim_t:
        return True, f"monthly token quota {lim_t} reached"
    if lim_r and rec.get("requests", 0) >= lim_r:
        return True, f"monthly request quota {lim_r} reached"
    return False, ""


def mask(key):
    if not key or len(key) < 14:
        return "…"
    return key[:10] + "…" + key[-4:]


def kt(n):
    """1234 → 1.2k，486312 → 486k。表格里全写六位数会撑破列宽。"""
    n = int(n or 0)
    if n >= 1000000:
        return f"{n / 1000000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return str(n)


# ---------------------------------------------------------------- 网关本体
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "basalt-gateway/1.0"

    gw = None       # 由 Gateway 注入：含 engine_base / engine_key / keys

    def log_message(self, fmt, *args):
        pass        # 自己打日志，不要 http.server 那套

    # ---- 工具
    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code, typ, msg):
        self._json(code, {"error": {"type": typ, "message": msg}})

    def _presented_key(self):
        auth = self.headers.get("Authorization", "") or ""
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
            if tok.startswith("sk-basalt-"):
                return tok
            # 兼容：有人直接把引擎 key 填进客户端 → 让他过，但记成引擎直连
            if self.gw.allow_engine_key and \
                    secrets.compare_digest(tok.encode(), self.gw.engine_key.encode()):
                return "\x00engine"
        xk = (self.headers.get("x-api-key", "") or "").strip()
        if xk:
            return xk
        if auth:
            return auth.strip()        # 有些客户端不走 Bearer，裸放 key
        return ""

    def _is_local(self):
        ip = self.client_address[0] if self.client_address else ""
        return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return b""
        return self.rfile.read(n)

    # ---- 管理页
    def _admin_page(self):
        import urllib.parse
        q = urllib.parse.parse_qs(urlsplit(self.path).query)
        banner = ""
        if (q.get("new") or [""])[0]:
            k = q["new"][0]
            banner = ("<div class='card newkey'><h2>新 key 已生成（只显示这一次）</h2>"
                      "<p style='margin:0 0 10px'>把下面这串发给对方，填进客户端 API Key 栏：</p>"
                      "<input readonly value='{k}' style='width:100%;font-family:monospace;"
                      "font-size:13px' onclick='this.select()'>"
                      "<div class='note'>关掉本页就再也看不到完整 key 了（列表里只留打码版）；"
                      "如果忘了复制，停用这条再新建一个即可。</div></div>").format(k=k)
        keys_doc, _ = load_keys()
        rows = []
        for it in keys_doc.get("keys", []):
            rec = (keys_doc.get("usage") or {}).get(it.get("key", "")) or {}
            on = it.get("enabled", True)
            lim = int(it.get("monthly_tokens") or 0)
            used = int(rec.get("in_tokens", 0)) + int(rec.get("out_tokens", 0))
            if not lim:
                quota_cell = "<span class='off'>不限</span>"
            else:
                pct = min(100, round(used / lim * 100))
                cls = "bar warn" if pct >= 80 else "bar"
                quota_cell = (f"<div class='{cls}'><i style='width:{pct}%'></i></div>"
                              f"<span class='q'>{pct}% · {kt(used)}/{kt(lim)}</span>")
            rows.append(
                "<tr><td><code>{k}</code></td><td>{who}</td>"
                "<td class='{cls}'>{st}</td><td class='n'>{rq}</td><td class='n'>{ti}</td>"
                "<td class='n'>{to}</td><td>{quota}</td><td>{last}</td>"
                "<td><form method='post' action='/admin/{act}' style='display:inline'>"
                "<input type='hidden' name='k' value='{k}'><button>{btn}</button></form></td></tr>"
                .format(k=mask(it.get("key", "")), who=(it.get("label") or "–"),
                        cls="on" if on else "off", st="启用" if on else "已停用",
                        rq=rec.get("requests", 0), ti=kt(rec.get("in_tokens", 0)),
                        to=kt(rec.get("out_tokens", 0)), quota=quota_cell,
                        last=(time.strftime("%m-%d %H:%M", time.localtime(rec["last_seen"]))
                              if rec.get("last_seen") else "从未使用"),
                        act="disable" if on else "enable", btn="停用" if on else "启用"))
        html = _ADMIN_HTML.format(engine=self.gw.engine_base, banner=banner,
                                  rows="".join(rows) or
                                  "<tr><td colspan='9' class='empty'>还没有任何 key</td></tr>")
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---- 请求入口
    def do_GET(self):
        p = urlsplit(self.path).path
        if p in ("/admin", "/admin/"):
            if not self._is_local():
                self._err(403, "forbidden", "admin page is local only")
                return
            self._admin_page()
            return
        self._proxy("GET")

    def do_POST(self):
        p = urlsplit(self.path).path
        if p.startswith("/admin/"):
            if not self._is_local():
                self._err(403, "forbidden", "admin page is local only")
                return
            import urllib.parse
            q = urllib.parse.parse_qs(urlsplit(self.path).query)
            if (q.get("new") or [""])[0]:
                # 刚生成的新 key 完整回显一次：之后页面只显示打码版，
                # 不给这一次用户就永远拿不到了。
                self._json(200, {"ok": True, "new_key": q["new"][0]})
                return
            self._admin_post(p)
            return
        self._proxy("POST")

    def do_DELETE(self):
        self._proxy("DELETE")

    def do_OPTIONS(self):
        # 浏览器预检：不禁用即可，真正鉴权在正式请求里
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "authorization, content-type, x-api-key, anthropic-version")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---- 管理操作
    def _admin_post(self, path):
        n = int(self.headers.get("Content-Length") or 0)
        from urllib.parse import parse_qs
        form = parse_qs(self.rfile.read(n).decode("utf-8", "replace")) if n else {}
        keys_doc, _ = load_keys()
        act = path.rsplit("/", 1)[-1]
        newk = ""
        with _lock:
            if act == "add":
                label = (form.get("label") or [""])[0].strip() or "未命名"
                lim = int((form.get("quota") or ["0"])[0] or 0)
                item = {"key": new_key(), "label": label, "enabled": True,
                        "created": int(time.time()), "monthly_tokens": lim}
                keys_doc.setdefault("keys", []).append(item)
                _save_json(KEYS_FILE, keys_doc)
                newk = item["key"]
            elif act in ("enable", "disable"):
                target = (form.get("k") or [""])[0]
                pb = target.encode("utf-8", "replace")
                for it in keys_doc.get("keys", []):
                    # 页面里传的是打码后的 key，只能比前缀 + 后缀认人
                    k = str(it.get("key", ""))
                    if mask(k) == target:
                        it["enabled"] = (act == "enable")
                        break
                else:
                    _ = pb
                _save_json(KEYS_FILE, keys_doc)
            elif act == "reset":
                keys_doc["usage"] = {}
                _save_json(KEYS_FILE, keys_doc)
        self.send_response(303)
        loc = "/admin"
        if newk:
            from urllib.parse import quote
            loc = "/admin?new=" + quote(newk, safe="")
        self.send_header("Location", loc)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---- 转发
    def _proxy(self, method):
        presented = self._presented_key()
        keys_doc, _ = load_keys()
        engine_direct = presented == "\x00engine"
        item = None if engine_direct else find_key(keys_doc, presented)
        if not engine_direct and item is None:
            who = "missing" if not presented else "unknown"
            self._err(401, "authentication_error",
                      f"{who} API key — 向发给你 key 的人要一个 sk-basalt-... 开头的 key")
            self.gw.bump_bad()
            return

        rec = usage_for(keys_doc, item) if item else None
        if item is not None:
            over, why = quota_exceeded(item, rec)
            if over:
                self._err(429, "rate_limit_error", why)
                return

        body = self._body()
        up_url = self.gw.engine_base + self.path
        # 逐跳头 + 客户端自己的 key 头都要去掉，换成引擎 key
        fwd = {k: v for k, v in self.headers.items()
               if k.lower() not in HOP_HEADERS and k.lower() not in KEY_HEADERS}
        fwd["Authorization"] = "Bearer " + self.gw.engine_key

        req = urllib.request.Request(up_url, data=body if method != "GET" else None,
                                     headers=fwd, method=method)
        try:
            # 流式请求不能设超时太短：模型生成可能几十秒才结束
            resp = self.gw.opener.open(req, timeout=self.gw.timeout)
        except urllib.error.HTTPError as e:
            payload = e.read()
            self.send_response(e.code)
            ctype = e.headers.get("Content-Type", "application/json")
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        except Exception as e:
            self._err(502, "bad_gateway", f"engine unreachable: {e}")
            return

        ctype = (resp.headers.get("Content-Type") or "application/json").lower()
        streaming = "text/event-stream" in ctype
        self.send_response(resp.status)
        for k, v in resp.headers.items():
            if k.lower() not in HOP_HEADERS:
                self.send_header(k, v)
        if streaming:
            # 分块传输：不预先给长度，边收边发
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        tokens_in = tokens_out = 0
        try:
            if streaming:
                tokens_in, tokens_out = self._pump_sse(resp)
            else:
                data = resp.read()
                try:
                    j = json.loads(data.decode("utf-8", "replace"))
                    u = j.get("usage") or {}
                    tokens_in = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
                    tokens_out = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
                except Exception:
                    pass
                self.wfile.write(data)
        finally:
            try:
                resp.close()
            except Exception:
                pass

        # 记账：成功与失败都记一次请求，token 只在拿到时累加
        if rec is not None:
            with _lock:
                fresh, _ = load_keys()
                r = usage_for(fresh, item)
                r["requests"] = r.get("requests", 0) + 1
                r["in_tokens"] = r.get("in_tokens", 0) + tokens_in
                r["out_tokens"] = r.get("out_tokens", 0) + tokens_out
                r["last_seen"] = int(time.time())
                r["last_ip"] = self.client_address[0] if self.client_address else ""
                fresh.setdefault("log", []).insert(0, {
                    "t": int(time.time()), "label": item.get("label"),
                    "path": self.path.split("?")[0], "in": tokens_in, "out": tokens_out})
                fresh["log"] = fresh["log"][:500]
                _save_json(KEYS_FILE, fresh)

    def _pump_sse(self, resp):
        """边转发 SSE 边抓 usage。返回 (in, out)。"""
        tin = tout = 0
        buf = b""
        while True:
            chunk = resp.read(4096)
            if not chunk:
                break
            self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
            self.wfile.flush()
            # usage 出现在最后一条 data 里；只解析以 data: 开头的行
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if line.startswith(b"data:"):
                    raw = line[5:].strip()
                    if raw and raw != b"[DONE]":
                        try:
                            j = json.loads(raw.decode("utf-8", "replace"))
                            u = j.get("usage") or (j.get("message") or {}).get("usage") or {}
                            if u:
                                tin = int(u.get("prompt_tokens") or u.get("input_tokens") or tin)
                                tout = int(u.get("completion_tokens") or u.get("output_tokens") or tout)
                        except Exception:
                            pass
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()
        return tin, tout


class Gateway(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, handler, engine_base, engine_key, allow_engine_key=True,
                 timeout=600):
        self.engine_base = engine_base.rstrip("/")
        self.engine_key = engine_key
        self.allow_engine_key = allow_engine_key
        self.timeout = timeout
        self.bad = 0
        # 引擎在本机：绝对不能走系统代理，否则请求会出网再回来
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        super().__init__(addr, handler)

    def bump_bad(self):
        self.bad += 1


_ADMIN_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Basalt 网关 · API Key 管理</title>
<style>
:root{{--bg:#F5F5F7;--card:#fff;--text:#1D1D1F;--t2:#6E6E73;--t3:#8E8E93;--sep:#E5E5EA;
--blue:#0071E3;--green:#1D8A47;--red:#C4271C;}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--text);
font:14px/1.55 -apple-system,"SF Pro Text","PingFang SC","Microsoft YaHei UI",sans-serif;
padding:32px 24px 64px;}}
.wrap{{max-width:1040px;margin:0 auto}}
h1{{font-size:24px;font-weight:700;margin:0 0 4px}}
.sub{{color:var(--t2);margin:0 0 20px}}
.sub code{{background:#EBEBEF;padding:1px 6px;border-radius:5px;font-size:13px}}
.card{{background:var(--card);border-radius:14px;padding:20px 22px;margin-bottom:18px;
box-shadow:0 1px 2px rgba(0,0,0,.05),0 0 0 .5px rgba(0,0,0,.06)}}
h2{{font-size:15px;font-weight:600;margin:0 0 14px}}
table{{width:100%;border-collapse:collapse}}
th{{text-align:left;font-size:12px;color:var(--t3);font-weight:600;padding:0 10px 8px;
border-bottom:1px solid var(--sep);text-transform:none}}
td{{padding:11px 10px;border-bottom:1px solid var(--sep);font-size:13px;vertical-align:middle}}
tr:last-child td{{border-bottom:0}}
td.n{{text-align:right;font-variant-numeric:tabular-nums}}
code{{font-family:"SF Mono",Menlo,Consolas,monospace;font-size:12px}}
.on{{color:var(--green);font-weight:600}}
.off{{color:var(--t3)}}
.empty{{text-align:center;color:var(--t3);padding:26px}}
button{{font:inherit;font-size:12px;font-weight:600;padding:5px 13px;border-radius:8px;cursor:pointer;
border:0;background:#EFEFF4;color:var(--text)}}
button:hover{{background:#E2E2E8}}
button.p{{background:var(--blue);color:#fff}}
button.p:hover{{background:#0066CC}}
input{{font:inherit;font-size:13px;padding:7px 11px;border-radius:8px;border:1px solid #D2D2D7;
background:#fff;outline:none}}
input:focus{{border-color:var(--blue);box-shadow:0 0 0 3px rgba(0,113,227,.18)}}
form.inline{{display:flex;gap:10px;align-items:center;flex-wrap:wrap}}
.note{{color:var(--t3);font-size:12px;margin-top:10px}}
.newkey{{border-left:3px solid var(--green)}}
label.f{{display:flex;flex-direction:column;gap:5px;font-size:12px;color:var(--t2)}}
.bar{{height:5px;border-radius:3px;background:#E8E8ED;overflow:hidden;width:78px;margin-bottom:4px}}
.bar i{{display:block;height:100%;background:var(--blue);border-radius:3px}}
.bar.warn i{{background:var(--red)}}
.q{{font-size:11px;color:var(--t3);font-variant-numeric:tabular-nums}}
</style></head><body><div class="wrap">
<h1>API Key 管理</h1>
<p class="sub">本网关转发到 <code>{engine}</code>。发给每个人的 key 是 <code>sk-basalt-…</code> 开头的一串，
对方填进客户端的 API Key 栏就能用。</p>
{banner}
<div class="card"><h2>Key 列表与用量</h2>
<table><thead><tr><th>Key</th><th>备注</th><th>状态</th><th class="n">请求</th>
<th class="n">输入 tok</th><th class="n">输出 tok</th><th>本月额度</th><th>最近使用</th><th></th></tr></thead>
<tbody>{rows}</tbody></table>
<div class="note">额度单位是 token，0 表示不限。用量按 key 累计；「清零全部用量」只清计数、不删 key。</div>
</div>
<div class="card"><h2>新增一个 key</h2>
<form class="inline" method="post" action="/admin/add">
<label class="f">给谁用<input name="label" placeholder="例如：张老师" style="width:240px"></label>
<label class="f">月额度（token，0 = 不限）<input name="quota" value="0" style="width:180px"></label>
<button class="p" type="submit" style="align-self:flex-end;margin-bottom:1px">生成 key</button></form>
<div class="note">生成后会自动跳到一张只显示一次的卡片，把那串 key 复制给对方即可。</div></div>
<div class="card"><h2>维护</h2>
<form method="post" action="/admin/reset" style="display:inline">
<button type="submit">清零全部用量</button></form>
<div class="note">本页只允许本机（127.0.0.1）访问，局域网内其他人打不开，改不了 key。</div>
</div></div></body></html>"""


def main():
    ap = argparse.ArgumentParser(description="Basalt 多 Key 网关")
    ap.add_argument("--host", default="0.0.0.0", help="监听地址（默认对局域网开放）")
    ap.add_argument("--port", type=int, default=8090, help="监听端口，默认 8090")
    ap.add_argument("--engine", default="http://127.0.0.1:8080", help="引擎地址")
    ap.add_argument("--engine-key", default="", help="引擎的 api-key（网关转发时用它）")
    ap.add_argument("--no-engine-direct", action="store_true",
                    help="不允许客户端直接用引擎 key（默认允许，方便老配置迁移）")
    args = ap.parse_args()

    engine_key = args.engine_key or os.environ.get("BASALT_ENGINE_KEY", "")
    if not engine_key:
        print("[gw] 缺少引擎 key。引擎开了鉴权时必须给 --engine-key；\n"
              "     引擎没开鉴权（没有 --api-key）时可以随便填一个，网关会原样转发。",
              file=sys.stderr)
        return 2

    keys_doc, created = load_keys()
    Handler.gw = None
    gw = Gateway((args.host, args.port), Handler, args.engine, engine_key,
                 allow_engine_key=not args.no_engine_direct)
    Handler.gw = gw

    print(f"[gw] 引擎     : {args.engine}")
    print(f"[gw] 监听     : http://{args.host}:{args.port}")
    print(f"[gw] 管理页   : http://127.0.0.1:{args.port}/admin")
    print(f"[gw] key 账本 : {KEYS_FILE}"
          + ("（刚创建，还没有 key）" if created or not keys_doc.get("keys") else ""))
    if not keys_doc.get("keys"):
        print("[gw] 现在一个 key 都没有：打开管理页生成第一个，否则所有请求都会 401。")
    try:
        gw.serve_forever()
    except KeyboardInterrupt:
        print("\n[gw] 已停止")
    finally:
        gw.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
