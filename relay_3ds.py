#!/usr/bin/env python3
# ros2_3DS: 3DSブラウザ -> HTTP GET -> ROS 2 (rclpy)
# 送る型は topics.json で決まる (std_msgs もカスタム型も同じ扱い)。
# 表示は起動1行と操作結果のみ。エラーは1行だけ出す。
import gzip
import html
import importlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse, unquote_plus

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8000
VERSION = "21"


def load_topics():
    try:
        with open(os.path.join(HERE, "topics.json"), encoding="utf-8") as f:
            text = f.read()
        try:
            t = json.loads(text)
        except Exception:
            # 同じ内容が2回貼られたファイルでも最初の1個だけ読む
            t, _ = json.JSONDecoder().raw_decode(text.lstrip())
        if isinstance(t, dict) and (t.get("messages") or t.get("services")):
            # "topic"/"service" でも元の ros2_phone 形式の "name" でも読めるようにそろえる
            for m in t.get("messages", []):
                m["topic"] = m.get("topic") or m.get("name")
            for s in t.get("services", []):
                s["service"] = s.get("service") or s.get("name")
            return t
    except Exception:
        pass
    return {"messages": [
        {"topic": "/test_bool", "type": "std_msgs/msg/Bool", "fields": {"data": True}},
        {"topic": "/test_string", "type": "std_msgs/msg/String", "fields": {"data": "Hello ROS2"}},
        {"topic": "/potato_test", "type": "potato_messages/msg/PotatoTest",
         "fields": {"enable": True, "speed": 0.5, "direction": 1, "mode": "manual"}}],
        "services": [
        {"service": "/potato_service", "type": "potato_messages/srv/PotatoService",
         "fields": {"value": 10}}]}


def flatten_fields(fields, prefix=""):
    # 入れ子 {"linear": {"x": 0.5}} を {"linear.x": 0.5} に開く
    flat = {}
    for k, v in (fields or {}).items():
        key = prefix + str(k)
        if isinstance(v, dict):
            flat.update(flatten_fields(v, key + "."))
        else:
            flat[key] = v
    return flat


TOPICS = load_topics()
MSG_DEFS = [m for m in TOPICS.get("messages", []) if m.get("topic") and m.get("type")]
SRV_DEFS = [s for s in TOPICS.get("services", []) if s.get("service") and s.get("type")]
for _d in MSG_DEFS + SRV_DEFS:
    _d["fields"] = flatten_fields(_d.get("fields") or {})
LAST = {}
LOG = []  # 送信結果のログ (上画面にコマンドライン風に表示)
for _d in MSG_DEFS:
    LAST[_d["topic"]] = dict(_d.get("fields") or {})
for _d in SRV_DEFS:
    LAST[_d["service"]] = dict(_d.get("fields") or {})


def load_class(type_str):
    # "potato_messages/msg/PotatoTest" -> potato_messages.msg.PotatoTest
    pkg, kind, name = type_str.split("/")
    mod = importlib.import_module("{}.{}".format(pkg, kind))
    return getattr(mod, name)


def field_names(cls):
    try:
        return list(cls.get_fields_and_field_types().keys())
    except Exception:
        slots = getattr(cls, "__slots__", None)
        return [str(s).lstrip("_") for s in slots] if slots else None


def parse_bool(s):
    return str(s).strip().lower() in ("true", "1", "on", "yes")


def coerce(current, raw):
    # 実物のフィールドの型に合わせて文字列を変換する
    if isinstance(current, bool):
        return parse_bool(raw)
    if isinstance(current, int):
        return int(float(raw)) if "." in str(raw) else int(raw)
    if isinstance(current, float):
        return float(raw)
    if isinstance(current, (bytes, bytearray)):
        return bytes(int(float(x)) for x in str(raw).replace(",", " ").split())
    if isinstance(current, (list, tuple)) or type(current).__name__ == "array":
        # 配列はカンマ区切り。要素の型は実物の先頭要素に合わせる
        items = [x.strip() for x in str(raw).split(",") if x.strip() != ""]
        proto = current[0] if len(current) else None
        out = []
        for x in items:
            if isinstance(proto, bool):
                out.append(parse_bool(x))
            elif isinstance(proto, int):
                out.append(int(float(x)))
            elif isinstance(proto, float):
                out.append(float(x))
            elif proto is None:
                try:
                    out.append(int(x))
                except ValueError:
                    try:
                        out.append(float(x))
                    except ValueError:
                        out.append(x)
            else:
                out.append(x)
        return out
    return str(raw)


