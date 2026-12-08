#!/usr/bin/env python3
"""Screen stream + input bridge: browser -> macOS runner -> iPhone Simulator."""
import os, re, subprocess, threading, time, urllib.parse, json, struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = "/tmp/dsh-live"
STATE = {"png": b"", "scale": float(os.environ.get("CAPTURE_SCALE", "0.5")),
         "raw_w": 0, "raw_h": 0, "pt_w": 0, "pt_h": 0, "ts": 0.0}
LOCK = threading.Lock()


def sh(cmd, timeout=20):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", "timeout")


def png_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", head[16:24])
    except Exception:
        pass
    return (0, 0)


def desktop_points():
    r = sh("""osascript -e 'tell application "Finder" to get bounds of window of desktop'""")
    m = re.findall(r"\d+", r.stdout)
    if len(m) >= 4:
        return int(m[2]), int(m[3])
    return (0, 0)


def capture_loop():
    os.makedirs(TMP, exist_ok=True)
    raw, scaled = TMP + "/raw.png", TMP + "/scaled.png"
    pt_w, pt_h = desktop_points()
    with LOCK:
        STATE["pt_w"], STATE["pt_h"] = pt_w, pt_h
    while True:
        t0 = time.time()
        sh("screencapture -x -C " + raw, timeout=15)
        if not os.path.exists(raw):
            time.sleep(1.0)
            continue
        rw, rh = png_size(raw)
        with LOCK:
            sc = STATE["scale"]
        target = max(480, int((rw or 2560) * sc))
        sh("sips -Z %d %s --out %s >/dev/null 2>&1" % (target, raw, scaled), timeout=15)
        use = scaled if os.path.exists(scaled) and os.path.getsize(scaled) > 800 else raw
        try:
            with open(use, "rb") as f:
                data = f.read()
        except Exception:
            time.sleep(1.0)
            continue
        sw, shh = png_size(use)
        with LOCK:
            STATE.update(png=data, raw_w=rw, raw_h=rh, ts=time.time(),
                         scaled_w=sw, scaled_h=shh)
        dt = time.time() - t0
        time.sleep(max(0.1, 0.75 - dt))


def to_points(nx, ny):
    """Viewer coords (in scaled PNG pixels) -> macOS logical screen points."""
    with LOCK:
        sw = STATE.get("scaled_w") or STATE["raw_w"] or 1
        shh = STATE.get("scaled_h") or STATE["raw_h"] or 1
        rw, rh = STATE["raw_w"] or sw, STATE["raw_h"] or shh
        pw, ph = STATE["pt_w"] or rw, STATE["pt_h"] or rh
    fx = (nx / sw) * rw
    fy = (ny / shh) * rh
    return round(fx * pw / rw), round(fy * ph / rh)


PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<title>Remote iPhone Simulator</title>
<style>
*{box-sizing:border-box}html,body{margin:0;height:100%;background:#0b0b0d;color:#eee;
font-family:-apple-system,system-ui,"Segoe UI",sans-serif;overflow:hidden}
#wrap{position:absolute;inset:0 0 56px 0;display:flex;align-items:center;justify-content:center}
#screen{max-width:100%;max-height:100%;display:block;cursor:crosshair;touch-action:none;
user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
#bar{position:fixed;left:0;right:0;bottom:0;height:56px;padding:6px 8px;background:rgba(18,18,22,.96);
display:flex;gap:6px;align-items:center;flex-wrap:nowrap;overflow-x:auto;font-size:12px}
#bar input{flex:1;min-width:90px;padding:7px 9px;border-radius:8px;border:1px solid #333;
background:#15151a;color:#eee;font-size:13px}
button{padding:7px 10px;border-radius:8px;border:1px solid #2e2e35;background:#1b1b20;color:#eee;
font-size:12px;white-space:nowrap}
button:active{background:#2f2f38}
#status{position:fixed;top:6px;left:8px;font-size:11px;color:#6d6d78;text-shadow:0 0 4px #000}
</style></head><body>
<div id="wrap"><img id="screen" alt="screen"></div>
<div id="status">connecting…</div>
<div id="bar">
  <button onclick="k('cmd+shift+h')">Home</button>
  <button onclick="k('cmd+shift+h');setTimeout(function(){k('cmd+shift+h')},120)">App Switcher</button>
  <button onclick="k('cmd+shift+m')">Side</button>
  <button onclick="k('cmd+left')">Rot L</button>
  <button onclick="k('cmd+right')">Rot R</button>
  <input id="txt" placeholder="输入文字，回车注入" onkeydown="if(event.key==='Enter'){sendText()}">
  <button onclick="sendText()">发送</button>
</div>
<script>
var img=document.getElementById('screen'), st=document.getElementById('status');
var baseW=1,baseH=1;
function tick(){
  var im=new Image();
  im.onload=function(){ img.src=im.src; };
  im.onerror=function(){ st.textContent='capture offline'; };
  im.src='/shot.png?t='+Date.now();
}
img.addEventListener('load',function(){ baseW=img.naturalWidth; baseH=img.naturalHeight; });
function pos(ev){
  var r=img.getBoundingClientRect(), t=ev.touches?ev.touches[0]:ev;
  if(!baseW||!r.width) return {x:0,y:0};
  return {x:Math.round((t.clientX-r.left)*baseW/r.width),
          y:Math.round((t.clientY-r.top)*baseH/r.height)};
}
var down=null;
function onDown(e){ e.preventDefault(); down=pos(e); }
function onUp(e){
  e.preventDefault(); if(!down) return;
  var p=pos(e), dx=p.x-down.x, dy=p.y-down.y;
  if(Math.sqrt(dx*dx+dy*dy)>14){
    fetch('/swipe?x1='+down.x+'&y1='+down.y+'&x2='+p.x+'&y2='+p.y);
  } else { fetch('/click?x='+p.x+'&y='+p.y); }
  down=null;
}
img.addEventListener('mousedown',onDown);
img.addEventListener('mouseup',onUp);
img.addEventListener('touchstart',onDown,{passive:false});
img.addEventListener('touchend',onUp,{passive:false});
function k(c){ fetch('/key?combo='+encodeURIComponent(c)); }
function sendText(){
  var el=document.getElementById('txt'); if(!el.value) return;
  fetch('/type?text='+encodeURIComponent(el.value)); el.value='';
}
setInterval(function(){
  fetch('/status').then(function(r){return r.json()}).then(function(d){
    st.textContent=d.w+'x'+d.h+' · '+d.age+'ms · '+d.fps+'fps · s'+d.scale;
  }).catch(function(){ st.textContent='offline'; });
},1500);
tick(); setInterval(tick,650);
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
        self.wfile.write(body)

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
                return self._send(503, b"no frame yet")
            return self._send(200, data, "image/png")
        if p == "/status":
            with LOCK:
                ts = STATE["ts"]
            w = STATE.get("scaled_w") or 0
            h = STATE.get("scaled_h") or 0
            age = int((time.time() - ts) * 1000) if ts else -1
            return self._send(200, json.dumps({"w": w, "h": h, "age": age,
                                               "scale": STATE["scale"], "fps": 1.3,
                                               "raw": [STATE["raw_w"], STATE["raw_h"]],
                                               "points": [STATE["pt_w"], STATE["pt_h"]]}),
                              "application/json")
        if p in ("/click", "/tap"):
            x, y = to_points(float(q.get("x", 0)), float(q.get("y", 0)))
            sh("cliclick c:%d,%d" % (x, y), timeout=10)
            return self._send(200, "ok %d,%d" % (x, y))
        if p == "/swipe":
            x1, y1 = to_points(float(q.get("x1", 0)), float(q.get("y1", 0)))
            x2, y2 = to_points(float(q.get("x2", 0)), float(q.get("y2", 0)))
            dur = q.get("dur", "0.22")
            sh("cliclick dd:%d,%d w:200 dm:%d,%d w:200 du:%d,%d" % (x1, y1, x2, y2, x2, y2), timeout=15)
            return self._send(200, "ok")
        if p == "/type":
            t = q.get("text", "").replace('"', '\\"')
            sh('cliclick t:"%s"' % t, timeout=20)
            return self._send(200, "ok")
        if p == "/key":
            parts = [x.strip() for x in q.get("combo", "").split("+") if x.strip()]
            mods = [m for m in parts if m in ("cmd", "ctrl", "alt", "shift")]
            keys = [m for m in parts if m not in ("cmd", "ctrl", "alt", "shift")]
            cmd = " ".join(["cliclick"] + ["kd:" + m for m in mods] +
                           ["kp:" + k for k in keys] +
                           ["w:80"] + ["ku:" + m for m in reversed(mods)])
            sh(cmd, timeout=15)
            return self._send(200, "ok")
        if p == "/resize":
            try:
                sc = max(0.2, min(1.0, float(q.get("scale", 0.5))))
            except ValueError:
                sc = 0.5
            with LOCK:
                STATE["scale"] = sc
            return self._send(200, "scale %s" % sc)
        if p == "/info":
            return self._send(200, json.dumps({"state": {k: v for k, v in STATE.items() if k != "png"}}),
                              "application/json")
        return self._send(404, "not found")


if __name__ == "__main__":
    threading.Thread(target=capture_loop, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", 6080), H).serve_forever()
