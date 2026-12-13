"""Einstellungen der Standortdatei im Browser (Vorschau und Kalibrierung).

Jeder Wert aus ``default.toml`` ist ein Feld; sein Kommentar dort ist der
Hilfetext. Geschrieben wird über ``site_file``: geprüft, mit Verlauf.
"""

from __future__ import annotations

import json
import math
import re
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Optional

from ..config import DETECTOR_METHODS, load_config
from . import site_file

#: Überschrift je Abschnitt; die Reihenfolge ist die von ``default.toml``
GROUPS = {
    "site": "Standort",
    "storage": "Speicher",
    "logging": "Protokoll",
    "video": "Kamera",
    "video.crop": "Zuschnitt",
    "video.roi": "Auswertebereich",
    "video.detector": "Erkennung",
    "video.model": "Erkennungsmodell",
    "video.tracker": "Verfolgung",
    "video.counting": "Zähllinie",
    "video.speed": "Tempo",
    "video.classify": "Klassen",
    "video.night": "Nachtmodus",
    "audio": "Mikrofon",
    "audio.horn": "Hupenerkennung",
}

#: Felder mit fester Auswahl (wie ``config.validate`` sie prüft)
CHOICES = {
    "logging.level": ["DEBUG", "INFO", "WARNING", "ERROR"],
    "video.backend": ["opencv", "picamera2"],
    "video.rotate": ["0", "90", "180", "270"],
    "video.detector.method": list(DETECTOR_METHODS),
    "video.classify.mode": ["area_px", "length_m"],
    "video.night.mode": ["auto", "on", "off"],
    "audio.backend": ["arecord"],
}


@dataclass(frozen=True)
class Field:
    path: str
    group: str
    kind: str  # "bool", "int", "float", "str", "list", "table"
    help: str
    choices: Optional[list[str]] = None


def _kind(value: Any) -> str:
    for tp, name in ((bool, "bool"), (int, "int"), (float, "float"), (str, "str"), (list, "list")):
        if isinstance(value, tp):
            return name
    return "table"


def _fields(text: str) -> list[Field]:
    """Felder in der Reihenfolge der Datei. Ein Schlüssel ohne eigenen
    Kommentar teilt den Kommentar der Schlüssel direkt darüber."""
    typed = load_config().to_dict()
    lines = text.splitlines()
    found: list[Field] = []
    table = ""
    pending: list[str] = []
    shared = ""
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if m := re.match(r"^\[([A-Za-z0-9_.]+)\]", line):
            table, pending, shared = m.group(1), [], ""
        elif line.startswith("#"):
            comment = line.lstrip("#").strip()
            if re.fullmatch(r"[-=]*", comment):  # Trennlinie über einem Hauptabschnitt
                pending = []
            elif not re.fullmatch(r"[A-Z ]+", comment):  # Überschriften wie "VIDEO"
                pending.append(comment)
        elif not line:
            pending, shared = [], ""
        elif m := re.match(r"^([A-Za-z0-9_]+)\s*=", line):
            if pending:
                shared, pending = " ".join(pending), []
            dotted = f"{table}.{m.group(1)}"
            kind = _kind(_get(typed, dotted))  # Typ wie in der Konfiguration, z. B. 150 als Kommazahl
            found.append(Field(dotted, GROUPS.get(table, table), kind, shared, CHOICES.get(dotted)))
            i = site_file._value_end(lines, i)[0]  # Werte über mehrere Zeilen überspringen
        i += 1
    return found


def _get(data: dict[str, Any], dotted: str) -> Any:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


FIELDS = _fields(resources.files("hupometer").joinpath("default.toml").read_text("utf-8"))
_BY_PATH = {f.path: f for f in FIELDS}


def as_text(value: Any) -> str:
    """Wert, wie ihn das Eingabefeld zeigt: Text ohne Anführungszeichen,
    alles andere als TOML."""
    return value if isinstance(value, str) else site_file.toml_value(value)