def fill(obj, values):
    """values (文字列dict) を obj のフィールドへ代入。失敗したら理由を返す。
    "linear.x" のような入れ子フィールドもたどる。"""
    for name, raw in values.items():
        parts = str(name).split(".")
        target = obj
        bad = None
        for p in parts[:-1]:
            actual = field_names(type(target))
            if actual is not None and p not in actual:
                bad = p
                break
            target = getattr(target, p, None)
            if target is None:
                bad = p
                break
        if bad is not None:
            return "フィールド {} が無い ({})".format(bad, name)
        leaf = parts[-1]
        actual = field_names(type(target))
        if actual is not None and leaf not in actual:
            return "フィールド {} が無い (実物: {})".format(leaf, "/".join(actual))
        try:
            setattr(target, leaf, coerce(getattr(target, leaf), raw))
        except Exception as e:
            return "{} への代入失敗: {}".format(name, e)
    return None


def describe(obj):
    names = field_names(type(obj)) if obj is not None else None
    if names:
        return ", ".join("{}={}".format(n, getattr(obj, n)) for n in names)
    return repr(obj)


class Ros:
    def __init__(self):
        try:
            import rclpy
        except Exception as e:
            print("ERROR: rclpy を読み込めない: {}".format(e), flush=True)
            sys.exit(1)
        rclpy.init(args=None)
        self._rclpy = rclpy
        self.node = rclpy.create_node("ros2_3DS")
        self.pubs = {}     # topic -> (cls, publisher)
        self.clients = {}  # service -> (cls, client)
        for d in MSG_DEFS:
            try:
                cls = load_class(d["type"])
            except Exception:
                print("ERROR: {} が無い ({} は送れない)".format(d["type"], d["topic"]), flush=True)
                continue
            self._check(d["topic"], cls, d.get("fields") or {})
            self.pubs[d["topic"]] = (cls, self.node.create_publisher(cls, d["topic"], 10))
        for d in SRV_DEFS:
            try:
                cls = load_class(d["type"])
            except Exception:
                print("ERROR: {} が無い ({} は呼べない)".format(d["type"], d["service"]), flush=True)
                continue
            self._check(d["service"], cls.Request, d.get("fields") or {})
            self.clients[d["service"]] = (cls, self.node.create_client(cls, d["service"]))
        self._lock = threading.Lock()
        threading.Thread(target=self._spin, daemon=True).start()

    @staticmethod
    def _check(name, cls, fields):
        # topics.json は一部フィールドだけでもよい。無いフィールド名だけ知らせる
        actual = field_names(cls)
        if actual is None:
            return
        tops = {str(k).split(".")[0] for k in fields}
        unknown = sorted(tops - set(actual))
        if unknown:
            print("ERROR: {} に無いフィールド {} (実物: {})".format(
                name, "/".join(unknown), "/".join(actual)), flush=True)

    def _spin(self):
        try:
            self._rclpy.spin(self.node)
        except Exception:
            pass

    def publish(self, topic, values):
        if topic not in self.pubs:
            return "型が読み込めていない"
        cls, pub = self.pubs[topic]
        m = cls()
        err = fill(m, values)
        if err:
            return err
        with self._lock:
            pub.publish(m)
        return None

    def call(self, service, values):
        if service not in self.clients:
            return None, "型が読み込めていない"
        cls, client = self.clients[service]
        if not client.wait_for_service(timeout_sec=2.0):
            return None, "{} が見つからない".format(service)
        req = cls.Request()
        err = fill(req, values)
        if err:
            return None, err
        done = threading.Event()
        holder = {}

        def _cb(future):
            try:
                holder["res"] = future.result()
            except Exception as e:
                holder["err"] = str(e)
            done.set()

        client.call_async(req).add_done_callback(_cb)
        if not done.wait(5.0):
            return None, "応答なし (5秒)"
        if "err" in holder:
            return None, holder["err"]
        return describe(holder.get("res")), None

    def close(self):
        try:
            self.node.destroy_node()
            self._rclpy.shutdown()
        except Exception:
            pass


ROS = None


def esc(v):
    return html.escape(str(v), quote=True)


