from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import gzip, re, threading, time, unicodedata
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import requests

BASE_URL = "https://tvguia.info"
TZ = ZoneInfo("Europe/Madrid")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; XMLTV-Builder/1.0)", "Cache-Control": "no-cache", "Pragma": "no-cache"}
_LOCAL = threading.local()

URLS_FIJAS = [
    ("TPA Asturias", "/programacion-tpa-asturias/"),
    ("TVG2", "/programacion-tvg2/"),
    ("Punt 3 Vall Uixó", "/programacion-punt-3-vall-uixo/"),
    ("Canal Terres Ebre", "/programacion-canal-terres-de-l-ebre/"),
    ("M+ Cero", "/programacion-m-cero/"),
    ("Movistar Plus+ HD", "/programacion-movistar-plus/"),
    ("SyFy HD", "/programacion-syfy/"),
    ("SELEKT", "/programacion-selekt/"),
    ("Cine Español (Rakuten TV)", "/programacion-cine-espanol-rakuten-tv/"),
    ("ES3200001F1", "/programacion-bbc-earth/"),
    ("ESBC3900004ED", "/programacion-pocoyo/"),
    ("El Confidencial.es", "/programacion-el-confidencial/"),
    ("Canal Parlamento.es", "/programacion-canal-parlamento/"),
    ("Factoría de Ficción", "/programacion-fdf/"),
]

MESES = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12,
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5,
    "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9,
    "octubre": 10, "noviembre": 11, "diciembre": 12,
}
CATS = {"Entretenimiento", "Informativo", "Ficción", "Cine", "Deportes", "Música", "Documental", "Infantil"}
RE_DIA = re.compile(r"(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)", re.I)
RE_HORA = re.compile(r"(\d{2}):(\d{2})\s*[–-]\s*(\d{2}):(\d{2})")
RE_DUR = re.compile(r"^[·\s]*\d+\s*h(?:\s*\d+\s*min)?\s*|^[·\s]*\d+\s*min\s*", re.I)
RE_TEMP = re.compile(r"(Temporada\s+\d+(?:,\s*episodio\s+\d+(?::[^.\n]+)?)?)", re.I)
RE_ANIO = re.compile(r"\b(19\d{2}|20[0-3]\d)\b")
RE_EDAD = re.compile(r"(?<!\d)(\+\s*(?:7|12|13|16|18)|TP|NR\s*(?:7|12|13|16|18))\b", re.I)
RE_NOTA = re.compile(r"\b(\d(?:\.\d)?|10(?:\.0)?)\s*/\s*10\b")

def get_session():
    if not hasattr(_LOCAL, "session"):
        s = requests.Session()
        s.mount("https://", requests.adapters.HTTPAdapter(16, 16))
        s.headers.update(HEADERS)
        _LOCAL.session = s
    return _LOCAL.session

def norm_txt(t):
    return re.sub(r"\s+", " ", "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")).strip()

def cargar_alias(ruta="canales.txt"):
    try:
        with open(ruta, encoding="utf-8") as f:
            pares = [ln.strip().split("=", 1) for ln in f if ln.strip() and not ln.strip().startswith("#")]
        return {norm_txt(p[0]): p[-1].strip() for p in pares}
    except FileNotFoundError:
        return {}

def fecha_desde_h2(texto, hoy):
    m = RE_DIA.search(texto)
    mes = MESES.get(norm_txt(m.group(2))) if m else None
    if not mes:
        return None
    anio = hoy.year + (1 if mes < hoy.month - 6 else (-1 if mes > hoy.month + 6 else 0))
    try:
        return datetime(anio, mes, int(m.group(1)), tzinfo=TZ)
    except ValueError:
        return None

def obtener_canales():
    alias = cargar_alias()
    r = get_session().get(BASE_URL, params={"_ts": int(time.time())}, timeout=25)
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
        logo = urljoin(BASE_URL, img["src"]) if img and img.get("src") else ""
        canales[url] = {"channel_id": alias[clave] if alias else nombre, "name": nombre, "url": url, "logo": logo}
    por_id = {c["channel_id"]: c for c in canales.values()}
    for cid, ruta in URLS_FIJAS:
        por_id[cid] = {**por_id.get(cid, {"channel_id": cid, "name": cid, "logo": ""}), "url": urljoin(BASE_URL, ruta)}
    return list(por_id.values())

