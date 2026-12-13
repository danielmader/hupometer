"""Kamera-Vorschau im Browser für die Justage.

Startet die komplette Video-Pipeline und zeigt das Bild mit allen
Einblendungen (Auswertebereich, Zähllinie, Bodengitter, erkannte Objekte,
Geschwindigkeiten) als MJPEG-Stream. Per Mausklick ins Bild lassen sich
normierte Koordinaten für die Konfiguration abgreifen.

Datenschutz: Bilder werden nur an verbundene Browser gestreamt und nirgends
gespeichert. Die Vorschau ist nur für die Einrichtung gedacht – danach
beenden (Strg+C).

Änderungen an der Standortdatei werden automatisch übernommen (die Pipeline
wird neu gestartet), sodass man Datei und Browser nebeneinander offen
halten kann.
"""

from __future__ import annotations

import functools
import ipaddress
import json
import logging
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

import numpy as np

from ..config import DETECTOR_METHODS, Config, ConfigError, CropConfig, ModelError
from ..events import VehicleEvent
from ..video.detector import Detection
from ..video.overlay import draw_overlay
from ..video.pipeline import VideoPipeline
from ..video.source import OpenCVSource
from . import settings
from .site_file import apply_points

log = logging.getLogger(__name__)

#: Abstand der Versuche, ein fehlendes oder defektes Erkennungsmodell zu laden
MODEL_RETRY_S = 5.0

BOUNDARY = b"--vzframe"