_FALLBACK_CSS = '*{-webkit-box-sizing:border-box;box-sizing:border-box}\nbody{margin:0;background:#101827;color:#fff;font-family:sans-serif;font-size:16px;line-height:1.4}\n#top{width:400px;height:220px;overflow:hidden}\n#bottom{position:relative;width:320px;height:212px;overflow:hidden;margin:0 auto;padding:6px 8px}\nbody.scroll #top,body.scroll #bottom{height:auto;overflow:visible}\nheader{background:#1e293b;padding:4px 18px;margin:0 0 6px}\n#conn{color:#4ade80;font-size:14px}\n.ver{color:#64748b;font-size:11px}\nmain{padding:0 18px}\n#selName{font-size:22px;font-weight:bold;margin:16px 0 0;text-align:center}\nsection.panel{padding:2px 4px 0}\nh2{font-size:17px;margin:0 0 3px}\n#topicSelect{width:100%;height:40px;padding:4px 8px;font-size:17px;margin:2px 0 6px}\ninput[disabled],select[disabled]{opacity:.45}\n#kind{font-size:13px;color:#93c5fd;margin:6px 0 0;text-align:center}\ntable{width:100%;border-collapse:collapse}\ntd{padding:2px 1px;vertical-align:middle}\ntd.fn{font-size:13px;width:16%}\ntd.fv{width:34%;overflow:hidden}\ntd.fv input,td.fv select{width:100%;height:28px;padding:2px 6px;font-size:15px;margin:0}\nform.f1 td.fn{width:40%}\nform.f1 td.fv{width:60%}\n.btn{position:absolute;left:8px;right:8px;bottom:6px;display:block;height:36px;padding:0;margin:0;background:#2563eb;color:#fff;text-decoration:none;font-size:16px;text-align:center;border:2px solid transparent}\nbody.scroll .btn{position:static;width:100%;margin:8px 0 0}\n.btn:active{background:#1d4ed8}\ninput.btn[disabled]{background:#334155;color:#94a3b8}\n.st{border:2px solid #2563eb;background:#0b1220;padding:6px 8px;margin:10px 0 0;font-size:13px;line-height:1.5;white-space:pre-wrap;text-align:left}\nbody.t1 header{padding:2px 18px;margin:0 0 5px}\nbody.t1 #selName{font-size:19px;margin:10px 0 0}\nbody.t1 #topicSelect{height:36px;font-size:16px}\nbody.t1 #bottom{padding:4px 6px}\nbody.t1 h2{font-size:15px;margin:0 0 2px}\nbody.t1 td{padding:1px}\nbody.t1 td.fn{font-size:12px}\nbody.t1 td.fv input,body.t1 td.fv select{height:24px;font-size:14px}\nbody.t1 .btn{height:32px;left:6px;right:6px;bottom:4px;font-size:15px}\nbody.t1 .st{padding:5px 7px;margin:8px 0 0;font-size:12px;line-height:1.45}\nbody.t2 #topicSelect{height:32px;font-size:14px}\nbody.t2 #kind{display:none}\nbody.t2 #selName{font-size:16px;margin:8px 0 0}\nbody.t2 h2{font-size:14px}\nbody.t2 td.fn{font-size:11px}\nbody.t2 td.fv input,body.t2 td.fv select{height:20px;font-size:13px}\nbody.t2 .btn{height:28px;font-size:14px}\nbody.t2 .st{padding:4px 6px;margin:6px 0 0;font-size:11px;line-height:1.4}'

# HTMLは index.html に分離してある。{{...}} を置き換えて使う。
# index.html を編集すれば再起動なしで反映される (mtimeを見て読み直す)。
_FALLBACK_TPL = {
    "SKELETON": ('<!DOCTYPE html><html><head><meta charset="utf-8">'
                 '<meta name="viewport" content="width=400">'
                 '<link rel="stylesheet" href="/style.css">'
                 '<noscript><style>#top,#bottom{height:auto;overflow:visible}</style></noscript></head>'
                 '<body{{BODY_CLASS}}><div id="top"><header><span id="conn">接続成功</span> '
                 '<span class="ver">v{{VERSION}}</span></header>'
                 '<main><div id="selName">{{SELNAME}}</div><div id="kind">{{KIND}}</div>'
                 '<div id="result" class="st"{{STATUS_STYLE}}>{{STATUS}}</div></main></div>'
                 '<div id="bottom"><select id="topicSelect"{{NAV_STYLE}}>{{TOPIC_OPTIONS}}</select>'
                 '{{SECTIONS}}</div>'
                 '<script src="/app.js"></script></body></html>'),
    "OPTION": '<option value="sec-{{ANCHOR}}" data-kind="{{KIND}}"{{SELECTED}}>{{TOPIC}}</option>',
    "SECTION": '<section class="panel" id="sec-{{ANCHOR}}"><h2>{{TOPIC}}</h2>{{BODY}}</section>',
    "FORM": ('<form class="{{FORM_CLASS}}" action="{{ACTION}}" method="get">'
             '<input type="hidden" name="{{HIDDEN_NAME}}" value="{{TOPIC}}">'
             '<table>{{FIELDS}}</table>'
             '<input class="btn" type="submit" value="{{SUBMIT}}"></form>'),
    "FIELD_TEXT": ('<td class="fn">{{NAME}}</td><td class="fv">'
                   '<input type="text" name="{{NAME}}" value="{{VALUE}}" data-kind="{{KIND}}"></td>'),
    "FIELD_BOOL": ('<td class="fn">{{NAME}}</td><td class="fv"><select name="{{NAME}}">'
                   '<option value="true"{{TRUE_SELECTED}}>True</option>'
                   '<option value="false"{{FALSE_SELECTED}}>False</option></select></td>'),
    "NO_TYPE": "<p>型が無い: {{TYPE}}</p>",
}
_tpl_cache = {"mtime": None, "tpl": None}
_tpl_warned = False