def obtener_parrilla(canal):
    r = get_session().get(canal["url"], params={"_ts": int(time.time())}, timeout=25)
    r.raise_for_status()
    soup, hoy = BeautifulSoup(r.text, "lxml"), datetime.now(TZ).date()
    progs, vistos = [], set()
    fecha = datetime(hoy.year, hoy.month, hoy.day, tzinfo=TZ)
    for el in soup.find_all(["h2", "h3", "li", "article"]):
        if el.name in ("h2", "h3"):
            fecha = fecha_desde_h2(el.get_text(" ", strip=True), hoy) or fecha
            continue
        trozos = [t for t in (re.sub(r"\s+", " ", s).strip() for s in el.stripped_strings) if t and t not in ("·", "|", "En emisión", "Plato fuerte")]
        mh = RE_HORA.search(" ".join(trozos))
        if not mh:
            continue
        h1, m1, h2, m2 = map(int, mh.groups())
        ini, fin = fecha.replace(hour=h1, minute=m1), fecha.replace(hour=h2, minute=m2)
        fin = fin + timedelta(days=1) if fin <= ini else fin
        img = el.find("img")
        icon = urljoin(BASE_URL, img["src"]) if img and img.get("src") else ""
        icon = "" if "/logos/ch/" in icon else icon
        utiles, paso = [], False
        for t in trozos:
            if not paso:
                if RE_HORA.search(t):
                    paso = True
                    resto = RE_DUR.sub("", RE_HORA.split(t)[-1].strip()).strip()
                    if resto:
                        utiles.append(resto)
            elif not RE_DUR.fullmatch(t):
                utiles.append(t)
        generos = []
        while utiles and (utiles[-1] in CATS or ("," in utiles[-1] and len(utiles[-1]) <= 36 and not utiles[-1].endswith("."))):
            for g in reversed([x.strip() for x in utiles.pop().split(",") if x.strip()]):
                if g not in generos:
                    generos.insert(0, g)
        if not utiles:
            continue
        titulo, sub, sin_items = utiles[0][:120], "", []
        for it in utiles[1:]:
            if not sub and RE_TEMP.search(it):
                sub = it
            else:
                sin_items.append(it)
        sinopsis = " ".join(sin_items).strip()
        meta = f"{sub} {sinopsis}"
        m_a, m_e, m_n = RE_ANIO.search(meta), RE_EDAD.search(meta), RE_NOTA.search(meta)
        anio = m_a.group(1) if m_a else ""
        edad = re.sub(r"\s+", "", m_e.group(1)).upper() if m_e else ""
        nota = f"{m_n.group(1)}/10" if m_n else ""
        g_txt = ", ".join(generos)
        lineas = ([f"Genre(s): {g_txt}", g_txt] if g_txt else []) + [x for x in (anio, edad, nota, sinopsis) if x]
        if titulo and (ini, titulo) not in vistos:
            vistos.add((ini, titulo))
            progs.append({"start": ini, "stop": fin, "title": titulo, "subtitle": sub, "desc": "\n".join(lineas), "icon": icon, "categories": generos, "year": anio, "age": edad, "score": nota})
    progs.sort(key=lambda x: x["start"])
    return canal, progs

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
            el = ET.SubElement(tv, "programme", {"start": p["start"].astimezone(TZ).strftime("%Y%m%d%H%M%S %z"), "stop": p["stop"].astimezone(TZ).strftime("%Y%m%d%H%M%S %z"), "channel": cid})
            ET.SubElement(el, "title", {"lang": "es"}).text = p["title"]
            for tag, key in (("sub-title", "subtitle"), ("desc", "desc")):
                if p[key]:
                    ET.SubElement(el, tag, {"lang": "es"}).text = p[key]
            for cat in p["categories"]:
                ET.SubElement(el, "category", {"lang": "es"}).text = cat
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
    vacios = [c["name"] for c, p in resultados if not p]
    print(f"Canales sin emisiones ({len(vacios)}): {', '.join(vacios)}")
    print(f"Generado epg.xml y epg.xml.gz con {sum(len(p) for _, p in resultados)} emisiones")

if __name__ == "__main__":
    main()
