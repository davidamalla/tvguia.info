from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import gzip, re, threading, unicodedata
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import requests

BASE_URL = "https://tvguia.info"
TZ = ZoneInfo("Europe/Madrid")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; XMLTV-Builder/1.0)"}
_LOCAL = threading.local()

MESES = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12,
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5,
    "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9,
    "octubre": 10, "noviembre": 11, "diciembre": 12,
}
CATS = {
    "Entretenimiento", "Informativo", "Ficción", "Cine",
    "Deportes", "Música", "Documental", "Infantil",
}
RE_DIA_H2 = re.compile(
    r"(\d{1,2})\s+de\s+([a-záéíóú]+)",
    re.I,
)
RE_HORA = re.compile(r"(\d{2}):(\d{2})\s*[–-]\s*(\d{2}):(\d{2})")
RE_TEMP = re.compile(r"(Temporada\s+\d+(?:,\s*episodio\s+\d+)?)", re.I)

def get_session():
    if not hasattr(_LOCAL, "session"):
        s = requests.Session()
        s.mount("https://", requests.adapters.HTTPAdapter(16, 16))
        s.headers.update(HEADERS)
        _LOCAL.session = s
    return _LOCAL.session

def norm_txt(t):
    s = "".join(
        c for c in unicodedata.normalize("NFD", t.lower())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", s).strip()

def cargar_alias(ruta="canales.txt"):
    try:
        with open(ruta, encoding="utf-8") as f:
            pares = [
                ln.strip().split("=", 1)
                for ln in f
                if ln.strip() and not ln.strip().startswith("#")
            ]
        return {norm_txt(p[0]): p[-1].strip() for p in pares}
    except FileNotFoundError:
        return {}

def fmt_xmltv(dt):
    return dt.astimezone(TZ).strftime("%Y%m%d%H%M%S %z")

def fecha_desde_h2(texto, hoy):
    m = RE_DIA_H2.search(texto)
    if not m:
        return None
    dia = int(m.group(1))
    mes = MESES.get(norm_txt(m.group(2)))
    if not mes:
        return None
    anio = hoy.year
    if mes < hoy.month - 6:
        anio += 1
    elif mes > hoy.month + 6:
        anio -= 1
    try:
        return datetime(anio, mes, dia, tzinfo=TZ)
    except ValueError:
        return None

def obtener_canales():
    alias = cargar_alias()
    r = get_session().get(BASE_URL, timeout=25)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "lxml")
    canales, pref = {}, "Programación de "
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
        cid = alias[clave] if alias else nombre
        canales[url] = {
            "channel_id": cid,
            "name": nombre,
            "url": url,
            "logo": logo,
        }
    return list(canales.values())

def obtener_parrilla(canal):
    r = get_session().get(canal["url"], timeout=25)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "lxml")
    hoy = datetime.now(TZ).date()
    progs, vistos = [], set()
    fecha_actual = None

    for el in soup.find_all(["h2", "li"]):
        if el.name == "h2":
            f = fecha_desde_h2(el.get_text(" ", strip=True), hoy)
            if f:
                fecha_actual = f
            continue
        if not fecha_actual:
            continue
        txt = el.get_text(" ", strip=True)
        mh = RE_HORA.search(txt)
        if not mh:
            continue
        h1, m1, h2, m2 = map(int, mh.groups())
        ini = fecha_actual.replace(hour=h1, minute=m1)
        fin = fecha_actual.replace(hour=h2, minute=m2)
        if fin <= ini:
            fin += timedelta(days=1)

        img = el.find("img")
        icon = urljoin(BASE_URL, img["src"]) if img and img.get("src") else ""
        if icon and "/logos/ch/" in icon:
            icon = ""

        despues = txt[mh.end():].strip()
        despues = re.sub(
            r"^[·\s]*\d+\s*h(?:\s*\d+\s*min)?\s*|^[·\s]*\d+\s*min\s*",
            "",
            despues,
        ).strip()
        despues = re.sub(r"^En emisión\s+", "", despues).strip()

        cat = ""
        for c in CATS:
            if despues.endswith(c):
                cat = c
                despues = despues[: -len(c)].strip(" ·|")
                break

        sub = ""
        ms = RE_TEMP.search(despues)
        if ms:
            sub = ms.group(1).strip()
            titulo = despues[: ms.start()].strip()
            desc = despues[ms.end():].strip(" :·")
        else:
            partes = despues.split("  ", 1)
            titulo = partes[0].strip()
            desc = partes[1].strip() if len(partes) > 1 else ""

        clave = (ini, titulo)
        if titulo and clave not in vistos:
            vistos.add(clave)
            progs.append({
                "start": ini,
                "stop": fin,
                "title": titulo[:120],
                "subtitle": sub,
                "desc": desc,
                "icon": icon,
                "category": cat,
            })

    progs.sort(key=lambda x: x["start"])
    return canal, progs

def construir_xmltv(resultados):
    tv = ET.Element("tv", {"generator-info-name": "tvguia-xmltv"})
    escritos = set()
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
            if p["icon"]:
                ET.SubElement(el, "icon", {"src": p["icon"]})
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