def load_templates():
    global _tpl_warned
    path = os.path.join(HERE, "index.html")
    try:
        mtime = os.path.getmtime(path)
        if _tpl_cache["mtime"] == mtime and _tpl_cache["tpl"] is not None:
            return _tpl_cache["tpl"]
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except Exception:
        if not _tpl_warned:
            print("ERROR: index.html を読めない (内蔵の簡易表示で続ける)", flush=True)
            _tpl_warned = True
        return _FALLBACK_TPL
    tpl = dict(_FALLBACK_TPL)
    skeleton = text
    for name in ("OPTION", "SECTION",
                 "FORM", "FIELD_TEXT", "FIELD_BOOL", "NO_TYPE"):
        start = "<!--T:{}-->".format(name)
        end = "<!--/T:{}-->".format(name)
        i, j = text.find(start), text.find(end)
        if i >= 0 and j > i:
            tpl[name] = text[i + len(start):j]
            skeleton = skeleton.replace(text[i:j + len(end)], "")
    tpl["SKELETON"] = skeleton
    _tpl_cache["mtime"] = mtime
    _tpl_cache["tpl"] = tpl
    return tpl


def render(tpl, raw=(), **kw):
    out = tpl
    for key, value in kw.items():
        out = out.replace("{{" + key + "}}",
                          str(value) if key in raw else esc(value))
    return out


def field_input(tpl, name, value):
    if isinstance(value, bool):
        return render(tpl["FIELD_BOOL"], NAME=name,
                    TRUE_SELECTED=" selected" if value else "",
                    FALSE_SELECTED="" if value else " selected")
    if isinstance(value, (list, tuple)):
        return render(tpl["FIELD_TEXT"], NAME=name, KIND="numbers",
                      VALUE=",".join(str(v) for v in value))
    kind = "number" if isinstance(value, (int, float)) else "text"
    return render(tpl["FIELD_TEXT"], NAME=name, VALUE=value, KIND=kind)


def anchor(name):
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(name))


_ASSET_CACHE = {}


def read_asset(fname, fallback):
    path = os.path.join(HERE, fname)
    try:
        mtime = os.path.getmtime(path)
        cached = _ASSET_CACHE.get(fname)
        if cached and cached[0] == mtime:
            return cached[1]
        with open(path, encoding="utf-8") as f:
            text = f.read()
        _ASSET_CACHE[fname] = (mtime, text)
        return text
    except Exception:
        return fallback


def inline_assets(html_text):
    # 3DSは往復が遅いので、CSS/JSをページに埋め込んで1回の取得で済ませる。
    # 編集は style.css / app.js のままでよい (mtimeを見て読み直す)。
    css = read_asset("style.css", _FALLBACK_CSS)
    html_text = html_text.replace(
        '<link rel="stylesheet" href="/style.css">',
        "<style>" + css + "</style>")
    js = read_asset("app.js", "")
    if "</script" not in js.lower():
        html_text = html_text.replace(
            '<script src="/app.js"></script>',
            "<script>" + js + "</script>")
    return html_text


