#!/usr/bin/env python3
"""Browser bridge to the iPhone Simulator on a macOS CI runner.

Crops capture to the Simulator window so the browser sees a clean device
screen and every click maps 1:1 into that window.
"""
import json, os, struct, subprocess, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = "/tmp/dsh-live"
STATE = {"png": b"", "ts": 0.0, "scale": float(os.environ.get("CAPTURE_SCALE", "0.5")),
         "mode": "window", "crop": [0, 0, 0, 0], "pt": [0, 0], "vw": 0, "vh": 0,
         "err": "", "frames": 0, "win": "", "last": ""}
LOCK = threading.Lock()
OSA = threading.Lock()
CLICLICK = ""


def sh(cmd, timeout=25):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", "timeout")


def png_size(data):
    if len(data) > 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    return (0, 0)


def window_bounds():
    script = ('tell application "System Events" to tell process "Simulator" to '
              'get {position, size} of window 1')
    r = sh("osascript -e '" + script.replace("'", "'\\''") + "'", timeout=15)
    txt = r.stdout.strip()
    if not txt:
        return None
    nums = []
    for part in txt.replace("{", " ").replace("}", " ").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            nums.append(int(part))
    if len(nums) < 4:
        return None
    return (nums[0], nums[1], nums[2], nums[3])


def capture_window(raw):
    b = window_bounds()
    if not b:
        return None
    x, y, w, h = b
    if w < 80 or h < 80:
        return None
    sh("screencapture -x -o -R%d,%d,%d,%d %s" % (x, y, w, h, raw), timeout=25)
    if not os.path.exists(raw) or os.path.getsize(raw) < 500:
        return None
    with LOCK:
        STATE["crop"] = [x, y, w, h]
        STATE["win"] = "%dx%d @ %d,%d" % (w, h, x, y)
    return raw


def capture_full(raw):
    sh("screencapture -x -C " + raw, timeout=20)
    if not os.path.exists(raw):
        return None
    with LOCK:
        w, h = png_size(open(raw, "rb").read(24))
        STATE["crop"] = [0, 0, w, h]
        STATE["win"] = "full %dx%d" % (w, h)
    return raw


def capture_loop():
    os.makedirs(TMP, exist_ok=True)
    raw, out = TMP + "/raw.png", TMP + "/view.png"
    last = ""
    while True:
        t0 = time.time()
        try:
            with LOCK:
                mode = STATE["mode"]
            src = capture_window(raw) if mode == "window" else capture_full(raw)
            if not src:
                raise RuntimeError("window not found (Simulator closed?)")
            rw, rh = png_size(open(src, "rb").read(24))
            with LOCK:
                sc = STATE["scale"]
            tw = min(1400, max(430, int((rw or 800) * sc)))
            sh("sips -Z %d %s --out %s >/dev/null 2>&1" % (tw, src, out), timeout=15)
            use = out if os.path.exists(out) and os.path.getsize(out) > 400 else src
            blob = open(use, "rb").read()
            vw, vh = png_size(blob)
            with LOCK:
                STATE.update(png=blob, ts=time.time(), vw=vw, vh=vh, err="",
                             frames=STATE["frames"] + 1)
            last = ""
        except Exception as e:
            msg = str(e)[:160]
            if msg != last:
                last = msg
                with LOCK:
                    STATE["err"] = msg
            time.sleep(1.0)
        time.sleep(max(0.05, 0.55 - (time.time() - t0)))


def activate_sim():
    sh('osascript -e \'tell application "Simulator" to activate\'', timeout=10)
    time.sleep(0.3)


MODS = {"cmd": "command down", "ctrl": "control down",
        "alt": "option down", "shift": "shift down"}


def osa_key(combo):
    """Key combo via System Events; raw cliclick key codes are unreliable here."""
    parts = [x.strip().lower() for x in combo.split("+") if x.strip()]
    if not parts:
        return False
    if parts == ["home"]:
        parts = ["cmd", "shift", "h"]
    elif parts == ["switcher"]:
        parts = ["cmd", "shift", "h", "cmd", "shift", "h"]
    mods = [m for m in parts if m in MODS]
    keys = [m for m in parts if m not in MODS]
    if len(keys) != 1:
        return False
    key = keys[0]
    if key in ("left", "right", "up", "down"):
        act = "key code %d" % {"left": 123, "right": 124, "up": 126, "down": 125}[key]
    else:
        act = 'keystroke "%s"' % key
    using = ""
    if mods:
        using = " using {%s}" % ", ".join(MODS[m] for m in mods)
    script = 'tell application "System Events" to ' + act + using
    with OSA:
        r = sh("osascript -e '" + script.replace("'", "'\\''") + "'", timeout=15)
    return r.returncode == 0 and "error" not in (r.stderr or "").lower()


