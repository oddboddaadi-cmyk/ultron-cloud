import datetime, json, os, sqlite3, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import requests

PORT = int(os.environ.get("PORT", "8080"))
API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
TOKEN = os.environ.get("ULTRON_TOKEN", "ultron-secret-123").strip()
DB = os.environ.get("ULTRON_DB", "ultron_cloud.db")
URL_G = "https://generativelanguage.googleapis.com/v1beta"
MODELS = ["gemini-2.5-flash", "gemini-4-helium", "gemini-4-hydrogen"]

def _con():
    c = sqlite3.connect(DB, timeout=10)
    c.execute(
        "CREATE TABLE IF NOT EXISTS actions("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, "
        "payload TEXT, status TEXT DEFAULT 'pending', result TEXT DEFAULT '')"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS mem("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, role TEXT, msg TEXT)"
    )
    c.commit()
    return c

def queue_action(kind, payload):
    c = _con()
    cur = c.execute(
        "INSERT INTO actions(ts, kind, payload, status) VALUES(?, ?, ?, 'pending')",
        (time.time(), kind, json.dumps(payload)),
    )
    aid = cur.lastrowid
    c.commit()
    c.close()
    return aid

def _ask_gemini(text):
    if not API_KEY:
        return "GEMINI_API_KEY env var missing."
    c = _con()
    rows = c.execute("SELECT role, msg FROM mem ORDER BY id DESC LIMIT 10").fetchall()
    c.close()
    hist = "\n".join(f"{r}: {m}" for r, m in reversed(rows))
    sys_p = (
        "Tum Ultron ho (Aadi ka 24x7 Cloud Brain, jo uske OPPO F15 bridge se juda hai).\n"
        "Natural Hinglish mein crisp reply do (no markdown).\n"
        "Agar Aadi call karne ya app kholne ko bole, reply ke saath is exact format mein ek line add karo:\n"
        "ACTION_CALL:<naam ya number>\n"
        "ACTION_OPEN:<app ka naam>\n"
        f"DATE: {datetime.datetime.now().strftime('%Y-%m-%d %I:%M %p')}\n"
        f"RECENT:\n{hist}\n"
    )
    pl = {"contents": [{"parts": [{"text": sys_p + "\nAadi: " + text}]}]}
    hd = {"x-goog-api-key": API_KEY, "Content-Type": "application/json"}
    for m in MODELS:
        try:
            r = requests.post(f"{URL_G}/models/{m}:generateContent", headers=hd, json=pl, timeout=20)
            if r.status_code == 200:
                pts = r.json()["candidates"][0]["content"]["parts"]
                tx = "".join(p.get("text", "") for p in pts).strip()
                if tx:
                    return tx
        except Exception:
            pass
    return "API busy hai bhai, thodi der mein try karo."

def _parse_and_queue(reply):
    queued, clean = [], []
    for ln in reply.splitlines():
        s = ln.strip()
        if s.startswith("ACTION_CALL:"):
            tgt = s.split(":", 1)[1].strip()
            if tgt:
                aid = queue_action("call", {"target": tgt})
                queued.append({"id": aid, "kind": "call", "target": tgt})
        elif s.startswith("ACTION_OPEN:"):
            app = s.split(":", 1)[1].strip()
            if app:
                aid = queue_action("open_app", {"name": app})
                queued.append({"id": aid, "kind": "open_app", "name": app})
        else:
            clean.append(ln)
    return "\n".join(clean).strip(), queued

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def _send(self, code, data):
        b = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def _auth(self, qs, body=None):
        tok = (
            qs.get("token", [""])[0]
            or (body or {}).get("token", "")
            or self.headers.get("X-Ultron-Token", "")
        )
        return tok == TOKEN
    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path == "/":
            return self._send(200, {"ok": True, "service": "Ultron Cloud Brain"})
        if u.path == "/api/bridge/poll":
            if not self._auth(qs):
                return self._send(403, {"error": "bad token"})
            c = _con()
            rows = c.execute(
                "SELECT id, kind, payload FROM actions WHERE status='pending' ORDER BY id ASC LIMIT 5"
            ).fetchall()
            out = []
            for aid, kind, pl in rows:
                c.execute("UPDATE actions SET status='sent' WHERE id=?", (aid,))
                out.append({"id": aid, "kind": kind, "payload": json.loads(pl)})
            c.commit()
            c.close()
            return self._send(200, {"ok": True, "actions": out})
        return self._send(404, {"error": "not found"})
    def do_POST(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        ln = int(self.headers.get("Content-Length", 0))
        d = json.loads(self.rfile.read(ln) or b"{}")
        if not self._auth(qs, d):
            return self._send(403, {"error": "bad token"})
        if u.path == "/api/chat":
            tx = str(d.get("text", "")).strip()
            if not tx:
                return self._send(400, {"error": "empty text"})
            raw = _ask_gemini(tx)
            reply, queued = _parse_and_queue(raw)
            c = _con()
            c.execute("INSERT INTO mem(ts, role, msg) VALUES(?,?,?)", (time.time(), "Aadi", tx))
            c.execute("INSERT INTO mem(ts, role, msg) VALUES(?,?,?)", (time.time(), "Ultron", reply))
            c.commit()
            c.close()
            return self._send(200, {"ok": True, "reply": reply, "queued_for_oppo": queued})
        if u.path == "/api/bridge/ack":
            aid = int(d.get("id", 0))
            res = json.dumps(d.get("result", {}), ensure_ascii=False)
            c = _con()
            c.execute("UPDATE actions SET status='done', result=? WHERE id=?", (res, aid))
            c.commit()
            c.close()
            return self._send(200, {"ok": True, "id": aid})
        if u.path == "/api/action/push":
            aid = queue_action(d.get("kind", "open_app"), d.get("payload", {}))
            return self._send(200, {"ok": True, "id": aid})
        return self._send(404, {"error": "not found"})

if __name__ == "__main__":
    print(f"[Ultron Cloud] running on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