class FrameStore:
    """Hält das jeweils neueste JPEG pro Ansicht im Arbeitsspeicher."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.frames: dict[str, bytes] = {}
        self.seq = 0
        self.closed = False

    def put(self, frames: dict[str, bytes]) -> None:
        with self.cond:
            self.frames = frames
            self.seq += 1
            self.cond.notify_all()

    def close(self) -> None:
        """Bilder verwerfen und offene Streams beenden."""
        with self.cond:
            self.frames, self.closed = {}, True
            self.seq += 1
            self.cond.notify_all()

    def wait_next(self, last_seq: int, timeout: float = 5.0) -> tuple[int, dict[str, bytes]]:
        with self.cond:
            self.cond.wait_for(lambda: self.seq != last_seq, timeout=timeout)
            return self.seq, self.frames


def encode_jpeg(img: np.ndarray, quality: int = 80) -> bytes:
    import cv2

    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else b""


def page(info: dict[str, str], crop: Optional[CropConfig]) -> str:
    """Seite der Vorschau. ``crop`` rechnet Klicks ins ganze Kamerabild um."""
    c = crop or CropConfig(0.0, 0.0, 0.0, 0.0)
    js = f"const CROP={{top:{c.top},bottom:{c.bottom},left:{c.left},right:{c.right}}};"
    return PAGE.replace("__INFO__", _info_html(info)).replace("__CROP__", js).replace("__SETTINGS__", settings.PANEL)


#: Kopfzeile, die nur die eigenen Seiten mitschicken. Ein Formular einer
#: fremden Seite kann sie nicht setzen; so ändert keine fremde Seite etwas.
POST_HEADER = "X-Hupometer"
MAX_BODY = 4096


def _refuse(handler: BaseHTTPRequestHandler, status: HTTPStatus, text: str) -> None:
    body = text.encode()
    handler.close_connection = True
    handler.send_response(status)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


RESOLV_CONF = Path("/etc/resolv.conf")


def search_domains(resolv_conf: str) -> list[str]:
    """Domänen aus ``search`` und ``domain`` einer ``/etc/resolv.conf``, z. B.
    ``fritz.box``, die der Router per DHCP setzt."""
    found: list[str] = []
    for line in resolv_conf.splitlines():
        parts = line.split("#", 1)[0].split()
        if parts and parts[0] in ("search", "domain"):
            found += [d.lower().rstrip(".") for d in parts[1:]]
    return found


@functools.cache
def own_names() -> frozenset[str]:
    """Namen dieses Rechners, einmal ermittelt, weil ``getfqdn`` im Netz
    nachfragen kann. ``getfqdn`` liefert auf einem Pi mit
    ``127.0.1.1 raspberrypi`` in ``/etc/hosts`` nur den kurzen Namen; den
    Namen im Heimnetz ergeben erst die Suchdomänen."""
    me = socket.gethostname().lower()
    try:
        domains = search_domains(RESOLV_CONF.read_text("utf-8", errors="replace"))
    except OSError:
        domains = []
    return frozenset({"localhost", me, me + ".local", socket.getfqdn().lower(), *(f"{me}.{d}" for d in domains)})


def host_allowed(handler: BaseHTTPRequestHandler) -> bool:
    """Nur Anfragen an eine IP-Adresse, ``localhost`` oder einen Namen dieses
    Rechners (auch mit ``.local`` oder dem Namen im Heimnetz, z. B.
    ``raspberrypi.fritz.box``); sonst Fehlerantwort. Schützt gegen
    DNS-Rebinding: Eine fremde Seite, deren Name auf den Pi zeigt, könnte
    sonst im Browser Bilder abrufen."""
    host = handler.headers.get("Host", "").strip().lower()
    if host.startswith("["):  # [IPv6]:Port
        name = host[1 : host.find("]")]
    else:
        name = host.rsplit(":", 1)[0].rstrip(".")
    if not host or name in own_names():
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        _refuse(handler, HTTPStatus.FORBIDDEN, "unbekannter Rechnername")
        return False


def read_post(handler: BaseHTTPRequestHandler) -> Optional[bytes]:
    """Inhalt einer POST-Anfrage der eigenen Seite; sonst Fehlerantwort und None."""
    if handler.headers.get(POST_HEADER) != "1":
        _refuse(handler, HTTPStatus.FORBIDDEN, "nur von der eigenen Seite")
        return None
    try:
        length = int(handler.headers.get("Content-Length", 0))
        if not 0 <= length <= MAX_BODY:
            raise ValueError(length)
    except ValueError:
        _refuse(handler, HTTPStatus.BAD_REQUEST, "ungültige Anfrage")
        return None
    return handler.rfile.read(length) if length else b""


Apply = Callable[[str, list[list[float]]], str]


def make_handler(
    store: FrameStore,
    info: Callable[[], dict[str, str]],
    crop: Callable[[], Optional[CropConfig]] = lambda: None,
    apply: Optional[Apply] = None,
    site: Optional[Path] = None,
    methods: Optional[Callable[[], dict[str, Any]]] = None,
    switch: Optional[Callable[[str], str]] = None,
) -> type[BaseHTTPRequestHandler]:
    """``site``: Standortdatei für das Feld „Einstellungen“ (None: nur lesen);
    ``methods`` und ``switch``: Zählungen je Erkennung und Umschalten."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:  # leiser
            log.debug("HTTP %s", fmt % args)

        def do_GET(self) -> None:  # noqa: N802
            if not host_allowed(self):
                return
            url = urlparse(self.path)
            view = parse_qs(url.query).get("view", ["overlay"])[0]
            if url.path == "/":
                body = page(info(), crop()).encode()
                self._send(HTTPStatus.OK, "text/html; charset=utf-8", body)
            elif url.path == "/frame.jpg":
                _, frames = store.wait_next(-1, timeout=0.1)
                self._send(HTTPStatus.OK, "image/jpeg", frames.get(view, b""))
            elif url.path == "/stream.mjpg":
                self._stream(view)
            elif url.path == "/settings":
                self._json(HTTPStatus.OK, settings.state(site))
            elif url.path == "/methods":
                self._json(HTTPStatus.OK, methods() if methods else {"active": "", "methods": []})
            else:
                self._send(HTTPStatus.NOT_FOUND, "text/plain", b"nicht gefunden")

        def do_POST(self) -> None:  # noqa: N802
            if not host_allowed(self):
                return
            path = urlparse(self.path).path
            if path not in ("/apply", "/settings", "/method"):
                self._send(HTTPStatus.NOT_FOUND, "text/plain", b"nicht gefunden")
                return
            body = read_post(self)
            if body is None:
                return
            if path == "/settings":
                ok, message = settings.http_post(site, body)
                if ok:
                    log.info("%s", message)
                self._json(HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST, {"ok": ok, "message": message})
                return
            try:
                req = json.loads(body.decode())
                if path == "/method":
                    if switch is None:
                        raise ValueError("Umschalten gibt es nur in der Vorschau")
                    message = switch(str(req["method"]))
                elif apply is None:
                    raise ValueError("Keine Standortdatei: Vorschau mit -c <Datei> starten")
                else:
                    message = apply(str(req["kind"]), [[float(x), float(y)] for x, y in req["points"]])
            except (ConfigError, ModelError, ValueError, TypeError, KeyError, OSError, RecursionError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": str(exc) or type(exc).__name__})
                return
            log.info("%s", message)
            self._json(HTTPStatus.OK, {"ok": True, "message": message})

        def _json(self, status: HTTPStatus, data: dict[str, object]) -> None:
            self._send(status, "application/json", json.dumps(data, ensure_ascii=False).encode())

        def _send(self, status: HTTPStatus, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _stream(self, view: str) -> None:
            stream_mjpeg(self, store, view)

    return Handler


class QuietHTTPServer(ThreadingHTTPServer):
    """Trennt der Browser während einer Antwort (Seite neu geladen, Abruf
    abgebrochen), ist das kein Fehler: ohne Traceback im Terminal."""

    daemon_threads = True

    def handle_error(self, request: socket.socket | tuple[bytes, socket.socket], client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], ConnectionError):
            log.debug("Browser %s hat die Verbindung getrennt", client_address)
            return
        super().handle_error(request, client_address)


def stream_mjpeg(handler: BaseHTTPRequestHandler, store: FrameStore, view: str) -> None:
    """Sendet die Bilder einer Ansicht als MJPEG, bis der Browser trennt oder
    ``store`` geschlossen wird."""
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", "multipart/x-mixed-replace; boundary=vzframe")
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    seq = -1
    try:
        while not store.closed:
            seq, frames = store.wait_next(seq)
            jpg = frames.get(view)
            if not jpg:
                continue
            handler.wfile.write(BOUNDARY + b"\r\nContent-Type: image/jpeg\r\nContent-Length: ")
            handler.wfile.write(str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
    except ConnectionError:
        pass


def _info_html(info: dict[str, str]) -> str:
    rows = "".join(f"<tr><th>{k}</th><td><code>{v}</code></td></tr>" for k, v in info.items())
    return f"<table class='info'>{rows}</table>"


class Preview:
    def __init__(
        self,
        load: Callable[[], Config],
        config_path: Optional[Path],
        host: str,
        port: int,
        video_file: Optional[str] = None,
        reload: bool = True,
    ):
        self.load = load
        self.config_path = config_path
        self.host = host
        self.port = port
        self.video_file = video_file
        self.reload = reload
        self.store = FrameStore()
        self.stop = threading.Event()
        self.cfg: Optional[Config] = None
        self.pipe: Optional[VideoPipeline] = None
        self._chosen: Optional[str] = None  # Erkennung, auf die die Seite umgeschaltet hat
        # Umschalten (Thread der Seite) und Neustart der Pipeline greifen auf
        # pipe und _chosen zu; das Laden des Modells beim Umschalten dauert
        self._switching = threading.Lock()
        self._last_frame_time = 0.0

    def _apply(self, kind: str, points: list[list[float]]) -> str:
        if self.config_path is None:
            raise ValueError("Keine Standortdatei: Vorschau mit -c <Datei> starten")
        return apply_points(self.config_path, kind, points)

    def _methods(self) -> dict[str, Any]:
        """Zählungen je Erkennung, seit die Vorschau die Datei geladen hat."""
        pipe = self.pipe
        if pipe is None:
            return {"active": "", "methods": []}
        stats = {s.method: s for s in pipe.method_stats()}
        rows = []
        for method, name in DETECTOR_METHODS.items():
            s = stats.get(method)
            rows.append(
                {"method": method, "name": name, "seconds": s.seconds if s else 0.0, "totals": s.totals if s else {}}
            )
        return {"active": pipe.method, "methods": rows}

    def _switch(self, method: str) -> str:
        with self._switching:
            pipe = self.pipe
            if pipe is None:
                raise ValueError("Die Vorschau startet noch")
            pipe.set_method(method)
            self._chosen = method
        name = DETECTOR_METHODS[method]
        log.info("Erkennung umgeschaltet: %s (nur in der Vorschau)", name)
        return (
            f"Umgeschaltet auf {name}. Gilt nur in der Vorschau; dauerhaft unter Einstellungen → video.detector.method."
        )

    def _take_chosen_method(self, pipe: VideoPipeline) -> None:
        """Eine Videodatei beginnt von vorn: die umgeschaltete Erkennung bleibt."""
        if self._chosen is None or self._chosen == pipe.method:
            return
        try:
            pipe.set_method(self._chosen)
        except (ConfigError, ModelError, ValueError) as exc:
            log.error("Erkennung %s nicht möglich: %s", DETECTOR_METHODS.get(self._chosen, self._chosen), exc)
            self._chosen = None

    def _forget_chosen_method(self) -> None:
        """Die Standortdatei hat sich geändert: ihre Erkennung gilt."""
        self._chosen = None

    def _crop(self) -> Optional[CropConfig]:
        return self.cfg.video.crop if self.cfg is not None else None

    def _info(self) -> dict[str, str]:
        c = self.cfg
        if c is None:
            return {}
        v = c.video
        return {
            "Konfiguration": str(self.config_path or "(nur Standardwerte)"),
            "video.roi.polygon": str(v.roi.polygon),
            "video.counting.line": str(v.counting.line),
            "video.counting.direction_names": str(v.counting.direction_names),
            "video.speed.enabled": str(v.speed.enabled).lower(),
            "video.speed.image_points": str(v.speed.image_points),
            "video.speed.world_points": str(v.speed.world_points),
            "video.classify.mode": v.classify.mode,
        }

    def _hook(self, image: np.ndarray, detections: list[Detection], pipe: VideoPipeline) -> None:
        import cv2

        overlay = draw_overlay(image, detections, pipe)
        frames = {"overlay": encode_jpeg(overlay), "raw": encode_jpeg(image)}
        mask = pipe.detector.last_mask
        if mask is not None:
            colored = cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
            frames["mask"] = encode_jpeg(cv2.addWeighted(image, 0.4, colored, 0.6, 0))
        self.store.put(frames)

    @staticmethod
    def _event(ev: object) -> None:
        if isinstance(ev, VehicleEvent):
            speed = f"{ev.speed_kmh:.0f} km/h" if ev.speed_kmh is not None else "– km/h"
            log.info("Gezählt (nur Vorschau): %s, %s, %s, Größe %.1f", ev.direction, ev.vehicle_class, speed, ev.size)

    def _mtime(self) -> float:
        try:
            return self.config_path.stat().st_mtime if self.config_path else 0.0
        except OSError:
            return 0.0

    def run(self) -> None:
        server = QuietHTTPServer(
            (self.host, self.port),
            make_handler(
                self.store, self._info, self._crop, self._apply, self.config_path, self._methods, self._switch
            ),
        )
        own_names()  # vor der ersten Anfrage, falls die Namensauflösung dauert
        threading.Thread(target=server.serve_forever, name="http", daemon=True).start()
        shown_host = self.host if self.host not in ("0.0.0.0", "") else "<IP-des-Pi>"
        log.info("Vorschau läuft: http://%s:%d/  (Beenden mit Strg+C)", shown_host, self.port)

        def handler(signum: int, _f: object) -> None:
            self.stop.set()

        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)

        model_error = ""
        try:
            while not self.stop.is_set():
                try:
                    self.cfg = self.load()
                except ConfigError as exc:
                    log.error("Konfigurationsfehler: %s – warte auf Korrektur …", exc)
                    self._wait_for_change(self._mtime())
                    continue
                mtime = self._mtime()
                pipe_stop = threading.Event()
                source = None
                if self.video_file:
                    from dataclasses import replace

                    source = OpenCVSource(replace(self.cfg.video, source=self.video_file, backend="opencv"))
                try:
                    pipe = VideoPipeline(
                        self.cfg.video, self._event, pipe_stop, source=source, frame_hook=self._hook, pace_files=True
                    )
                except ModelError as exc:
                    # neuer Versuch, auch wenn nur das Modell geladen wurde
                    if str(exc) != model_error:
                        log.error("%s – neuer Versuch alle %.0f s …", exc, MODEL_RETRY_S)
                    model_error = str(exc)
                    self.stop.wait(MODEL_RETRY_S)
                    continue
                model_error = ""
                with self._switching:
                    self._take_chosen_method(pipe)
                    self.pipe = pipe
                th = threading.Thread(target=pipe.run, name="video", daemon=True)
                th.start()
                changed = self._wait_for_change(mtime, pipe)
                with self._switching:
                    self.pipe = None
                    if changed:
                        self._forget_chosen_method()
                pipe_stop.set()
                th.join(timeout=10)
                if changed:
                    log.info("Konfiguration geändert – lade neu.")
                elif pipe.finished.is_set() and self.video_file and not self.stop.is_set():
                    log.info("Videodatei zu Ende – starte von vorn.")
        finally:
            server.shutdown()

    def _wait_for_change(self, mtime: float, pipe: Optional[VideoPipeline] = None) -> bool:
        while not self.stop.is_set():
            self.stop.wait(1.0)
            if self.reload and self.config_path and self._mtime() != mtime:
                time.sleep(0.3)  # Editor fertig schreiben lassen
                return True
            if pipe is not None and pipe.finished.is_set():
                return False
        return False


PAGE = r"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>hupometer – Kamera-Justage</title>
<style>
 body{font-family:system-ui,sans-serif;margin:16px;background:#111;color:#eee}
 h1{font-size:18px;margin:0 0 8px}
 .wrap{display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start}
 .view{position:relative;display:inline-block;line-height:0}
 .view img{width:min(640px,95vw);image-rendering:pixelated;cursor:crosshair;border:1px solid #444}
 .view canvas{position:absolute;left:0;top:0;pointer-events:none}
 .panel{max-width:520px;font-size:14px}
 button{margin:2px 4px 2px 0;padding:4px 10px;background:#333;color:#eee;border:1px solid #666;border-radius:4px;cursor:pointer}
 button.on{background:#2a5;border-color:#3c6}
 textarea{width:100%;height:70px;background:#000;color:#9f9;font-family:monospace;font-size:13px}
 table.info{border-collapse:collapse;font-size:12px;margin-top:10px}
 table.info th{text-align:left;padding:2px 8px 2px 0;color:#aaa;font-weight:normal;vertical-align:top}
 #mtab td{padding:1px 10px 1px 0}
 code{color:#fd6;word-break:break-all}
 .hint{color:#aaa;font-size:13px}
</style></head><body>
<h1>Kamera-Justage</h1>
<div class="wrap">
 <div class="view"><img id="img" src="/stream.mjpg?view=overlay" alt="Kamerabild"><canvas id="cv"></canvas></div>
 <div class="panel">
  <div>
   Ansicht:
   <button data-view="overlay" class="on">Einblendungen</button>
   <button data-view="mask">Bewegungsmaske</button>
   <button data-view="raw">Rohbild</button>
   <button id="freeze">Standbild</button>
  </div>
  <div>
   Erkennung: <span id="mbtn"></span> <span id="mmsg" class="hint"></span>
   <table id="mtab" class="info"></table>
   <p class="hint">Umschalten ohne Neustart, nur in der Vorschau. Jede Erkennung zählt für sich, solange sie
   eingeschaltet ist; vergleichen lassen sich die Zählungen je Stunde. Nach einer Änderung der Standortdatei
   beginnt der Vergleich neu, und es gilt wieder ihre Erkennung.</p>
  </div>
  <p class="hint">Ins Bild klicken, um Punkte zu sammeln. Die Werte sind normiert
  (0…1) und beziehen sich auf das ganze Kamerabild, auch wenn es zugeschnitten
  ist (nach einer Änderung von <code>[video.crop]</code> die Seite neu laden).
  Sie können direkt in die Standortdatei kopiert werden:<br>
  Auswertebereich ≥ 3 Punkte · Zähllinie 2 Punkte · Referenzpunkte genau 4
  (gleiche Reihenfolge wie <code>world_points</code>).</p>
  <textarea id="out" readonly></textarea>
  <div>
   <button id="undo">Letzten entfernen</button>
   <button id="clear">Alle löschen</button>
   <button id="copy">Kopieren</button>
  </div>
  <div>
   In die Standortdatei:
   <button data-apply="roi">Als Auswertebereich</button>
   <button data-apply="line">Als Zähllinie</button>
   <button data-apply="speed">Als Tempo-Punkte</button>
   <span id="msg" class="hint"></span>
  </div>
  <p class="hint">Gelb: Auswertebereich · Rot: Zähllinie mit Richtungen ·
  Grün: 1-m-Bodenraster (dick alle 5 m) – muss auf der Straße „liegen“ ·
  Grüne Box: vollständig sichtbar (zählt für Tempo/Größe) · Violette Box:
  abgeschnitten. Änderungen an der Standortdatei werden automatisch geladen.</p>
  __INFO__
  __SETTINGS__
 </div>
</div>
<script>
const img=document.getElementById('img'),cv=document.getElementById('cv'),out=document.getElementById('out');
__CROP__
let pts=[],view='overlay',frozen=false;
// pts: Klicks im angezeigten (zugeschnittenen) Bild; ausgegeben fürs ganze Kamerabild
function full(p){return [CROP.left+p[0]*(1-CROP.left-CROP.right),CROP.top+p[1]*(1-CROP.top-CROP.bottom)];}
function fmt(){out.value='['+pts.map(full).map(p=>'['+p[0].toFixed(3)+', '+p[1].toFixed(3)+']').join(', ')+']';draw();}
function draw(){cv.width=img.clientWidth;cv.height=img.clientHeight;const c=cv.getContext('2d');
 c.strokeStyle='#0ff';c.fillStyle='#0ff';c.lineWidth=2;c.font='13px sans-serif';
 if(pts.length>1){c.beginPath();pts.forEach((p,i)=>{const x=p[0]*cv.width,y=p[1]*cv.height;i?c.lineTo(x,y):c.moveTo(x,y)});
  if(pts.length>2)c.closePath();c.stroke();}
 pts.forEach((p,i)=>{const x=p[0]*cv.width,y=p[1]*cv.height;c.beginPath();c.arc(x,y,4,0,7);c.fill();c.fillText(String(i+1),x+6,y-6);});}
img.addEventListener('click',e=>{const r=img.getBoundingClientRect();
 pts.push([(e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height]);fmt();});
img.addEventListener('load',draw);window.addEventListener('resize',draw);
document.getElementById('undo').onclick=()=>{pts.pop();fmt();};
document.getElementById('clear').onclick=()=>{pts=[];fmt();};
document.querySelectorAll('button[data-apply]').forEach(b=>b.onclick=()=>{
 fetch('/apply',{method:'POST',headers:{'Content-Type':'application/json','X-Hupometer':'1'},
  body:JSON.stringify({kind:b.dataset.apply,points:pts.map(full)})}).then(r=>r.json()).then(r=>{
  document.getElementById('msg').textContent=r.message;
  if(r.ok){pts=[];fmt();document.dispatchEvent(new Event('hupometer-settings-load'));}});});
document.getElementById('copy').onclick=()=>{out.select();navigator.clipboard?navigator.clipboard.writeText(out.value):document.execCommand('copy');};
function setSrc(){img.src=frozen?('/frame.jpg?view='+view+'&t='+Date.now()):('/stream.mjpg?view='+view);}
document.querySelectorAll('button[data-view]').forEach(b=>b.onclick=()=>{view=b.dataset.view;
 document.querySelectorAll('button[data-view]').forEach(x=>x.classList.toggle('on',x===b));setSrc();});
document.getElementById('freeze').onclick=function(){frozen=!frozen;this.classList.toggle('on',frozen);setSrc();};
// ------------------------------------------- Erkennungen im Vergleich
const mesc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function methods(){fetch('/methods').then(r=>r.json()).then(s=>{
 document.getElementById('mbtn').innerHTML=s.methods.map(m=>'<button data-method="'+mesc(m.method)+'"'+
  (m.method===s.active?' class="on"':'')+'>'+mesc(m.name)+'</button>').join('');
 const dirs=[...new Set(s.methods.flatMap(m=>Object.keys(m.totals)))];
 document.getElementById('mtab').innerHTML=s.methods.some(m=>m.seconds>0)?'<tr><th>Erkennung</th><th>Minuten</th>'+
  dirs.map(d=>'<th>'+mesc(d)+'</th>').join('')+'<th>je Stunde</th></tr>'+s.methods.filter(m=>m.seconds>0).map(m=>{
   const sum=Object.values(m.totals).reduce((a,b)=>a+b,0);
   return '<tr><td>'+mesc(m.name)+'</td><td>'+(m.seconds/60).toFixed(1)+'</td>'+dirs.map(d=>'<td>'+(m.totals[d]||0)+'</td>').join('')+
    '<td>'+(m.seconds>=60?(sum*3600/m.seconds).toFixed(0):'–')+'</td></tr>';}).join(''):'';
}).catch(()=>{});}
document.getElementById('mbtn').addEventListener('click',e=>{const m=e.target.dataset&&e.target.dataset.method;if(!m)return;
 fetch('/method',{method:'POST',headers:{'Content-Type':'application/json','X-Hupometer':'1'},body:JSON.stringify({method:m})})
  .then(r=>r.json()).then(r=>{document.getElementById('mmsg').textContent=r.message;methods();})
  .catch(()=>{document.getElementById('mmsg').textContent='Keine Verbindung zu hupometer';});});
methods();setInterval(methods,2000);
fmt();
</script></body></html>
"""