def osa_type(text):
    if not text:
        return False
    esc = text.replace("\\", "\\\\").replace('"', '\\"')
    script = 'tell application "System Events" to keystroke "%s"' % esc
    with OSA:
        r = sh("osascript -e '" + script.replace("'", "'\\''") + "'", timeout=25)
    return r.returncode == 0 and "error" not in (r.stderr or "").lower()


def drag_steps(ax, ay, bx, by, steps=14, hold=26):
    parts = [CLICLICK or "cliclick", "dd:%d,%d" % (ax, ay)]
    for i in range(1, steps + 1):
        parts.append("dm:%d,%d" % (ax + (bx - ax) * i // steps, ay + (by - ay) * i // steps))
        parts.append("w:%d" % hold)
    parts.append("du:%d,%d" % (bx, by))
    sh(" ".join(parts), timeout=25)


def to_screen(nx, ny):
    with LOCK:
        vw, vh = STATE["vw"] or 1, STATE["vh"] or 1
        x, y, w, h = STATE["crop"]
    return x + round(float(nx) * w / vw), y + round(float(ny) * h / vh)


PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no,viewport-fit=cover">
<title>Remote iPhone Simulator</title>
<style>
*{box-sizing:border-box}html,body{margin:0;height:100%;background:#060608;color:#eee;
font-family:-apple-system,system-ui,"Segoe UI",sans-serif;overflow:hidden;overscroll-behavior:none}
#wrap{position:absolute;left:0;right:0;top:0;bottom:62px;display:flex;align-items:center;justify-content:center}
#screen{max-width:100%;max-height:100%;display:block;touch-action:none;user-select:none;
-webkit-user-select:none;-webkit-touch-callout:none;background:#000;border-radius:6px}
#bar{position:fixed;left:0;right:0;bottom:0;min-height:62px;padding:7px 8px;display:flex;gap:6px;
align-items:center;background:#111115;border-top:1px solid #232329;overflow-x:auto;font-size:12px}
#bar input{flex:1;min-width:64px;padding:9px 10px;border-radius:9px;border:1px solid #34343c;
background:#0b0b0f;color:#eee;font-size:15px}
button{padding:9px 11px;border-radius:9px;border:1px solid #2d2d35;background:#1a1a20;color:#e8e8ef;
font-size:12px;white-space:nowrap}
button:active{background:#3a3a46}
#status{position:fixed;top:5px;left:8px;font-size:10px;color:#6a6a76;z-index:9;text-shadow:0 0 6px #000}
</style></head><body>
<div id="wrap"><img id="screen" alt="screen"></div>
<div id="status">connecting...</div>
<div id="bar">
  <button onclick="k('home')">主屏</button>
  <button onclick="k('cmd+shift+h')">后台</button>
  <button onclick="k('cmd+shift+m')">侧键</button>
  <button onclick="k('cmd+left')">&#10226;</button>
  <button onclick="k('cmd+right')">&#10227;</button>
  <input id="txt" placeholder="输入文字，回车发送" onkeydown="if(event.key==='Enter'){sendText()}">
  <button onclick="sendText()">发送</button>
</div>
<script>
var img=document.getElementById('screen'), st=document.getElementById('status');
var bW=1,bH=1;
function tick(){
  var im=new Image();
  im.onload=function(){ img.src=im.src; };
  im.onerror=function(){ st.textContent='capture offline'; };
  im.src='/shot.png?t='+Date.now();
}
img.addEventListener('load',function(){ bW=img.naturalWidth||bW; bH=img.naturalHeight||bH; });
function pos(ev){
  var r=img.getBoundingClientRect(), t=ev.touches?ev.touches[0]:ev;
  if(!bW||!r.width) return {x:0,y:0};
  return {x:Math.round((t.clientX-r.left)*bW/r.width),
          y:Math.round((t.clientY-r.top)*bH/r.height)};
}
var d=null;
function onDown(e){ e.preventDefault(); d=pos(e); }
function onUp(e){
  e.preventDefault(); if(!d) return;
  var p=pos(e), dx=p.x-d.x, dy=p.y-d.y;
  if(Math.sqrt(dx*dx+dy*dy)>12){
    fetch('/swipe?x1='+d.x+'&y1='+d.y+'&x2='+p.x+'&y2='+p.y);
  } else { fetch('/tap?x='+p.x+'&y='+p.y); }
  d=null;
}
img.addEventListener('mousedown',onDown); img.addEventListener('mouseup',onUp);
img.addEventListener('touchstart',onDown,{passive:false});
img.addEventListener('touchend',onUp,{passive:false});
function k(c){ fetch('/key?combo='+encodeURIComponent(c)); }
function sendText(){
  var el=document.getElementById('txt'); if(!el.value) return;
  fetch('/type?text='+encodeURIComponent(el.value)); el.value='';
}
setInterval(function(){
  fetch('/status').then(function(r){return r.json()}).then(function(s){
    st.textContent=s.mode+' '+s.w+'x'+s.h+' '+s.age+'ms '+(s.last?s.last+' ':'')+(s.err?('ERR '+s.err):'');
  }).catch(function(){ st.textContent='offline'; });
},1500);
tick(); setInterval(tick,500);
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/plain; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        p = u.path
        if p == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if p == "/shot.png":
            with LOCK:
                data = STATE["png"]
            if not data:
                return self._send(503, b"warming up")
            return self._send(200, data, "image/png")
        if p == "/status":
            with LOCK:
                out = {"w": STATE["vw"], "h": STATE["vh"], "mode": STATE["mode"],
                       "age": int((time.time() - STATE["ts"]) * 1000) if STATE["ts"] else -1,
                       "win": STATE["win"], "err": STATE["err"], "frames": STATE["frames"],
                       "crop": STATE["crop"], "last": STATE["last"]}
            return self._send(200, json.dumps(out), "application/json")
        if p in ("/tap", "/click"):
            x, y = to_screen(q.get("x", 0), q.get("y", 0))
            sh((CLICLICK or "cliclick") + " c:%d,%d" % (x, y), timeout=15)
            with LOCK:
                STATE["last"] = "tap %d,%d" % (x, y)
            return self._send(200, json.dumps({"tap": [x, y]}))
        if p == "/swipe":
            ax, ay = to_screen(q.get("x1", 0), q.get("y1", 0))
            bx, by = to_screen(q.get("x2", 0), q.get("y2", 0))
            drag_steps(ax, ay, bx, by)
            with LOCK:
                STATE["last"] = "swipe %d,%d>%d,%d" % (ax, ay, bx, by)
            return self._send(200, json.dumps({"swipe": [ax, ay, bx, by]}))
        if p == "/type":
            t = q.get("text", "")
            activate_sim()
            ok = osa_type(t)
            if not ok:
                sh((CLICLICK or "cliclick") + ' t:"' + t.replace('"', '\\"') + '"', timeout=25)
                ok = True
            with LOCK:
                STATE["last"] = "type %s" % t[:20]
            return self._send(200, json.dumps({"typed": t, "ok": ok}))
        if p == "/key":
            combo = q.get("combo", "")
            activate_sim()
            ok = osa_key(combo)
            with LOCK:
                STATE["last"] = "key %s %s" % (combo, "ok" if ok else "fail")
            return self._send(200, json.dumps({"key": combo, "ok": ok}))
        if p == "/activate":
            activate_sim()
            return self._send(200, "activated")
        if p == "/mode":
            m = q.get("set", "")
            if m in ("window", "full"):
                with LOCK:
                    STATE["mode"] = m
            with LOCK:
                return self._send(200, json.dumps({"mode": STATE["mode"]}))
        if p == "/resize":
            try:
                sc = max(0.2, min(1.0, float(q.get("scale", 0.5))))
            except ValueError:
                sc = 0.5
            with LOCK:
                STATE["scale"] = sc
            return self._send(200, "scale %s" % sc)
        if p == "/diag":
            info = {"cliclick": CLICLICK, "mode": STATE["mode"], "crop": STATE["crop"],
                    "win": STATE["win"], "frames": STATE["frames"], "err": STATE["err"],
                    "last": STATE["last"], "bounds": window_bounds()}
            return self._send(200, json.dumps(info, indent=1), "application/json")
        return self._send(404, "not found")


if __name__ == "__main__":
    os.makedirs(TMP, exist_ok=True)
    CLICLICK = sh("command -v cliclick").stdout.strip()
    threading.Thread(target=capture_loop, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", 6080), H).serve_forever()
