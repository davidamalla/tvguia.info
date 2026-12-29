from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import gzip
import json
import re
import threading
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests

BASE_URL = "https://tvguia.info"
TZ = ZoneInfo("Europe/Madrid")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; XMLTV-Builder/1.0)"}
_LOCAL = threading.local()

K_TITLE = ("title", "titulo", "name", "nombre", "programTitle", "programa")
K_START = ("start", "startTime", "start_time", "inicio", "horaInicio", "begin")
K_END = ("stop", "end", "endTime", "end_time", "fin", "horaFin")
K_DUR = ("duration", "duracion", "durationMinutes", "minutes")
K_DESC = ("description", "descripcion", "desc", "synopsis", "sinopsis", "summary")
K_IMG = ("image", "imagen", "poster", "cover", "thumbnail", "thumb", "img", "icon")
K_CAT = ("category", "categoria", "genre", "genero", "type", "tipo")
K_SUB = ("subtitle", "subtitulo", "subTitle", "episodeTitle", "episodio")
K_YEAR = ("year", "anio", "año", "releaseYear", "release_year")
K_AGE = ("age", "edad", "ageRating", "ratingAge", "classification", "calificacion")
K_SCORE = ("rating", "score", "valoracion", "puntuacion", "imdb", "nota")

RE_ESC = re.compile(r'"((?:\\.|[^"\\])*\\"channelId\\"(?:\\.|[^"\\])*)"')
RE_CH = re.compile(r'\\?"channelId\\?"\s*:\s*\\?"([^"\\]+)\\?"')
RE_SCRIPT = re.compile(r"<script\b[^>]*>(.*?)</script>", re.I | re.S)
RE_DIA = re.compile(
    r"(manana|fecha=|date=|day=|\d{4}-\d{2}-\d{2}|"
    r"lunes|martes|miercoles|jueves|viernes|sabado|domingo)",
    re.I,
)


def get_session() -> requests.Session:
    if not hasattr(_LOCAL, "session"):
        s = requests.Session()
        s.mount("https://", requests.adapters.HTTPAdapter(16, 16))
        s.headers.update(HEADERS)
        _LOCAL.session = s
    return _LOCAL.session


def fmt_xmltv(dt: datetime) -> str:
    dt = dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)
    return dt.strftime("%Y%m%d%H%M%S %z")


def parse_dt(val) -> datetime | None:
    if val in (None, ""):
        return None
    if isinstance(val, (int, float)) or str(val).isdigit():
        num = float(val)
        return datetime.fromtimestamp(num / 1000 if num > 1e12 else num, tz=TZ)
    txt = str(val).strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(txt)
        return dt if dt.tzinfo else dt.replace(tzinfo=TZ)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(txt, fmt).replace(tzinfo=TZ)
        except ValueError:
            pass
    return None


def norm_url(val) -> str:
    if not val or not isinstance(val, str):
        return ""
    val = val.strip().replace("\\/", "/")
    if val.startswith("//"):
        return "https:" + val
    return val if val.startswith(("http://", "https://")) else urljoin(BASE_URL, val)


def pick(d: dict, keys: tuple[str, ...]):
    return next((d[k] for k in keys if d.get(k) not in (None, "", [], {})), None)


def extraer_jsons(html_text: str) -> list:
    objs, dec = [], json.JSONDecoder()
    for raw in RE_SCRIPT.findall(html_text):
        if "channelId" not in raw:
            continue
        cands = [raw]
        for lit in RE_ESC.findall(raw):
            try:
                cands.append(json.loads(f'"{lit}"'))
            except Exception:
                cands.append(lit.replace('\\"', '"').replace("\\\\", "\\"))
        for txt in cands:
            i, n = 0, len(txt)
            while i < n:
                if txt[i] in "{[":
                    try:
                        obj, i = dec.raw_decode(txt, i)
                        objs.append(obj)
                        continue
                    except json.JSONDecodeError:
                        pass
                i += 1
    return objs
def recorrer(nodo, ch_actual: str | None, progs: list[dict]) -> str | None:
    if isinstance(nodo, dict):
        ch_v = nodo.get("channelId")
        if isinstance(ch_v, str) and ch_v.strip():
            ch_actual = ch_v.strip()
        titulo, ini = pick(nodo, K_TITLE), parse_dt(pick(nodo, K_START))
        if isinstance(titulo, str) and titulo.strip() and ini:
            fin = parse_dt(pick(nodo, K_END))
            if not fin:
                try:
                    m = float(pick(nodo, K_DUR) or 30.0)
                    m = m / 60.0 if m > 1000 else m
                except (TypeError, ValueError):
                    m = 30.0
                fin = ini + timedelta(minutes=max(m, 1.0))
            desc, img, cat = pick(nodo, K_DESC), pick(nodo, K_IMG), pick(nodo, K_CAT)
            if isinstance(img, dict):
                img = pick(img, ("url", "src", "vertical", "horizontal"))
            cat = cat[0] if isinstance(cat, list) and cat else cat
            if isinstance(cat, dict):
                cat = pick(cat, ("name", "nombre", "label", "title"))
            sub = pick(nodo, K_SUB)
            yr_m = re.search(r"\b(19|20)\d{2}\b", str(pick(nodo, K_YEAR) or ""))
            age = pick(nodo, K_AGE)
            age = pick(age, ("value", "label", "name")) if isinstance(age, dict) else age
            sc = pick(nodo, K_SCORE)
            sc = pick(sc, ("value", "score", "rating")) if isinstance(sc, dict) else sc
            sc_s = str(sc).strip() if sc not in (None, "") else ""
            sc_s = f"{sc_s}/10" if sc_s and "/" not in sc_s else sc_s
            ch_p = ch_v.strip() if isinstance(ch_v, str) and ch_v.strip() else ch_actual
            progs.append({
                "channel_id": ch_p,
                "start": ini,
                "stop": fin,
                "title": titulo.strip(),
                "subtitle": sub.strip() if isinstance(sub, str) else "",
                "desc": desc.strip() if isinstance(desc, str) else "",
                "icon": norm_url(img) if isinstance(img, str) else "",
                "category": str(cat).strip() if cat else "",
                "year": yr_m.group(0) if yr_m else "",
                "age": str(age).strip() if age not in (None, "") else "",
                "score": sc_s,
            })
        for v in nodo.values():
            if isinstance(v, (dict, list)):
                ch_actual = recorrer(v, ch_actual, progs)
    elif isinstance(nodo, list):
        for it in nodo:
            if isinstance(it, (dict, list)):
                ch_actual = recorrer(it, ch_actual, progs)
    return ch_actual


