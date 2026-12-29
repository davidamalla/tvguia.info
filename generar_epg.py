from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import gzip, json, re, threading, unicodedata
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
RE_DIA = re.compile(r"(manana|fecha=|date=|day=|\d{4}-\d{2}-\d{2}|lunes|martes|miercoles|jueves|viernes|sabado|domingo)", re.I)

def get_session():
    if not hasattr(_LOCAL, "session"):
        s = requests.Session()
        s.mount("https://", requests.adapters.HTTPAdapter(16, 16))
        s.headers.update(HEADERS)
        _LOCAL.session = s
    return _LOCAL.session

def norm_txt(t):
    s = "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def cargar_alias(ruta="canales.txt"):
    try:
        with open(ruta, encoding="utf-8") as f:
            pares = [ln.strip().split("=", 1) for ln in f if ln.strip() and not ln.strip().startswith("#")]
        return {norm_txt(p[0]): p[-1].strip() for p in pares}
    except FileNotFoundError:
        return {}

def fmt_xmltv(dt):
    return (dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)).strftime("%Y%m%d%H%M%S %z")

def parse_dt(val):
    if val in (None, ""):
        return None
    if isinstance(val, (int, float)) or str(val).isdigit():
        n = float(val)
        return datetime.fromtimestamp(n / 1000 if n > 1e12 else n, tz=TZ)
    txt = str(val).strip()
    txt = txt[:-1] + "+00:00" if txt.endswith("Z") else txt
    try:
        dt = datetime.fromisoformat(txt)
        return dt if dt.tzinfo else dt.replace(tzinfo=TZ)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M"):
            try:
                return datetime.strptime(txt, fmt).replace(tzinfo=TZ)
            except ValueError:
                pass
    return None

def norm_url(val):
    if not val or not isinstance(val, str):
        return ""
    val = val.strip().replace("\\/", "/")
    return "https:" + val if val.startswith("//") else (val if val.startswith(("http://", "https://")) else urljoin(BASE_URL, val))

def pick(d, keys):
    return next((d[k] for k in keys if d.get(k) not in (None, "", [], {})), None)

def extraer_jsons(html_text):
    objs, dec = [], json.JSONDecoder()
    for raw in RE_SCRIPT.findall(html_text):
        if "channelId" not in raw:
            continue
        cands = [raw] + [lit.replace('\\"', '"').replace("\\\\", "\\") for lit in RE_ESC.findall(raw)]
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

def recorrer(nodo, ch_actual, progs):
    if isinstance(nodo, dict):
        ch_v = nodo.get("channelId")
        ch_actual = ch_v.strip() if isinstance(ch_v, str) and ch_v.strip() else ch_actual
        titulo, ini = pick(nodo, K_TITLE), parse_dt(pick(nodo, K_START))
        if isinstance(titulo, str) and titulo.strip() and ini:
            fin = parse_dt(pick(nodo, K_END)) or (ini + timedelta(minutes=30))
            desc, img, cat = pick(nodo, K_DESC), pick(nodo, K_IMG), pick(nodo, K_CAT)
            img = pick(img, ("url", "src", "vertical", "horizontal")) if isinstance(img, dict) else img
            cat = cat[0] if isinstance(cat, list) and cat else cat
            cat = pick(cat, ("name", "nombre", "label", "title")) if isinstance(cat, dict) else cat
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
                "channel_id": ch_p, "start": ini, "stop": fin, "title": titulo.strip(),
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

def urls_dias(html_text, url_base):
    soup, base, extras = BeautifulSoup(html_text, "lxml"), url_base.rstrip("/"), []
    for a in soup.select("a[href]"):
        dest = urljoin(url_base, a["href"].strip())
        if dest.rstrip("/") != base and dest.startswith(base) and RE_DIA.search(dest) and dest not in extras:
            extras.append(dest)
    return extras[:7]

def obtener_canales():
    alias = cargar_alias()
    r = get_session().get(BASE_URL, timeout=25)
    r.raise_for_status()
    soup, canales, pref = BeautifulSoup(r.text, "lxml"), {}, "Programación de "
    for a in soup.select("a[href]"):
        txt = a.get_text(" ", strip=True)
        if not txt.startswith(pref):
            continue
        nombre = txt.removeprefix(pref).strip()
        clave = norm_txt(nombre)
        if alias and clave not in alias:
            continue
        url = urljoin(BASE_URL, a["href"].strip())
        img = a.find("img") or (a.parent.find("img") if a.parent else None)
        logo = norm_url(img["src"]) if img and img.get("src") else ""
        canales[url] = {"channel_id": alias[clave] if alias else nombre, "fijado": bool(alias), "name": nombre, "url": url, "logo": logo}
    return list(canales.values())

def obtener_parrilla(canal):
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
    if ch_det and not canal.get("fijado"):
        canal["channel_id"] = ch_det
    vistos, limpios = set(), []
    for p in progs:
        clave = (p["start"], p["title"])
        if (not ch_det or not p["channel_id"] or p["channel_id"] == ch_det) and clave not in vistos:
            vistos.add(clave)
            limpios.append(p)
    limpios.sort(key=lambda x: x["start"])
    return canal, limpios

def construir_xmltv(resultados):
    tv, escritos = ET.Element("tv", {"generator-info-name": "tvguia-xmltv"}), set()
    for canal, _ in resultados:
        cid = canal["channel_id"]
        if cid not in escritos:
            escritos.add(cid)
            ch = ET.SubElement(tv, "channel", {"id": cid})
            ET.SubElement(ch, "display-name", {"lang": "es"}).text = canal["name"]
            if canal["logo"]:
                ET.SubElement(ch, "icon", {"src": canal["logo"]})
    for canal, progs in resultados:
        cid = canal["channel_id"]
        for p in progs:
            el = ET.SubElement(tv, "programme", {"start": fmt_xmltv(p["start"]), "stop": fmt_xmltv(p["stop"]), "channel": cid})
            ET.SubElement(el, "title", {"lang": "es"}).text = p["title"]
            for tag, key in (("sub-title", "subtitle"), ("desc", "desc"), ("category", "category")):
                if p[key]:
                    ET.SubElement(el, tag, {"lang": "es"}).text = p[key]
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

def main():
    canales = obtener_canales()
    print(f"Canales encontrados: {len(canales)}")
    resultados = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        for f in as_completed([pool.submit(obtener_parrilla, c) for c in canales]):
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
