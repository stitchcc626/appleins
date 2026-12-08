#!/usr/bin/env python3
"""Remote iPhone Simulator bridge.

Two capture/input backends, auto-detected:
  device : xcrun simctl io screenshot  +  idb ui tap/text/swipe   (no TCC needed)
  desktop: screencapture -x            +  cliclick                (needs Accessibility)
"""
import json, os, re, struct, subprocess, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = "/tmp/dsh-live"
pixels = {"w": 0, "h": 0}
STATE = {"png": b"", "ts": 0.0, "scale": float(os.environ.get("CAPTURE_SCALE", "0.5")),
         "mode": "device", "pt": [0, 0], "vw": 0, "vh": 0, "err": "", "frames": 0}
LOCK = threading.Lock()


def sh(cmd, timeout=25):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", "timeout")


def which(binary):
    return sh("command -v " + binary).stdout.strip()


UDID = ""
IDB = ""
CLICLICK = ""
CF = ""


def booted_udid():
    r = sh("xcrun simctl list devices booted -j")
    try:
        data = json.loads(r.stdout)
    except Exception:
        return ""
    for runtime, devs in (data.get("devices") or {}).items():
        for d in devs:
            if d.get("state") == "Booted":
                return d.get("udid", "")
    return ""


def png_size(data):
    if len(data) > 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    return (0, 0)


def device_screen_points():
    """Screen size in device points, via idb describe-all root element."""
    if not IDB or not UDID:
        return (0, 0)
    r = sh(IDB + " ui describe-all --udid " + UDID, timeout=20)
    try:
        arr = json.loads(r.stdout)
    except Exception:
        return (0, 0)
    for el in arr:
        f = el.get("frame") or {}
        if f.get("width") and f.get("height") and el.get("AXLabel") is None and el.get("type") == "Application":
            return (round(f["width"]), round(f["height"]))
    for el in arr:
        f = el.get("frame") or {}
        if f.get("width") and f.get("height"):
            return (round(f["width"]), round(f["height"]))
    return (0, 0)


def scaled_target(w):
    """Pick a display width so the page stays light, cap 1400px."""
    return min(1400, max(480, int(w * STATE["scale"])))


def capture_device(raw, out):
    r = sh("xcrun simctl io " + UDID + " screenshot --type=png " + raw, timeout=25)
    if r.returncode != 0 or not os.path.exists(raw):
        raise RuntimeError("simctl screenshot: " + (r.stderr or r.stdout).strip()[:200])
    return raw


def capture_desktop(raw, out):
    sh("screencapture -x -C " + raw, timeout=20)
    if not os.path.exists(raw):
        raise RuntimeError("screencapture produced nothing")
    return raw


def capture_loop():
    os.makedirs(TMP, exist_ok=True)
    raw, out = TMP + "/raw.png", TMP + "/view.png"
    last_err = ""
    while True:
        t0 = time.time()
        try:
            with LOCK:
                mode = STATE["mode"]
            src = capture_device(raw, out) if mode == "device" else capture_desktop(raw, out)
            rw, rh = png_size(open(src, "rb").read(24))
            tw = scaled_target(rw or 800)
            sh("sips -Z %d %s --out %s >/dev/null 2>&1" % (tw, src, out), timeout=15)
            use = out if os.path.exists(out) and os.path.getsize(out) > 500 else src
            data = open(use, "rb").read()
            vw, vh = png_size(data)
            with LOCK:
                STATE.update(png=data, ts=time.time(), vw=vw, vh=vh, err="",
                             frames=STATE["frames"] + 1)
                pixels["w"], pixels["h"] = rw, rh
            if not STATE["pt"][0]:
                pw, ph = device_screen_points()
                if pw:
                    with LOCK:
                        STATE["pt"] = [pw, ph]
        except Exception as e:
            msg = str(e)[:180]
            if msg != last_err:
                last_err = msg
                with LOCK:
                    STATE["err"] = msg
            time.sleep(1.0)
        dt = time.time() - t0
        time.sleep(max(0.05, 0.6 - dt))