def urls_dias(html_text: str, url_base: str) -> list[str]:
    soup, base, extras = BeautifulSoup(html_text, "lxml"), url_base.rstrip("/"), []
    for a in soup.select("a[href]"):
        dest = urljoin(url_base, a["href"].strip())
        if dest.rstrip("/") != base and dest.startswith(base) and RE_DIA.search(dest):
            if dest not in extras:
                extras.append(dest)
    return extras[:2]


def obtener_canales() -> list[dict]:
    r = get_session().get(BASE_URL, timeout=25)
    r.raise_for_status()
    soup, canales, pref = BeautifulSoup(r.text, "lxml"), {}, "Programación de "
    for a in soup.select("a[href]"):
        txt = a.get_text(" ", strip=True)
        if not txt.startswith(pref):
            continue
        nombre = txt.removeprefix(pref).strip()
        url = urljoin(BASE_URL, a["href"].strip())
        img = a.find("img") or (a.parent.find("img") if a.parent else None)
        logo = norm_url(img["src"]) if img and img.get("src") else ""
        canales[url] = {"channel_id": nombre, "name": nombre, "url": url, "logo": logo}
    return list(canales.values())


def obtener_parrilla(canal: dict) -> tuple[dict, list[dict]]:
    s = get_session()
    r = s.get(canal["url"], timeout=20)
    r.raise_for_status()
    htmls = [r.text]
    for u_dia in urls_dias(r.text, canal["url"]):
        try:
            rd = s.get(u_dia, timeout=20)
            if rd.ok:
                htmls.append(rd.text)
        except Exception:
            pass
    progs, ch_det = [], None
    for doc in htmls:
        for obj in extraer_jsons(doc):
            ch_det = recorrer(obj, ch_det, progs) or ch_det
        if not ch_det:
            m = RE_CH.search(doc)
            ch_det = m.group(1).strip() if m else None
    if ch_det:
        canal["channel_id"] = ch_det
    vistos, limpios = set(), []
    for p in progs:
        if (p["channel_id"] or canal["channel_id"]) != canal["channel_id"]:
            continue
        clave = (p["start"], p["title"])
        if clave not in vistos:
            vistos.add(clave)
            limpios.append(p)
    limpios.sort(key=lambda x: x["start"])
    return canal, limpios


def construir_xmltv(resultados: list[tuple[dict, list[dict]]]) -> None:
    tv, escritos = ET.Element("tv", {"generator-info-name": "tvguia-xmltv"}), set()
    for canal, _ in resultados:
        cid = canal["channel_id"]
        if cid in escritos:
            continue
        escritos.add(cid)
        ch = ET.SubElement(tv, "channel", {"id": cid})
        ET.SubElement(ch, "display-name", {"lang": "es"}).text = canal["name"]
        if canal["logo"]:
            ET.SubElement(ch, "icon", {"src": canal["logo"]})
    for canal, progs in resultados:
        cid = canal["channel_id"]
        for p in progs:
            el = ET.SubElement(tv, "programme", {
                "start": fmt_xmltv(p["start"]),
                "stop": fmt_xmltv(p["stop"]),
                "channel": cid,
            })
            ET.SubElement(el, "title", {"lang": "es"}).text = p["title"]
            if p["subtitle"]:
                ET.SubElement(el, "sub-title", {"lang": "es"}).text = p["subtitle"]
            if p["desc"]:
                ET.SubElement(el, "desc", {"lang": "es"}).text = p["desc"]
            if p["category"]:
                ET.SubElement(el, "category", {"lang": "es"}).text = p["category"]
            if p["year"]:
                ET.SubElement(el, "date").text = p["year"]
            if p["icon"]:
                ET.SubElement(el, "icon", {"src": p["icon"]})
            if p["age"]:
                ET.SubElement(ET.SubElement(el, "rating"), "value").text = p["age"]
            if p["score"]:
                ET.SubElement(ET.SubElement(el, "star-rating"), "value").text = p["score"]
    ET.indent(tv, space="  ")
    data = ET.tostring(tv, encoding="utf-8", xml_declaration=True)
    with open("epg.xml", "wb") as f:
        f.write(data)
    with gzip.open("epg.xml.gz", "wb", compresslevel=6) as gz:
        gz.write(data)


def main() -> None:
    canales = obtener_canales()
    print(f"Canales encontrados: {len(canales)}")
    resultados = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(obtener_parrilla, c) for c in canales]
        for f in as_completed(futs):
            try:
                resultados.append(f.result())
            except Exception as exc:
                print(f"Error en canal: {exc}")
    resultados.sort(key=lambda x: x[0]["channel_id"].lower())
    construir_xmltv(resultados)
    total = sum(len(p) for _, p in resultados)
    print(f"Generado epg.xml y epg.xml.gz con {total} emisiones")


if __name__ == "__main__":
    main()
