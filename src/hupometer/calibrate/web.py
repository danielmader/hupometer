"""Weboberfläche der Kalibrierung: Kamerabild, Eingabeknöpfe, Bericht.

Am PC mit Tasten (linke Hand Richtung 1–4, rechte Hand 0, 9, 8, 7;
Rücktaste nimmt die letzte Eingabe zurück), am Handy mit großen Knöpfen.
"""

from __future__ import annotations

import json
import logging
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

import numpy as np

from ..tools.preview_server import FrameStore, encode_jpeg, stream_mjpeg
from ..video.detector import Detection
from ..video.geometry import to_pixels
from ..video.overlay import draw_overlay
from ..video.pipeline import VideoPipeline
from .labels import KEYS, KIND_NAMES, Label
from .session import CalibrationSession

log = logging.getLogger(__name__)

#: Kopfzeile, die nur die eigene Seite mitschickt. Ein Formular einer fremden
#: Seite kann sie nicht setzen; so löst eine fremde Seite keine Eingaben aus.
POST_HEADER = "X-Hupometer"
MAX_BODY = 1024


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
            "keys": [[k, d, kind, KIND_NAMES[kind]] for k, (d, kind) in KEYS.items()],
            "minutes": session.minutes,
        }
        self.server = ThreadingHTTPServer((host, port), self._handler())
        self.server.daemon_threads = True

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
        with s.lock:
            labels = list(s.labels)
            live = list(s.live)
        result = s.result
        return {
            "state": s.state,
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
                path = urlparse(self.path).path
                if path == "/":
                    self._send(HTTPStatus.OK, "text/html; charset=utf-8", web.page().encode())
                elif path == "/stream.mjpg":
                    web._stream(self)
                elif path == "/status":
                    self._json(web.status())
                else:
                    self._send(HTTPStatus.NOT_FOUND, "text/plain", b"nicht gefunden")

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if self.headers.get(POST_HEADER) != "1":
                    self._send(HTTPStatus.FORBIDDEN, "text/plain", b"nur von der Kalibrierseite")
                    return
                try:
                    length = int(self.headers.get("Content-Length", 0))
                    if not 0 <= length <= MAX_BODY:
                        raise ValueError(length)
                    form = parse_qs(self.rfile.read(length).decode()) if length else {}
                except (ValueError, UnicodeDecodeError):
                    self.close_connection = True
                    self._send(HTTPStatus.BAD_REQUEST, "text/plain", b"ungueltige Anfrage")
                    return
                if path == "/key":
                    label = web.session.add_key(form.get("key", [""])[0])
                    self._json({"ok": label is not None, "label": web._label_json(label) if label else None})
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


PAGE = r"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>hupometer – Kalibrierung</title>
<style>
 body{font-family:system-ui,sans-serif;margin:12px;background:#111;color:#eee}
 h1{font-size:18px;margin:0 0 8px}
 .wrap{display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start}
 img{width:min(800px,95vw);border:1px solid #444}
 .panel{flex:1;min-width:300px;max-width:560px}
 .grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0}
 .col h2{font-size:15px;margin:4px 0;text-align:center}
 .col button{display:block;width:100%;margin:6px 0;padding:16px 4px;font-size:18px;background:#2b3a4a;color:#fff;
   border:1px solid #567;border-radius:8px;cursor:pointer;touch-action:manipulation}
 .col button kbd{float:left;color:#9cf;font-size:14px}
 button.flash{background:#2a5}
 .bar button{padding:8px 14px;font-size:15px;margin-right:6px;border-radius:6px;border:1px solid #666;background:#333;color:#eee}
 #state{font-size:15px;margin:6px 0}
 table{border-collapse:collapse;font-size:14px;width:100%}
 td,th{padding:2px 6px;text-align:left;border-bottom:1px solid #333}
 pre{background:#000;color:#9f9;padding:8px;white-space:pre-wrap;font-size:13px}
 .hint{color:#aaa;font-size:13px}
</style></head><body>
<h1>Kalibrierung</h1>
<div class="wrap">
 <div><img src="/stream.mjpg" alt="Kamerabild"></div>
 <div class="panel">
  <div id="state">Verbinde …</div>
  <div class="grid" id="grid"></div>
  <div class="bar"><button id="undo">Letzte Eingabe zurück ⌫</button><button id="finish">Fertig</button></div>
  <p class="hint">Drücken, wenn ein Fahrzeug die rote Zähllinie überquert. Fußgänger nicht eingeben.</p>
  <table><thead><tr><th></th><th>Eingegeben</th><th>hupometer</th></tr></thead><tbody id="totals"></tbody></table>
  <h3>Letzte Eingaben</h3>
  <table><tbody id="last"></tbody></table>
  <div id="result"></div>
 </div>
</div>
<script>
const INFO=__INFO__;
const grid=document.getElementById('grid'), btn={};
INFO.directions.forEach((name,d)=>{
  const col=document.createElement('div');col.className='col';
  col.innerHTML='<h2>'+esc(name)+'</h2>';
  INFO.keys.filter(k=>k[1]===d).forEach(([key,_,kind,label])=>{
    const b=document.createElement('button');b.innerHTML='<kbd>'+esc(key)+'</kbd>'+esc(label);
    b.onclick=()=>send(key);col.appendChild(b);btn[key]=b;});
  grid.appendChild(col);});
function post(url,body){return fetch(url,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded','X-Hupometer':'1'},body:body||''}).then(r=>r.json());}
function send(key){post('/key','key='+key).then(r=>{if(r.ok){btn[key].classList.add('flash');setTimeout(()=>btn[key].classList.remove('flash'),250);}poll();});}
document.getElementById('undo').onclick=()=>post('/undo').then(poll);
document.getElementById('finish').onclick=()=>{if(confirm('Eingabe beenden und auswerten?'))post('/finish').then(poll);};
document.addEventListener('keydown',e=>{
  if(e.repeat)return;
  if(btn[e.key]){e.preventDefault();send(e.key);}
  else if(e.key==='Backspace'){e.preventDefault();post('/undo').then(poll);}});
function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
function poll(){fetch('/status').then(r=>r.json()).then(s=>{
  const mins=Math.floor(s.elapsed/60), secs=String(s.elapsed%60).padStart(2,'0');
  const texts={warmup:'Lerne Hintergrund … noch nicht eingeben',capture:'Läuft: '+mins+':'+secs+' von '+INFO.minutes+':00 min',
    stopping:'Aufnahme endet …',analyse:'Auswertung: '+s.progress,done:'Fertig',error:s.progress};
  document.getElementById('state').textContent=texts[s.state]||s.state;
  document.getElementById('totals').innerHTML=INFO.directions.map((n,d)=>'<tr><td>'+esc(n)+'</td><td>'+s.human[d]+'</td><td>'+s.counted[d]+'</td></tr>').join('');
  document.getElementById('last').innerHTML=s.labels.map(l=>'<tr><td>'+l.zeit+'</td><td>'+esc(l.richtung)+'</td><td>'+esc(l.typ)+'</td></tr>').join('');
  if(s.result){document.getElementById('result').innerHTML='<h3>Bericht</h3><pre>'+esc(s.result.text)+'</pre><h3>Vorschlag für die Standortdatei</h3><pre>'+esc(s.result.toml)+'</pre><p class="hint">Gespeichert: '+s.result.files.map(esc).join(', ')+'</p>';}
  if(s.state!=='done'&&s.state!=='error')setTimeout(poll,1000);});}
poll();
</script></body></html>
"""