def state(path: Optional[Path]) -> dict[str, Any]:
    """Alle Felder mit wirksamem Wert, Standard und ob die Datei sie setzt,
    dazu der Verlauf."""
    default = load_config().to_dict()
    effective, in_file, error = default, {}, ""
    if path is not None:
        try:
            in_file = tomllib.loads(Path(path).read_text("utf-8"))
            effective = load_config(path).to_dict()
        except (OSError, ValueError) as exc:  # ValueError schließt ConfigError und TOMLDecodeError ein
            error = str(exc)
    return {
        "file": str(path) if path is not None else None,
        "error": error,
        "fields": [
            {
                "path": f.path,
                "group": f.group,
                "kind": f.kind,
                "help": f.help,
                "choices": f.choices,
                "value": as_text(_get(effective, f.path)),
                "default": as_text(_get(default, f.path)),
                "in_file": _get(in_file, f.path) is not None,
            }
            for f in FIELDS
        ],
        "history": [
            {"id": v.id, "time": v.time.strftime("%d.%m. %H:%M:%S"), "note": v.note}
            for v in (site_file.history(path) if path is not None else [])
        ],
    }


def parse(f: Field, text: str) -> Any:
    """Eingabe eines Felds als Wert: Text bleibt Text, sonst TOML."""
    if f.kind == "str":
        return text
    try:
        value = tomllib.loads(f"v = {text}")["v"]
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{f.path}: kein gültiger Wert ({exc})") from exc
    if not _finite(value):
        raise ValueError(f"{f.path}: jede Zahl muss eine endliche Zahl sein, nicht nan oder inf")
    return value


def _finite(value: Any) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(map(_finite, value))
    if isinstance(value, dict):
        return all(map(_finite, value.values()))
    return True


def act(path: Optional[Path], req: dict[str, Any]) -> str:
    """Führt eine Aktion des Browsers aus und gibt die Meldung zurück:
    ``set`` (path, text), ``default`` (path), ``restore`` (id), ``reset``."""
    action = req.get("action")
    if action not in ("set", "default", "restore", "reset"):
        raise ValueError(f"Unbekannte Aktion: {action!r}")
    if path is None:
        raise ValueError("Keine Standortdatei: mit -c <Datei> starten")
    if action == "restore":
        return site_file.restore(path, str(req.get("id", "")))
    if action == "reset":
        return site_file.reset(path)
    f = _BY_PATH.get(str(req.get("path", "")))
    if f is None:
        raise ValueError(f"Unbekannte Einstellung: {req.get('path')!r}")
    note = f"{f.group}: {f.path.rpartition('.')[2]}"
    if action == "default":
        site_file.write_values(path, {f.path: None}, note + " auf Standard")
        return f"{f.path}: Standardwert gilt wieder"
    value = parse(f, str(req.get("text", "")))
    site_file.write_values(path, {f.path: value}, note)
    return f"{f.path} = {site_file.toml_value(value)} gespeichert"


def http_post(path: Optional[Path], body: bytes) -> tuple[bool, str]:
    """POST /settings der eigenen Seite: (Erfolg, Meldung)."""
    try:
        req = json.loads(body.decode())
        if not isinstance(req, dict):
            raise ValueError("ungültige Anfrage")
        return True, act(path, req)
    except (ValueError, TypeError, OSError, RecursionError) as exc:  # ValueError schließt ConfigError ein
        return False, str(exc) or type(exc).__name__