def field_rows(tpl, fields):
    # フィールドを2つずつテーブル行にする (floatの重なりを無くす)
    cells = [field_input(tpl, n, v) for n, v in fields.items()]
    if len(cells) == 1:
        return "<tr>" + cells[0] + "</tr>"
    rows = []
    for i in range(0, len(cells), 2):
        pair = cells[i:i + 2]
        if len(pair) == 1:
            pair.append('<td class="fn"></td><td class="fv"></td>')
        rows.append("<tr>" + "".join(pair) + "</tr>")
    return "".join(rows)


def page(status, status_for=None):
    tpl = load_templates()
    options = []
    sections = []
    all_names = ([(d["topic"], "TOPIC") for d in MSG_DEFS]
                 + [(d["service"], "SERVICE") for d in SRV_DEFS])
    visible = status_for if status and status_for in [n for n, _ in all_names] else (
        all_names[0][0] if all_names else None)
    kind = ""
    for n, k in all_names:
        options.append(render(tpl["OPTION"], raw=("SELECTED",), TOPIC=n,
                              ANCHOR=anchor(n), KIND=k,
                              SELECTED=" selected" if n == visible else ""))
        if n == visible:
            kind = k
    for d in MSG_DEFS:
        topic = d["topic"]
        fields = LAST[topic]
        if topic not in ROS.pubs:
            body = render(tpl["NO_TYPE"], TYPE=d["type"])
        else:
            body = render(tpl["FORM"], raw=("FIELDS",), ACTION="/pub",
                          HIDDEN_NAME="topic", TOPIC=topic, SUBMIT="送信",
                          FORM_CLASS="f1" if len(fields) == 1 else "f2",
                          FIELDS=field_rows(tpl, fields))
        sections.append(render(tpl["SECTION"], raw=("BODY",),
                               TOPIC=topic, ANCHOR=anchor(topic), BODY=body))
    for d in SRV_DEFS:
        service = d["service"]
        if service not in ROS.clients:
            body = render(tpl["NO_TYPE"], TYPE=d["type"])
        else:
            body = render(tpl["FORM"], raw=("FIELDS",), ACTION="/call",
                          HIDDEN_NAME="service", TOPIC=service, SUBMIT="呼び出し",
                          FORM_CLASS="f1" if len(LAST[service]) == 1 else "f2",
                          FIELDS=field_rows(tpl, LAST[service]))
        sections.append(render(tpl["SECTION"], raw=("BODY",),
                               TOPIC=service, ANCHOR=anchor(service), BODY=body))

    nav_style = ' style="display:none"' if not MSG_DEFS and not SRV_DEFS else ""
    return inline_assets(render(tpl["SKELETON"],
                  raw=("SECTIONS", "TOPIC_OPTIONS", "NAV_STYLE", "BODY_CLASS", "STATUS_STYLE", "STATUS"),
                  SECTIONS="".join(sections),
                  TOPIC_OPTIONS="".join(options),
                  NAV_STYLE=nav_style, VERSION=VERSION, KIND=kind,
                  SELNAME=visible or "",
                  STATUS="<br>".join(esc(line) for line in LOG[-4:]),
                  STATUS_STYLE="" if LOG else ' style="display:none"',
                  BODY_CLASS=' class="scroll"' if any(
                      len(v) > 4 for v in LAST.values()) else ""))


