"""Weboberfläche der Kalibrierung: Kamerabild, Eingabeknöpfe, Abspieler, Bericht.

Nach der Auswertung übernimmt die Seite angehakte Änderungen und
Klassengrenzen in die Standortdatei und zeigt das Feld „Einstellungen“;
``calibrate --data`` zeigt nur diesen Teil (ohne Sitzung).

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
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

import numpy as np

from ..config import Config
from ..tools import settings, site_file
from ..tools.preview_server import (
    FrameStore,
    QuietHTTPServer,
    encode_jpeg,
    host_allowed,
    own_names,
    read_post,
    stream_mjpeg,
)
from ..video.detector import Detection
from ..video.geometry import in_view, to_pixels
from ..video.overlay import draw_overlay
from ..video.pipeline import VideoPipeline
from .labels import KEYS, KIND_NAMES, Label
from .session import CalibrationSession, Result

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
    """``session`` None: nur Bericht ``result`` und Einstellungen, z. B. nach
    ``calibrate --data``; dann gibt ``config`` Richtungen und Linie."""

    def __init__(
        self,
        session: Optional[CalibrationSession],
        host: str,
        port: int,
        site: Optional[Path] = None,
        config: Optional[Config] = None,
        result: Optional[Result] = None,
    ):
        self.session = session
        self.site = site
        self.offline_result = result
        self.store = FrameStore()
        #: verbundene Browser; ohne Zuschauer wird kein Vorschaubild erzeugt
        self.viewers = 0
        self._viewers_lock = threading.Lock()
        if session is not None:
            session.preview = self
            config = session.config
        assert config is not None, "ohne Sitzung braucht CalibrationWeb die Konfiguration"
        v = config.video
        arrows = direction_arrows(v.counting.line)
        self.directions = [f"{arrows[d]} {name}" for d, name in enumerate(v.counting.direction_names)]
        self.page_info: dict[str, Any] = {
            "directions": self.directions,
            "buttons": _buttons(),
            "minutes": session.minutes if session is not None else 0,
            "offline": session is None,
            # Auswertebereich und Zähllinie im (zugeschnittenen) Bild des Abspielers
            "roi": in_view(v).roi.polygon,
            "line": in_view(v).counting.line,
        }
        if session is None:
            self.store.close()  # kein Kamerabild: Streams enden sofort
        self.server = QuietHTTPServer((host, port), self._handler())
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
        return PAGE.replace("__INFO__", info).replace("__SETTINGS__", settings.PANEL)

    def _stream(self, handler: BaseHTTPRequestHandler) -> None:
        with self._viewers_lock:
            self.viewers += 1
        try:
            stream_mjpeg(handler, self.store, "overlay")
        finally:
            with self._viewers_lock:
                self.viewers -= 1

    def _label_json(self, lb: Label) -> dict[str, Any]:
        assert self.session is not None  # Eingaben gibt es nur mit Sitzung
        return {
            "zeit": self.session.clock(lb.t),
            "richtung": self.directions[lb.direction],
            "typ": KIND_NAMES[lb.kind],
        }

    @property
    def result(self) -> Optional[Result]:
        return self.session.result if self.session is not None else self.offline_result

    def _result_json(self) -> Optional[dict[str, Any]]:
        result = self.result
        if result is None:
            return None
        return {
            "text": result.text,
            "toml": result.toml,
            "files": [str(p) for p in result.files],
            "changes": [
                {"path": p, "old": settings.as_text(o), "new": settings.as_text(n)}
                for p, (o, n) in result.changes.items()
            ],
            "classes": result.classes,
        }

    def apply_proposal(self, req: dict[str, Any]) -> str:
        """Schreibt angehakte Änderungen (``paths``) oder Klassengrenzen
        (``classes``: [zweirad bis, pkw bis]) in die Standortdatei."""
        result = self.result
        if result is None:
            raise ValueError("Noch kein Bericht")
        if self.site is None:
            raise ValueError("Keine Standortdatei: calibrate mit -c <Datei> starten")
        note = f"Kalibrierung {result.stamp}"
        if "classes" in req:
            editor = result.classes
            if editor is None:
                raise ValueError("Keine Klassengrenzen in diesem Bericht")
            low, high = (float(x) for x in req["classes"])
            if not (math.isfinite(low) and math.isfinite(high)):
                raise ValueError("Klassengrenzen: Zahlen nötig")
            digits = editor["digits"]
            low, high = round(low, digits), round(high, digits)
            if digits == 0:
                low, high = int(low), int(high)
            if not 0 < low < high:  # erst nach dem Runden: 100,2 und 100,4 px wären sonst gleich
                raise ValueError(
                    f"Klassengrenzen: 0 < Zweirad-Grenze < Pkw-Grenze nötig, gerundet {low} und {high} {editor['unit']}"
                )
            classes = [{"name": "zweirad", "max": low}, {"name": "pkw", "max": high}, {"name": "lkw_bus"}]
            site_file.write_values(
                self.site,
                {"video.classify.mode": editor["mode"], "video.classify.classes": classes},
                f"{note}: Klassengrenzen",
            )
            return f"Klassengrenzen gespeichert: zweirad bis {low} {editor['unit']}, pkw bis {high} {editor['unit']}"
        paths = [str(p) for p in req.get("paths", [])]
        unknown = [p for p in paths if p not in result.changes]
        if unknown or not paths:
            raise ValueError(f"nicht im Vorschlag: {', '.join(unknown) or 'nichts angehakt'}")
        site_file.write_values(
            self.site,
            {p: result.changes[p][1] for p in paths},
            f"{note}: " + ", ".join(p.rpartition(".")[2] for p in paths),
        )
        return f"{len(paths)} Werte in {self.site} gespeichert"

    def status(self) -> dict[str, Any]:
        if self.session is None:
            return {
                "state": "done",
                "elapsed": 0,
                "progress": "",
                "labels": [],
                "human": [0, 0],
                "counted": [0, 0],
                "result": self._result_json(),
                "site": str(self.site) if self.site else None,
            }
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
        return {
            **review,
            "state": state,
            "elapsed": round(s.elapsed),
            "progress": s.progress,
            "labels": [self._label_json(lb) for lb in reversed(labels[-12:])],
            "human": [sum(lb.direction == d for lb in labels) for d in (0, 1)],
            "counted": [sum(c.direction == d for c in live) for d in (0, 1)],
            "result": self._result_json(),
            "site": str(self.site) if self.site else None,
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
                elif path == "/settings":
                    self._json(settings.state(web.site))
                elif path == "/frame":
                    at = _seconds(parse_qs(urlparse(self.path).query))
                    jpg = None if at is None or web.session is None else web.session.frame_at(at)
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
                if path == "/settings":
                    ok, message = settings.http_post(web.site, body)
                    self._answer(ok, message)
                    return
                if path == "/proposal":
                    try:
                        req = json.loads(body.decode())
                        if not isinstance(req, dict):
                            raise ValueError("ungültige Anfrage")
                        self._answer(True, web.apply_proposal(req))
                    except (ValueError, TypeError, OSError, RecursionError) as exc:  # ValueError: auch ConfigError
                        self._answer(False, str(exc) or type(exc).__name__)
                    return
                session = web.session
                if session is None:  # nur Bericht: keine Eingaben mehr
                    self._send(HTTPStatus.NOT_FOUND, "text/plain", b"nicht gefunden")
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
                    label = session.add_key(form.get("key", [""])[0], at)
                    self._json({"ok": label is not None, "label": web._label_json(label) if label else None})
                elif path == "/delete":
                    at = _seconds(form)
                    label = None if at is None else session.remove_label(at)
                    self._json({"ok": label is not None})
                elif path == "/analyse":
                    ok = session.state == "review"
                    if ok:
                        session.start_analysis()
                    self._json({"ok": ok})
                elif path == "/undo":
                    label = session.undo()
                    self._json({"ok": label is not None})
                elif path == "/finish":
                    session.finish()
                    self._json({"ok": True})
                else:
                    self._send(HTTPStatus.NOT_FOUND, "text/plain", b"nicht gefunden")

            def _json(self, data: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
                self._send(status, "application/json", json.dumps(data, ensure_ascii=False).encode())

            def _answer(self, ok: bool, message: str) -> None:
                if ok:
                    log.info("%s", message)
                self._json({"ok": ok, "message": message}, HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST)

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
 #changes td{font-family:monospace;font-size:13px;word-break:break-all}
 #cls-plot{background:#000;border:1px solid #444;touch-action:none;cursor:ew-resize}
 #cls input[type=number]{width:6em;background:#000;color:#9f9;border:1px solid #555}
 #take,#cls-take{background:#2a5;color:#fff;border:1px solid #3c6;border-radius:6px;padding:6px 12px}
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
  <div id="apply" hidden>
   <h3>In die Standortdatei übernehmen</h3>
   <p class="hint" id="apply-file"></p>
   <table id="changes"></table>
   <p><button id="take">Angehakte übernehmen</button> <span id="apply-msg" class="hint"></span></p>
   <div id="cls" hidden>
    <h3>Klassengrenzen</h3>
    <p class="hint">Jeder Punkt ist ein eingegebenes Fahrzeug, das hupometer bei Tag gezählt hat, mit seiner
     gemessenen Größe. Die beiden Linien trennen Zweirad, Pkw und Lkw/Bus: ziehen oder Zahl eingeben.</p>
    <svg id="cls-plot" viewBox="0 0 600 180"></svg>
    <p>Zweirad bis <input id="cls-a" type="number" step="any"> <span class="cls-u"></span>,
     Pkw bis <input id="cls-b" type="number" step="any"> <span class="cls-u"></span>, darüber Lkw/Bus</p>
    <table id="cls-table"></table>
    <p><button id="cls-take">Klassengrenzen übernehmen</button> <span id="cls-msg" class="hint"></span></p>
   </div>
  </div>
  <div id="setup" hidden>__SETTINGS__</div>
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
  if(INFO.offline||['analyse','done','error'].includes(lastState))return;  // keine Eingaben mehr
  if(e.target.matches&&e.target.matches('input[type=number],input[type=text],select,textarea'))return;  // Zahlen eintippen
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
  if(s.result){$('result').innerHTML='<h3>Bericht</h3><pre>'+esc(s.result.text)+'</pre><h3>Vorschlag für die Standortdatei</h3><pre>'+esc(s.result.toml)+'</pre><p class="hint">Gespeichert: '+s.result.files.map(esc).join(', ')+'</p>';showApply(s);}
}).catch(()=>{}).then(()=>{
  // auch nach einem Netzfehler weiter fragen (Handy im Ruhezustand, WLAN weg)
  if(again&&lastState!=='done'&&lastState!=='error')setTimeout(()=>poll(true),1000);});}
if(INFO.offline){endInput();$('totals').closest('table').hidden=true;}
poll(true);

// ------------------------------------------ Übernehmen in die Standortdatei
function postJson(url,body){
  return fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-Hupometer':'1'},body:JSON.stringify(body)})
    .then(r=>r.json()).catch(()=>({ok:false,message:'Keine Verbindung zu hupometer'}));}
function saved(r,where){$(where).textContent=r.message;$(where).style.color=r.ok?'#7d7':'#f77';
  if(r.ok)document.dispatchEvent(new Event('hupometer-settings-load'));}
let applyShown=false;
function showApply(s){
  if(applyShown)return;applyShown=true;
  $('apply').hidden=false;$('setup').hidden=false;
  $('apply-file').textContent=s.site?'Standortdatei: '+s.site+'. Vor jeder Änderung hebt hupometer die bisherige Fassung auf '+
    '(Einstellungen der Standortdatei → Verlauf).':'Keine Standortdatei: calibrate mit -c <Datei> starten, um hier zu übernehmen.';
  const ch=s.result.changes;
  $('changes').innerHTML=ch.length?'<tr><th></th><th>Einstellung</th><th>bisher</th><th>neu</th></tr>'+ch.map((c,i)=>
    '<tr><td><input type="checkbox" checked data-i="'+i+'"></td><td>'+esc(c.path)+'</td><td>'+esc(c.old)+'</td><td>'+esc(c.new)+'</td></tr>').join('')
    :'<tr><td class="hint">Keine Änderung vorgeschlagen.</td></tr>';
  $('take').hidden=!ch.length;$('take').disabled=!s.site;$('cls-take').disabled=!s.site;
  $('take').onclick=()=>{const paths=[...document.querySelectorAll('#changes input:checked')].map(e=>ch[+e.dataset.i].path);
    postJson('/proposal',{paths}).then(r=>saved(r,'apply-msg'));};
  if(s.result.classes)classEditor(s.result.classes);
  if(location.hash==='#einstellungen')$('st').scrollIntoView();}  // das Feld war bis eben verborgen

const KCOL={rad:'#6d6',motorrad:'#dd6',auto:'#6af',lkw_bus:'#f86'},KORDER=['rad','motorrad','auto','lkw_bus'];
const CNAME={zweirad:'Zweirad',pkw:'Pkw',lkw_bus:'Lkw/Bus'};
function classEditor(c){
  $('cls').hidden=false;document.querySelectorAll('.cls-u').forEach(e=>{e.textContent=c.unit;});
  const svg=$('cls-plot'),vals=c.points.map(p=>p[1]),logs=c.unit==='px';  // Flächen über Größenordnungen: logarithmisch
  const f=v=>logs?Math.log(Math.max(v,1e-6)):v,g=t=>logs?Math.exp(t):t;
  let a0=f(Math.min(...vals)),a1=f(Math.max(...vals));const pad=(a1-a0)*0.08||1;a0-=pad;a1+=pad;
  const X0=100,X1=590,x=v=>X0+(f(v)-a0)/(a1-a0)*(X1-X0),inv=px=>g(a0+(px-X0)/(X1-X0)*(a1-a0));
  const kinds=KORDER.filter(k=>c.points.some(p=>p[0]===k)),H=30,Y0=12,axisY=Y0+kinds.length*H+4;
  svg.setAttribute('viewBox','0 0 600 '+(axisY+28));
  const rnd=v=>Number(v.toFixed(c.digits));
  let lim=c.limits?c.limits.slice():[rnd(inv(X0+(X1-X0)/3)),rnd(inv(X0+(X1-X0)*2/3))];
  const cls=v=>v<=lim[0]?'zweirad':v<=lim[1]?'pkw':'lkw_bus';
  function ticks(){
    const lo=g(a0),hi=g(a1),out=[];
    if(logs){for(let e=Math.floor(Math.log10(lo));e<=Math.ceil(Math.log10(hi));e++)[1,2,5].forEach(m=>{const v=m*10**e;if(v>=lo&&v<=hi)out.push(v);});}
    else{const raw=(hi-lo)/6,p=10**Math.floor(Math.log10(raw)),st=[1,2,5,10].map(m=>m*p).find(s=>s>=raw);
      for(let v=Math.ceil(lo/st)*st;v<=hi;v+=st)out.push(Number(v.toFixed(6)));}
    return out;}
  function draw(){
    let h='';
    ticks().forEach(v=>{h+='<line x1="'+x(v)+'" x2="'+x(v)+'" y1="'+Y0+'" y2="'+axisY+'" stroke="#222"/>'+
      '<text x="'+x(v)+'" y="'+(axisY+14)+'" fill="#888" font-size="11" text-anchor="middle">'+v+'</text>';});
    h+='<text x="'+X1+'" y="'+(axisY+26)+'" fill="#888" font-size="11" text-anchor="end">'+esc(c.unit)+'</text>';
    kinds.forEach((k,r)=>{const y=Y0+r*H+H/2;
      h+='<text x="4" y="'+(y+4)+'" fill="'+KCOL[k]+'" font-size="12">'+esc(c.names[k]||k)+'</text>';
      c.points.filter(p=>p[0]===k).forEach((p,i)=>{
        h+='<circle cx="'+x(p[1]).toFixed(1)+'" cy="'+(y+(i%5-2)*4)+'" r="3.5" fill="'+KCOL[k]+'" fill-opacity="0.75"><title>'+p[1]+' '+esc(c.unit)+'</title></circle>';});});
    const mid=[X0,x(lim[0]),x(lim[1]),X1];
    ['zweirad','pkw','lkw_bus'].forEach((n,i)=>{const cx=(Math.max(X0,mid[i])+Math.min(X1,mid[i+1]))/2;
      h+='<text x="'+cx+'" y="10" fill="#ccc" font-size="11" text-anchor="middle">'+CNAME[n]+'</text>';});
    lim.forEach(v=>{h+='<line x1="'+x(v)+'" x2="'+x(v)+'" y1="0" y2="'+axisY+'" stroke="#fff" stroke-width="2" stroke-dasharray="5 3"/>';});
    svg.innerHTML=h;
    if(document.activeElement!==$('cls-a'))$('cls-a').value=lim[0];
    if(document.activeElement!==$('cls-b'))$('cls-b').value=lim[1];
    let right=0,rows='<tr><th>Eingegeben</th><th>Zweirad</th><th>Pkw</th><th>Lkw/Bus</th></tr>';
    kinds.forEach(k=>{const n={zweirad:0,pkw:0,lkw_bus:0};c.points.filter(p=>p[0]===k).forEach(p=>{n[cls(p[1])]++;});
      right+=n[c.class_of[k]];
      rows+='<tr><td style="color:'+KCOL[k]+'">'+esc(c.names[k]||k)+'</td>'+['zweirad','pkw','lkw_bus'].map(n2=>
        '<td'+(n2===c.class_of[k]?' style="color:#7d7"':'')+'>'+n[n2]+'</td>').join('')+'</tr>';});
    $('cls-table').innerHTML=rows+'<tr><td colspan="4">Typ richtig: '+right+' von '+c.points.length+'</td></tr>';}
  function setLim(i,v){if(!isFinite(v)||v<=0)return;lim[i]=rnd(v);
    if(lim[0]>=lim[1]){if(i===0)lim[1]=rnd(lim[0]*(logs?1.1:1)+(logs?0:0.1));else lim[0]=rnd(lim[1]/(logs?1.1:1)-(logs?0:0.1));}draw();}
  let drag=-1;
  const px=e=>{const r=svg.getBoundingClientRect();return (e.clientX-r.left)/r.width*600;};
  svg.addEventListener('pointerdown',e=>{const p=px(e);const d=lim.map(v=>Math.abs(x(v)-p));drag=d[0]<=d[1]?0:1;
    svg.setPointerCapture(e.pointerId);setLim(drag,inv(p));});
  svg.addEventListener('pointermove',e=>{if(drag>=0)setLim(drag,inv(Math.min(X1,Math.max(X0,px(e)))));});
  svg.addEventListener('pointerup',()=>{drag=-1;});
  $('cls-a').onchange=()=>setLim(0,parseFloat($('cls-a').value));
  $('cls-b').onchange=()=>setLim(1,parseFloat($('cls-b').value));
  $('cls-take').onclick=()=>postJson('/proposal',{classes:lim}).then(r=>saved(r,'cls-msg'));
  draw();}
</script></body></html>
"""