def map_to_device(nx, ny):
    """Viewer pixel coords -> device points."""
    with LOCK:
        vw, vh = STATE["vw"] or 1, STATE["vh"] or 1
        pw, ph = STATE["pt"]
    if not pw:
        scale = pixels["w"] / vw if vw else 1.0
        pw, ph = round(pixels["w"] / 3), round(pixels["h"] / 3)
    return round(nx * pw / vw), round(ny * ph / vh)


def map_to_desktop(nx, ny):
    with LOCK:
        vw, vh = STATE["vw"] or 1, STATE["vh"] or 1
    return round(nx * (pixels["w"] or vw) / vw), round(ny * (pixels["h"] or vh) / vh)


PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,user-scalable=no">
<title>Remote iPhone Simulator</title>
<style>
*{box-sizing:border-box}html,body{margin:0;height:100%;background:#08080a;color:#eee;
font-family:-apple-system,system-ui,"Segoe UI",sans-serif;overflow:hidden}
#wrap{position:absolute;left:0;right:0;top:0;bottom:60px;display:flex;align-items:center;justify-content:center}
#screen{max-width:100%;max-height:100%;display:block;touch-action:none;user-select:none;
-webkit-user-select:none;-webkit-touch-callout:none;border-radius:6px}
#bar{position:fixed;left:0;right:0;bottom:0;min-height:60px;padding:7px 8px;display:flex;gap:6px;
align-items:center;background:#131317;border-top:1px solid #222;overflow-x:auto;font-size:12px}
#bar input{flex:1;min-width:80px;padding:8px 10px;border-radius:9px;border:1px solid #333;
background:#0e0e12;color:#eee;font-size:14px}
button{padding:8px 11px;border-radius:9px;border:1px solid #2c2c34;background:#1b1b21;color:#e9e9ef;
font-size:12px;white-space:nowrap}
button:active{background:#33333d}
#status{position:fixed;top:6px;left:8px;font-size:11px;color:#6a6a76;text-shadow:0 0 6px #000;z-index:9}
</style></head><body>
<div id="wrap"><img id="screen" alt="screen"></div>
<div id="status">connecting…</div>
<div id="bar">
  <button onclick="k('home')">Home</button>
  <button onclick="k('switcher')">任务切换</button>
  <button onclick="k('lock')">锁屏</button>
  <button onclick="k('rotate')">旋转</button>
  <input id="txt" placeholder="输入文字，回车发送" onkeydown="if(event.key==='Enter'){sendText()}">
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
  if(Math.sqrt(dx*dx+dy*dy)>12){
    fetch('/swipe?x1='+down.x+'&y1='+down.y+'&x2='+p.x+'&y2='+p.y);
  } else { fetch('/tap?x='+p.x+'&y='+p.y); }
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
    st.textContent=d.mode+' '+d.w+'x'+d.h+' pt'+d.pt+' '+d.age+'ms '+(d.err?('ERR '+d.err):'');
  }).catch(function(){ st.textContent='offline'; });
},1500);
tick(); setInterval(tick,550);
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
                return self._send(503, b"no frame yet")
            return self._send(200, data, "image/png")
        if p == "/status":
            with LOCK:
                ts, err, mode = STATE["ts"], STATE["err"], STATE["mode"]
                vw, vh = STATE["vw"], STATE["vh"]
                pt = list(STATE["pt"])
            age = int((time.time() - ts) * 1000) if ts else -1
            return self._send(200, json.dumps({"w": vw, "h": vh, "age": age, "mode": mode,
                                               "pt": pt, "err": err,
                                               "idb": bool(IDB), "cliclick": bool(CLICLICK)}),
                              "application/json")
        if p in ("/tap", "/click"):
            nx, ny = float(q.get("x", 0)), float(q.get("y", 0))
            with LOCK:
                mode = STATE["mode"]
            if mode == "device" and IDB and UDID:
                tx, ty = map_to_device(nx, ny)
                r = sh(IDB + " ui tap %d %d --udid %s" % (tx, ty, UDID), timeout=25)
                return self._send(200, "idb tap %d,%d rc%d %s" % (tx, ty, r.returncode, (r.stderr or "").strip()[:120]))
            dx, dy = map_to_desktop(nx, ny)
            sh((CLICLICK or "cliclick") + " c:%d,%d" % (dx, dy), timeout=15)
            return self._send(200, "cliclick %d,%d" % (dx, dy))
        if p == "/swipe":
            nx1, ny1 = float(q.get("x1", 0)), float(q.get("y1", 0))
            nx2, ny2 = float(q.get("x2", 0)), float(q.get("y2", 0))
            with LOCK:
                mode = STATE["mode"]
            if mode == "device" and IDB and UDID:
                ax, ay = map_to_device(nx1, ny1)
                bx, by = map_to_device(nx2, ny2)
                r = sh(IDB + " ui swipe %d %d %d %d --duration 0.22 --udid %s" % (ax, ay, bx, by, UDID), timeout=25)
                return self._send(200, "idb swipe rc%d" % r.returncode)
            ax, ay = map_to_desktop(nx1, ny1)
            bx, by = map_to_desktop(nx2, ny2)
            sh((CLICLICK or "cliclick") + " dd:%d,%d w:120 dm:%d,%d w:120 du:%d,%d" % (ax, ay, bx, by, bx, by), timeout=15)
            return self._send(200, "cliclick swipe")
        if p == "/type":
            t = q.get("text", "")
            with LOCK:
                mode = STATE["mode"]
            if mode == "device" and IDB and UDID:
                r = sh(IDB + ' ui text --udid %s %s' % (UDID, json.dumps(t)), timeout=30)
                return self._send(200, "idb rc%d %s" % (r.returncode, (r.stderr or "").strip()[:120]))
            sh('cliclick t:"%s"' % t.replace('"', '\\"'), timeout=20)
            return self._send(200, "cliclick typed")
        if p == "/key":
            combo = q.get("combo", "")
            with LOCK:
                mode = STATE["mode"]
            if mode == "device" and IDB and UDID:
                if combo == "home":
                    sh("xcrun simctl launch " + UDID + " com.apple.springboard", timeout=20)
                    sh("xcrun simctl ui " + UDID + " appearance light", timeout=20)
                    subprocess.run("xcrun simctl terminate %s com.stitchcc626.appleins" % UDID, shell=True, capture_output=True)
                    return self._send(200, "home")
                if combo == "lock":
                    subprocess.run("xcrun simctl notify_post %s com.apple.springboard.lockbutton" % UDID, shell=True, capture_output=True)
                    return self._send(200, "lock")
                if combo == "rotate":
                    return self._send(200, "rotate unsupported")
                return self._send(200, "unsupported")
            parts = [x.strip() for x in combo.split("+") if x.strip()]
            mods = [m for m in parts if m in ("cmd", "ctrl", "alt", "shift")]
            keys = [m for m in parts if m not in ("cmd", "ctrl", "alt", "shift")]
            cmd = " ".join(["cliclick"] + ["kd:" + m for m in mods] + ["kp:" + k for k in keys] + ["w:80"] + ["ku:" + m for m in reversed(mods)])
            sh(cmd, timeout=15)
            return self._send(200, "cliclick key")
        if p == "/mode":
            m = q.get("set", "")
            if m in ("device", "desktop"):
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
            info = {
                "udid": UDID, "idb": IDB, "cliclick": CLICLICK, "mode": STATE["mode"],
                "pixels": [pixels["w"], pixels["h"]], "points": STATE["pt"],
                "err": STATE["err"], "frames": STATE["frames"],
                "booted": sh("xcrun simctl list devices booted").stdout.strip()[:400],
            }
            return self._send(200, json.dumps(info, indent=1), "application/json")
        return self._send(404, "not found")


if __name__ == "__main__":
    os.makedirs(TMP, exist_ok=True)
    CLICLICK = which("cliclick")
    IDB = which("idb")
    UDID = booted_udid()
    if not UDID or not IDB:
        STATE["mode"] = "desktop"
    threading.Thread(target=capture_loop, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", 6080), H).serve_forever()