# 旧URL互換: /bool /string /potato /service
ALIASES = {
    "/bool": ("pub", "/test_bool", {"data": "data"}),
    "/string": ("pub", "/test_string", {"t": "data"}),
    "/potato": ("pub", "/potato_test",
                {"enable": "enable", "speed": "speed", "direction": "direction", "mode": "mode"}),
    "/service": ("call", "/potato_service", {"value": "value"}),
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        pass

    def setup(self):
        super().setup()
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass

    def _send(self, body, ctype="text/html; charset=utf-8", code=200,
              last_modified=None):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if last_modified:
            self.send_header("Last-Modified", last_modified)
            self.send_header("Cache-Control", "no-cache")
        elif ctype.startswith("text/html"):
            # 古いページがブラウザに残らないよう毎回取り直させる
            self.send_header("Cache-Control", "no-store")
        if len(data) > 512 and "gzip" in self.headers.get("Accept-Encoding", ""):
            data = gzip.compress(data)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _values(self, qs, name, keymap=None):
        values = {}
        for field in LAST.get(name, {}):
            src = field
            if keymap:
                src = next((k for k, v in keymap.items() if v == field), field)
            if src in qs:
                values[field] = unquote_plus(qs[src][0])
        return values

    def _remember(self, name, values):
        for field, raw in values.items():
            cur = LAST[name].get(field)
            try:
                LAST[name][field] = coerce(cur, raw) if cur is not None else raw
            except Exception:
                LAST[name][field] = raw

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/mini":
            self._send("OK", "text/plain; charset=utf-8")
            return

        if path in ("/style.css", "/app.js"):
            fname = path.lstrip("/")
            ctype = ("text/css; charset=utf-8" if fname.endswith(".css")
                     else "text/javascript; charset=utf-8")
            fpath = os.path.join(HERE, fname)
            try:
                mtime = os.path.getmtime(fpath)
                ims = self.headers.get("If-Modified-Since")
                if ims:
                    try:
                        if parsedate_to_datetime(ims).timestamp() >= int(mtime):
                            self.send_response(304)
                            self.end_headers()
                            return
                    except Exception:
                        pass
                self._send(read_asset(fname, ""), ctype,
                           last_modified=formatdate(mtime, usegmt=True))
            except Exception:
                # 無くても画面は動く。CSSは簡易版、JSは空を返す
                self._send(_FALLBACK_CSS if fname.endswith(".css") else "",
                           ctype)
            return

        kind = name = None
        keymap = None
        if path == "/pub":
            kind, name = "pub", qs.get("topic", [""])[0]
        elif path == "/call":
            kind, name = "call", qs.get("service", [""])[0]
        elif path in ALIASES:
            kind, name, keymap = ALIASES[path]

        plain = qs.get("plain", [""])[0] == "1"  # JS (XHR) 用の文字だけ応答

        if kind == "pub" and name in LAST:
            values = self._values(qs, name, keymap)
            self._remember(name, values)
            err = ROS.publish(name, values)
            if err:
                msg = "{}を送れませんでした: {}".format(name, err)
            else:
                msg = "{}を送りました！".format(name)
            print(msg, flush=True)
            LOG.append(msg)
            if plain:
                self._send(msg, "text/plain; charset=utf-8")
            else:
                self._send(page(msg, name))
            return

        if kind == "call" and name in LAST:
            values = self._values(qs, name, keymap)
            self._remember(name, values)
            res, err = ROS.call(name, values)
            if err:
                msg = "{}を送れませんでした: {}".format(name, err)
            else:
                msg = "{}を送りました！ 応答: {}".format(name, res)
            print(msg, flush=True)
            LOG.append(msg)
            if plain:
                self._send(msg, "text/plain; charset=utf-8")
            else:
                self._send(page(msg, name))
            return

        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path in ("/", "/index.html", "/controller", "/controller.html"):
            self._send(page(""))
            return

        self._send("not found", "text/plain; charset=utf-8", code=404)


def _parse_ip_addr(text):
    ips = []
    for line in str(text).splitlines():
        parts = line.split()
        for i, p in enumerate(parts):
            if p == "inet" and i + 1 < len(parts):
                ip = parts[i + 1].split("/")[0]
                if ip not in ips and not ip.startswith("127."):
                    ips.append(ip)
    return ips


def local_ipv4s():
    # 全インターフェースのIPv4を拾う。mirrored WSLでは
    # getaddrinfo(ホスト名)だけだとホットスポット側(192.168.137.1)を
    # 取りこぼすことがあるため ip コマンドを主にする
    ips = []
    try:
        out = subprocess.check_output(
            ["ip", "-4", "-o", "addr", "show"], text=True, timeout=3)
        ips = _parse_ip_addr(out)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip not in ips and not ip.startswith("127."):
            ips.append(ip)
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    return [ip for ip in ips if not ip.startswith("169.254.")]


def _ip_rank(ip):
    if ip.startswith("192.168.137."):
        return 0  # Windowsモバイルホットスポット
    if ip.startswith("192.168."):
        return 1
    if ip.startswith("10."):
        return 2
    try:
        a, b = ip.split(".")[:2]
        if int(a) == 172 and 16 <= int(b) <= 31:
            return 3
    except Exception:
        pass
    return 4


def pick_ips(ips):
    # 3DSから届く候補を優先順に。私設アドレスが無ければ全部出す
    cand = [ip for ip in ips if _ip_rank(ip) < 4]
    return sorted(cand or ips, key=_ip_rank)


def main():
    global ROS
    ROS = Ros()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    print("ros2_3DS v{} :{}".format(VERSION, PORT), flush=True)
    for ip in pick_ips(local_ipv4s()):
        print("3DS: http://{}:{}/".format(ip, PORT), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ROS.close()


if __name__ == "__main__":
    main()