#: Feld "Einstellungen" für die Seiten von Vorschau und Kalibrierung; braucht
#: GET und POST ``/settings``. Tasten in den Feldern erreichen die Seite nicht
#: (die Kalibrierung deutet Buchstaben als Eingaben). Das Ereignis
#: ``hupometer-settings-load`` lädt die Werte neu, etwa nach einer Änderung
#: über einen anderen Knopf der Seite.
PANEL = r"""
<details id="st" class="st"><summary>Einstellungen der Standortdatei</summary>
 <p class="hint" id="st-file"></p>
 <p id="st-msg" class="st-msg"></p>
 <label class="hint"><input type="checkbox" id="st-only"> nur Werte, die in der Standortdatei stehen</label>
 <div id="st-groups"></div>
 <details class="st-g"><summary>Verlauf und Zurücksetzen</summary>
  <p class="hint">Vor jeder Änderung hebt hupometer die bisherige Fassung auf.</p>
  <table id="st-hist"></table>
  <p><button type="button" id="st-reset">Alles zurücksetzen …</button></p>
  <p class="hint">Behält __KEEP__.</p>
 </details>
</details>
<style>
 .st{margin:12px 0;font-size:14px}
 .st>summary{font-weight:bold;cursor:pointer;margin:6px 0}
 .st-g{margin:4px 0 4px 8px}
 .st-g>summary{cursor:pointer}
 .st table{border-collapse:collapse;width:100%}
 .st td{padding:3px 6px 3px 0;vertical-align:top;border-bottom:1px solid #333}
 .st td:first-child{white-space:nowrap;color:#ccc}
 .st tr.st-set td:first-child{color:#fd6;font-weight:bold}
 .st input[type=text]{width:9em;background:#000;color:#9f9;border:1px solid #555;font-family:monospace}
 .st input.wide{width:100%;box-sizing:border-box}
 .st select{background:#000;color:#9f9;border:1px solid #555}
 .st button{padding:1px 8px;margin:1px 2px}
 .st-msg.ok{color:#7d7}.st-msg.err{color:#f77}
</style>
<script>
(()=>{
const $=id=>document.getElementById(id);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const opened={};
function msg(t,ok){const m=$('st-msg');m.textContent=t||'';m.className='st-msg '+(ok?'ok':'err');}
function send(req){
  return fetch('/settings',{method:'POST',headers:{'Content-Type':'application/json','X-Hupometer':'1'},body:JSON.stringify(req)})
   .then(r=>r.json()).then(r=>{msg(r.message,r.ok);
     // gespeichert: diese Eingabe (bei Verlauf und Zurücksetzen alle) gilt nicht mehr als offen
     if(r.ok)document.querySelectorAll(req.path?'#st [data-save="'+CSS.escape(req.path)+'"]':'#st [data-save]').forEach(b=>{
       if(!req.path||req.text===undefined||value(req.path)===req.text)b.hidden=true;});  // weiter getippt: bleibt offen
     load();return r;})
   .catch(()=>msg('Keine Verbindung zu hupometer',false));}
function input(f){
  const p=' data-p="'+esc(f.path)+'"';
  if(f.kind==='bool')return '<input type="checkbox"'+p+(f.value==='true'?' checked':'')+'>';
  if(f.choices)return '<select'+p+'>'+f.choices.map(c=>'<option'+(c===f.value?' selected':'')+'>'+esc(c)+'</option>').join('')+'</select>';
  const wide=f.kind==='list'||f.kind==='table'||f.value.length>16;
  return '<input type="text"'+(wide?' class="wide"':'')+p+' value="'+esc(f.value)+'">';}
function row(f){
  return '<tr'+(f.in_file?' class="st-set"':'')+'><td title="'+esc(f.path)+'">'+esc(f.path.split('.').pop())+'</td><td>'+input(f)+
   ' <button type="button" data-save="'+esc(f.path)+'" hidden>Speichern</button>'+
   (f.in_file?' <button type="button" data-def="'+esc(f.path)+'">Standard</button>':'')+
   '<div class="hint">'+esc(f.help)+(f.in_file&&f.value!==f.default?' (Standard: '+esc(f.default)+')':'')+'</div></td></tr>';}
function render(s){
  // noch nicht gespeicherte Eingaben in anderen Feldern überstehen das Neuzeichnen
  const dirty={};
  document.querySelectorAll('#st [data-save]:not([hidden])').forEach(b=>{dirty[b.dataset.save]=value(b.dataset.save);});
  $('st-file').textContent=s.file?'Datei: '+s.file+'. Gelb: steht in der Datei, sonst gilt der Standard.'
    :'Keine Standortdatei: mit -c <Datei> starten, dann lassen sich die Werte hier ändern.';
  if(s.error)msg(s.error,false);
  const only=$('st-only').checked,groups={};
  s.fields.forEach(f=>{if(!only||f.in_file)(groups[f.group]=groups[f.group]||[]).push(f);});
  $('st-groups').innerHTML=Object.entries(groups).map(([g,fs])=>
    '<details class="st-g" data-g="'+esc(g)+'"'+(opened[g]?' open':'')+'><summary>'+esc(g)+
    ' <span class="hint">('+fs.filter(f=>f.in_file).length+' in der Datei)</span></summary><table>'+fs.map(row).join('')+'</table></details>').join('');
  $('st-hist').innerHTML=s.history.length?s.history.map(v=>'<tr><td>'+esc(v.time)+'</td><td>'+esc(v.note)+
    '</td><td><button type="button" data-restore="'+esc(v.id)+'">Wiederherstellen</button></td></tr>').join('')
    :'<tr><td class="hint">Noch keine frühere Fassung.</td></tr>';
  document.querySelectorAll('#st [data-p],#st button').forEach(e=>{e.disabled=!s.file;});
  Object.entries(dirty).forEach(([p,v])=>{const i=document.querySelector('#st [data-p="'+CSS.escape(p)+'"]');
    if(i){i.value=v;document.querySelector('#st [data-save="'+CSS.escape(p)+'"]').hidden=false;}});}
function load(){fetch('/settings').then(r=>r.json()).then(render).catch(()=>msg('Keine Verbindung zu hupometer',false));}
function value(path){return document.querySelector('#st [data-p="'+CSS.escape(path)+'"]').value;}
$('st-groups').addEventListener('toggle',e=>{const g=e.target.dataset&&e.target.dataset.g;if(g)opened[g]=e.target.open;},true);
$('st').addEventListener('input',e=>{const p=e.target.dataset.p;
  if(p&&e.target.type==='text')document.querySelector('#st [data-save="'+CSS.escape(p)+'"]').hidden=false;});
$('st').addEventListener('change',e=>{const t=e.target,p=t.dataset.p;if(!p)return;
  if(t.type==='checkbox')send({action:'set',path:p,text:t.checked?'true':'false'});
  else if(t.tagName==='SELECT')send({action:'set',path:p,text:t.value});});
$('st').addEventListener('keydown',e=>{e.stopPropagation();
  if(e.key==='Enter'&&e.target.dataset.p&&e.target.type==='text'){e.preventDefault();send({action:'set',path:e.target.dataset.p,text:e.target.value});}});
$('st').addEventListener('click',e=>{const d=e.target.dataset||{};
  if(d.save)send({action:'set',path:d.save,text:value(d.save)});
  else if(d.def)send({action:'default',path:d.def});
  else if(d.restore&&confirm('Diese frühere Fassung wiederherstellen? Die jetzige kommt in den Verlauf.'))send({action:'restore',id:d.restore});});
$('st-reset').onclick=()=>{if(confirm('Alles außer __KEEP__ auf den Standard setzen? '+
  'Die jetzige Fassung kommt in den Verlauf.'))send({action:'reset'});};
$('st-only').onchange=load;
$('st').addEventListener('toggle',()=>{if($('st').open)load();});
document.addEventListener('hupometer-settings-load',load);
if(location.hash==='#einstellungen'){$('st').open=true;load();$('st').scrollIntoView();}
})();
</script>
""".replace("__KEEP__", site_file.KEEP_TEXT)
