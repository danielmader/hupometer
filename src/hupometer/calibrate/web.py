"""Weboberfläche der Kalibrierung: Kamerabild, Eingabeknöpfe, Abspieler, Bericht.

Am PC mit Tasten (``labels.KEYS``: linke Hand Richtung 0, rechte Hand
Richtung 1; Rücktaste nimmt die letzte Eingabe zurück), am Handy mit großen
Knöpfen.
Nach der Aufnahme spielt die Seite die gepufferten Bilder ab; Eingaben
gelten dann zur Videozeit, die Rücktaste löscht die nächstgelegene.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

import numpy as np

from ..tools.preview_server import FrameStore, encode_jpeg, host_allowed, own_names, read_post, stream_mjpeg
from ..video.detector import Detection
from ..video.geometry import in_view, to_pixels
from ..video.overlay import draw_overlay
from ..video.pipeline import VideoPipeline
from .labels import KEYS, KIND_NAMES, Label
from .session import CalibrationSession

log = logging.getLogger(__name__)


def direction_arrows(line: list[list[float]]) -> list[str]:
    """Pfeil je Zählrichtung (0, 1) in Bildrichtung, passend zur Einblendung."""
    a, b = to_pixels(line, 1, 1)
    d = b - a
    normal = np.array([d[1], -d[0]])  # Richtung 0 läuft entlang +normal
    if abs(normal[0]) >= abs(normal[1]):
        first = "→" if normal[0] > 0 else "←"
    else:
        first = "↓" if normal[1] > 0 else "↑"
    opposite = {"→": "←", "←": "→", "↓": "↑", "↑": "↓"}
    return [first, opposite[first]]


class CalibrationWeb:
    def __init__(self, session: CalibrationSession, host: str, port: int):
        self.session = session
        self.store = FrameStore()
        #: verbundene Browser; ohne Zuschauer wird kein Vorschaubild erzeugt
        self.viewers = 0
        self._viewers_lock = threading.Lock()
        session.preview = self
        v = session.config.video
        arrows = direction_arrows(v.counting.line)
        self.directions = [f"{arrows[d]} {name}" for d, name in enumerate(v.counting.direction_names)]
        self.page_info: dict[str, Any] = {
            "directions": self.directions,
            "buttons": _buttons(),
            "minutes": session.minutes,
            # Auswertebereich und Zähllinie im (zugeschnittenen) Bild des Abspielers
            "roi": in_view(v).roi.polygon,
            "line": in_view(v).counting.line,
        }
        self.server = ThreadingHTTPServer((host, port), self._handler())
        self.server.daemon_threads = True
        own_names()  # vor der ersten Anfrage, falls die Namensauflösung dauert

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def start(self) -> None:
        threading.Thread(target=self.server.serve_forever, name="http", daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()

    def show(self, image: np.ndarray, detections: list[Detection], pipe: VideoPipeline) -> None:
        if self.viewers > 0:
            self.store.put({"overlay": encode_jpeg(draw_overlay(image, detections, pipe))})

    def clear(self) -> None:
        """Nach der Aufnahme: kein Bild mehr im Speicher halten, Streams beenden."""
        self.store.close()

    def page(self) -> str:
        info = json.dumps(self.page_info, ensure_ascii=False).replace("</", "<\\/")
        return PAGE.replace("__INFO__", info)

    def _stream(self, handler: BaseHTTPRequestHandler) -> None:
        with self._viewers_lock:
            self.viewers += 1
        try:
            stream_mjpeg(handler, self.store, "overlay")
        finally:
            with self._viewers_lock:
                self.viewers -= 1

    def _label_json(self, lb: Label) -> dict[str, Any]:
        return {
            "zeit": self.session.clock(lb.t),
            "richtung": self.directions[lb.direction],
            "typ": KIND_NAMES[lb.kind],
        }

    def status(self) -> dict[str, Any]:
        s = self.session
        review: dict[str, Any] = {}
        with s.lock:  # review() setzt Zustand und Löschzeit unter der Sperre
            labels = list(s.labels)
            live = list(s.live)
            state = s.state
            if state == "review" and s._t0 is not None and s.started is not None and s.delete_at is not None:
                t0 = s._t0
                review = {
                    "duration": round(s.duration, 2),
                    "start_s": s.started.hour * 3600 + s.started.minute * 60 + s.started.second,
                    "delete_at": s.delete_at.strftime("%d.%m. um %H:%M Uhr"),
                    "marks": [
                        [round(lb.t - t0, 2), lb.direction, lb.kind] for lb in sorted(labels, key=lambda lb: lb.t)
                    ],
                }
        result = s.result
        return {
            **review,
            "state": state,
            "elapsed": round(s.elapsed),
            "progress": s.progress,
            "labels": [self._label_json(lb) for lb in reversed(labels[-12:])],
            "human": [sum(lb.direction == d for lb in labels) for d in (0, 1)],
            "counted": [sum(c.direction == d for c in live) for d in (0, 1)],
            "result": None
            if result is None
            else {"text": result.text, "toml": result.toml, "files": [str(p) for p in result.files]},
        }

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        web = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - Name wie in der Basisklasse
                log.debug("HTTP %s", format % args)

            def do_GET(self) -> None:  # noqa: N802
                if not host_allowed(self):
                    return
                path = urlparse(self.path).path
                if path == "/":
                    self._send(HTTPStatus.OK, "text/html; charset=utf-8", web.page().encode())
                elif path == "/stream.mjpg":
                    web._stream(self)
                elif path == "/status":
                    self._json(web.status())
                elif path == "/frame":
                    at = _seconds(parse_qs(urlparse(self.path).query))
                    jpg = None if at is None else web.session.frame_at(at)
                    if jpg is None:
                        self._send(HTTPStatus.NOT_FOUND, "text/plain", b"kein Bild")
                    else:
                        self._send(HTTPStatus.OK, "image/jpeg", jpg)
                else:
                    self._send(HTTPStatus.NOT_FOUND, "text/plain", b"nicht gefunden")

            def do_POST(self) -> None:  # noqa: N802
                if not host_allowed(self):
                    return
                path = urlparse(self.path).path
                body = read_post(self)
                if body is None:
                    return
                try:
                    form = parse_qs(body.decode())
                except UnicodeDecodeError:
                    self._send(HTTPStatus.BAD_REQUEST, "text/plain", b"ungueltige Anfrage")
                    return
                if path == "/key":
                    at = _seconds(form)
                    if "t" in form and at is None:
                        self._send(HTTPStatus.BAD_REQUEST, "text/plain", b"ungueltige Zeit")
                        return
                    label = web.session.add_key(form.get("key", [""])[0], at)
                    self._json({"ok": label is not None, "label": web._label_json(label) if label else None})
                elif path == "/delete":
                    at = _seconds(form)
                    label = None if at is None else web.session.remove_label(at)
                    self._json({"ok": label is not None})
                elif path == "/analyse":
                    ok = web.session.state == "review"
                    if ok:
                        web.session.start_analysis()
                    self._json({"ok": ok})
                elif path == "/undo":
                    label = web.session.undo()
                    self._json({"ok": label is not None})
                elif path == "/finish":
                    web.session.finish()
                    self._json({"ok": True})
                else:
                    self._send(HTTPStatus.NOT_FOUND, "text/plain", b"nicht gefunden")

            def _json(self, data: dict[str, Any]) -> None:
                self._send(HTTPStatus.OK, "application/json", json.dumps(data, ensure_ascii=False).encode())

            def _send(self, status: HTTPStatus, ctype: str, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

        return Handler


def _buttons() -> list[list[Any]]:
    """Ein Knopf je Richtung und Typ, mit allen Tasten dafür, in der
    Reihenfolge von ``KEYS``."""
    found: dict[tuple[int, str], list[str]] = {}
    for key, target in KEYS.items():
        found.setdefault(target, []).append(key)
    return [[keys, d, kind, KIND_NAMES[kind]] for (d, kind), keys in found.items()]


def _seconds(form: dict[str, list[str]]) -> Optional[float]:
    """Videozeit ``t`` aus einer Anfrage; ``None``, wenn sie fehlt oder ungültig ist."""
    try:
        t = float(form["t"][0])
    except (KeyError, IndexError, ValueError):
        return None
    return t if math.isfinite(t) else None


PAGE = r"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>hupometer – Kalibrierung</title>
<style>
 body{font-family:system-ui,sans-serif;margin:12px;background:#111;color:#eee}
 [hidden]{display:none!important}
 h1{font-size:18px;margin:0 0 8px}
 .wrap{display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start}
 #stream,#still{width:min(640px,95vw);border:1px solid #444;display:block}
 .view{position:relative;display:inline-block}
 .view svg{position:absolute;left:1px;top:1px;width:calc(100% - 2px);height:calc(100% - 2px);pointer-events:none}
 .marks{position:relative;height:14px;width:min(640px,95vw);background:#222;margin-top:4px;cursor:pointer}
 .marks span{position:absolute;top:0;width:3px;height:14px}
 #seek{width:min(640px,95vw);margin:4px 0}
 .panel{flex:1;min-width:300px;max-width:560px}
 .grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0}
 .col h2{font-size:15px;margin:4px 0;text-align:center}
 .col button{display:block;width:100%;margin:6px 0;padding:16px 4px;font-size:18px;background:#2b3a4a;color:#fff;
   border:1px solid #567;border-radius:8px;cursor:pointer;touch-action:manipulation}
 .col button kbd{float:left;color:#9cf;font-size:14px}
 button.flash{background:#2a5}
 .bar button{padding:8px 14px;font-size:15px;margin:0 6px 6px 0;border-radius:6px;border:1px solid #666;background:#333;color:#eee}
 .bar button.on,#analyse{background:#2a5}
 #state{font-size:15px;margin:6px 0}
 #clock{font-size:15px;margin:4px 0}
 table{border-collapse:collapse;font-size:14px;width:100%}
 td,th{padding:2px 6px;text-align:left;border-bottom:1px solid #333}
 td button{padding:0 8px;background:#533;color:#fff;border:1px solid #866;border-radius:4px}
 pre{background:#000;color:#9f9;padding:8px;white-space:pre-wrap;font-size:13px}
 .hint{color:#aaa;font-size:13px}
</style></head><body>
<h1>Kalibrierung</h1>
<div class="wrap">
 <div id="live"><img id="stream" src="/stream.mjpg" alt="Kamerabild"></div>
 <div id="player" hidden>
  <div class="view"><img id="still" alt="Aufnahme"><svg id="geo" viewBox="0 0 1 1" preserveAspectRatio="none"></svg></div>
  <div class="marks" id="marks" title="Eingaben; anklicken springt dorthin"></div>
  <input type="range" id="seek" min="0" max="1" step="0.1" value="0">
  <div id="clock"></div>
  <div class="bar"><button id="back">« 5 s</button><button id="play">▶ Abspielen</button><button id="fwd">5 s »</button>
   <button data-speed="0.5">½×</button><button data-speed="1" class="on">1×</button><button data-speed="2">2×</button></div>
  <p class="hint">Leertaste: Abspielen/Anhalten, Pfeiltasten: 5 s zurück/vor. Eingaben gelten zum gezeigten Bild.</p>
 </div>
 <div class="panel">
  <div id="state">Verbinde …</div>
  <div class="grid" id="grid"></div>
  <div class="bar"><button id="undo">Letzte Eingabe zurück ⌫</button><button id="finish">Aufnahme beenden</button>
   <button id="analyse" hidden>Auswerten</button></div>
  <p class="hint" id="hint">Drücken, wenn ein Fahrzeug die rote Zähllinie überquert. Fußgänger nicht eingeben.
   Nach der Aufnahme lassen sich Eingaben im Abspieler nachtragen und löschen.</p>
  <table><thead><tr><th></th><th>Eingegeben</th><th>hupometer</th></tr></thead><tbody id="totals"></tbody></table>
  <h3 id="lasthead">Letzte Eingaben</h3>
  <table><tbody id="last"></tbody></table>
  <div id="result"></div>
 </div>
</div>
<script>
const INFO=__INFO__;
const $=id=>document.getElementById(id);
const grid=$('grid'), btn={}, KIND={};
INFO.buttons.forEach(k=>{KIND[k[2]]=k[3];});
INFO.directions.forEach((name,d)=>{
  const col=document.createElement('div');col.className='col';
  col.innerHTML='<h2>'+esc(name)+'</h2>';
  INFO.buttons.filter(k=>k[1]===d).forEach(([keys,_,kind,label])=>{
    const b=document.createElement('button');
    b.innerHTML='<kbd>'+keys.map(k=>esc(k.toUpperCase())).join(' ')+'</kbd>'+esc(label);
    b.onclick=()=>send(keys[0]);col.appendChild(b);keys.forEach(k=>{btn[k]=b;});});
  grid.appendChild(col);});
const COLORS=['#4af','#fa4'];
function pts(a){return a.map(p=>p[0]+','+p[1]).join(' ');}
$('geo').innerHTML=(INFO.roi.length?'<polygon points="'+pts(INFO.roi)+'" fill="none" stroke="#fd0" stroke-width="2" vector-effect="non-scaling-stroke"/>':'')
  +'<polyline points="'+pts(INFO.line)+'" fill="none" stroke="#e33" stroke-width="3" vector-effect="non-scaling-stroke"/>';
function post(url,body){return fetch(url,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','X-Hupometer':'1'},body:body||''}).then(r=>r.json());}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function flash(key){const b=btn[key];b.classList.add('flash');setTimeout(()=>b.classList.remove('flash'),250);}

// ---------------------------------------------------------------- Abspieler
let review=false,vt=0,dur=0,playing=false,speed=1,last=0,busy=false,shownT=-1,start=0,marks=[],marksKey='',listT=-99,url=null;
function send(key){
  const body='key='+encodeURIComponent(key)+(review?'&t='+vt.toFixed(2):'');
  post('/key',body).then(r=>{if(r.ok)flash(key);poll(false);});}
function del(t){post('/delete','t='+t.toFixed(2)).then(()=>poll(false));}
function seek(t){vt=Math.max(0,Math.min(dur,t));}
function two(v){return String(v).padStart(2,'0');}
function clockAt(s){const x=Math.floor(start+s)%86400;return two(Math.floor(x/3600))+':'+two(Math.floor(x/60)%60)+':'+two(x%60);}
function mmss(s){s=Math.floor(s);return Math.floor(s/60)+':'+two(s%60);}
function frame(){
  if(busy||Math.abs(vt-shownT)<0.03)return;
  busy=true;const t=vt;
  fetch('/frame?t='+t.toFixed(2)).then(r=>r.ok?r.blob():null).then(b=>{
    if(!review)return;  // Antwort kam nach dem Ende des Abspielers
    if(b){if(url)URL.revokeObjectURL(url);url=URL.createObjectURL(b);$('still').src=url;}
    else playing=false;
    shownT=t;}).catch(()=>{playing=false;}).then(()=>{busy=false;});}
function nearby(){
  listT=vt;
  $('last').innerHTML=marks.filter(m=>Math.abs(m[0]-vt)<=10).map(m=>
    '<tr><td>'+clockAt(m[0])+'</td><td>'+esc(INFO.directions[m[1]])+'</td><td>'+esc(KIND[m[2]]||m[2])+
    '</td><td><button data-t="'+m[0]+'" title="löschen">✕</button></td></tr>').join('');}
$('last').addEventListener('click',e=>{const t=e.target.dataset.t;if(t!==undefined)del(parseFloat(t));});
function tick(now){
  if(review){
    // höchstens 0,25 s je Schritt: nach einem verdeckten Tab nicht weiterspringen
    if(playing){seek(vt+Math.min(now-last,250)/1000*speed);if(vt>=dur)playing=false;}
    frame();
    if(document.activeElement!==$('seek'))$('seek').value=vt;
    $('clock').textContent=clockAt(vt)+'  ('+mmss(vt)+' von '+mmss(dur)+')';
    $('play').textContent=playing?'❚❚ Anhalten':'▶ Abspielen';
    if(Math.abs(vt-listT)>0.5)nearby();}
  last=now;requestAnimationFrame(tick);}
requestAnimationFrame(tick);
$('seek').addEventListener('input',e=>seek(parseFloat(e.target.value)));
// Fokus zurückgeben, damit Tasten wieder als Eingabe zählen und die Leertaste nicht doppelt wirkt
$('seek').addEventListener('change',e=>e.target.blur());
document.addEventListener('click',e=>{const b=e.target.closest('button');if(b)b.blur();});
$('play').onclick=()=>{playing=!playing;};
$('back').onclick=()=>seek(vt-5);
$('fwd').onclick=()=>seek(vt+5);
document.querySelectorAll('[data-speed]').forEach(b=>b.onclick=()=>{
  speed=parseFloat(b.dataset.speed);
  document.querySelectorAll('[data-speed]').forEach(o=>o.classList.toggle('on',o===b));});
$('marks').addEventListener('click',e=>{const r=$('marks').getBoundingClientRect();seek((e.clientX-r.left)/r.width*dur-1);});
function drawMarks(){
  const key=JSON.stringify(marks);if(key===marksKey)return;marksKey=key;
  $('marks').innerHTML=dur>0?marks.map(m=>'<span style="left:'+(m[0]/dur*100).toFixed(3)+'%;background:'+COLORS[m[1]]+'"></span>').join(''):'';
  nearby();}
function enterReview(s){
  review=true;dur=s.duration;start=s.start_s;$('seek').max=dur;
  $('live').hidden=true;$('stream').removeAttribute('src');$('player').hidden=false;
  $('finish').hidden=true;$('analyse').hidden=false;$('undo').textContent='Eingabe hier löschen ⌫';
  $('lasthead').textContent='Eingaben um die gezeigte Stelle (±10 s)';
  $('hint').textContent='Bild anhalten oder langsam abspielen und die Taste drücken, wenn ein Fahrzeug die rote Linie überquert. '+
    'Fehlende Eingaben nachtragen, falsche mit ✕ oder der Rücktaste löschen. Dann „Auswerten“.';}
function leaveReview(){
  review=false;playing=false;$('player').hidden=true;$('still').removeAttribute('src');
  if(url){URL.revokeObjectURL(url);url=null;}}
// Nach der Eingabe (auch nach Strg+C ohne Abspieler): nur noch Summen und Bericht
function endInput(){
  $('stream').removeAttribute('src');
  ['live','grid','undo','finish','analyse','hint','lasthead','last'].forEach(id=>{$(id).hidden=true;});}
$('undo').onclick=()=>{if(review)del(vt);else post('/undo').then(()=>poll(false));};
$('finish').onclick=()=>{if(confirm('Aufnahme beenden? Danach lassen sich Eingaben im Abspieler nachtragen.'))post('/finish').then(()=>poll(false));};
$('analyse').onclick=()=>{if(confirm('Jetzt auswerten? Danach sind die Bilder gelöscht.'))post('/analyse').then(()=>poll(false));};
document.addEventListener('keydown',e=>{
  if(e.repeat||e.ctrlKey||e.altKey||e.metaKey)return;  // Strg+F usw. bleiben beim Browser
  const k=e.key.toLowerCase();
  if(btn[k]){e.preventDefault();send(k);}
  else if(e.key==='Backspace'||e.key==='Delete'){e.preventDefault();$('undo').onclick();}
  else if(review&&e.key===' '){e.preventDefault();playing=!playing;}
  else if(review&&e.key==='ArrowLeft'){e.preventDefault();seek(vt-5);}
  else if(review&&e.key==='ArrowRight'){e.preventDefault();seek(vt+5);}});

// ------------------------------------------------------------------- Status
let lastState='';
function poll(again){fetch('/status').then(r=>r.json()).then(s=>{
  lastState=s.state;
  const texts={warmup:'Lerne Hintergrund … noch nicht eingeben',capture:'Läuft: '+mmss(s.elapsed)+' von '+INFO.minutes+':00 min',
    stopping:'Aufnahme endet …',review:'Nachtragen. Die Bilder werden spätestens am '+s.delete_at+' gelöscht.',
    analyse:'Auswertung: '+s.progress,done:'Fertig',error:s.progress};
  $('state').textContent=texts[s.state]||s.state;
  if(s.state==='review'&&typeof s.duration==='number'){if(!review)enterReview(s);marks=s.marks;drawMarks();}
  else if(review)leaveReview();
  if(['analyse','done','error'].includes(s.state))endInput();
  $('totals').innerHTML=INFO.directions.map((n,d)=>'<tr><td>'+esc(n)+'</td><td>'+s.human[d]+'</td><td>'+s.counted[d]+'</td></tr>').join('');
  if(!review&&s.state!=='done'&&s.state!=='error')
    $('last').innerHTML=s.labels.map(l=>'<tr><td>'+l.zeit+'</td><td>'+esc(l.richtung)+'</td><td>'+esc(l.typ)+'</td></tr>').join('');
  if(s.result){$('result').innerHTML='<h3>Bericht</h3><pre>'+esc(s.result.text)+'</pre><h3>Vorschlag für die Standortdatei</h3><pre>'+esc(s.result.toml)+'</pre><p class="hint">Gespeichert: '+s.result.files.map(esc).join(', ')+'</p>';}
}).catch(()=>{}).then(()=>{
  // auch nach einem Netzfehler weiter fragen (Handy im Ruhezustand, WLAN weg)
  if(again&&lastState!=='done'&&lastState!=='error')setTimeout(()=>poll(true),1000);});}
poll(true);
</script></body></html>
"""
