from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import gzip, re, threading, time, unicodedata
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import requests

BASE, TZ = "https://tvguia.info", ZoneInfo("Europe/Madrid")
HDR = {"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache", "Pragma": "no-cache"}
LOC = threading.local()
FIJOS = [("TPA Asturias", "/programacion-tpa-asturias/"), ("TVG2", "/programacion-tvg2/"), ("Punt 3 Vall Uixó", "/programacion-punt-3-vall-uixo/"), ("Canal Terres Ebre", "/programacion-canal-terres-de-l-ebre/"), ("M+ Cero", "/programacion-m-cero/"), ("Movistar Plus+ HD", "/programacion-movistar-plus/"), ("SyFy HD", "/programacion-syfy/"), ("SELEKT", "/programacion-selekt/"), ("Cine Español (Rakuten TV)", "/programacion-cine-espanol-rakuten-tv/"), ("ES3200001F1", "/programacion-bbc-earth/"), ("ESBC3900004ED", "/programacion-pocoyo/"), ("El Confidencial.es", "/programacion-el-confidencial/"), ("Canal Parlamento.es", "/programacion-canal-parlamento/"), ("Factoría de Ficción", "/programacion-fdf/")]
MES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12, "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
CATS = ("Entretenimiento", "Informativo", "Ficción", "Cine", "Deportes", "Música", "Documental", "Infantil")
SUB = ("Drama", "Comedia", "Thriller", "Suspense", "Acción", "Aventuras", "Romance", "Romántico", "Terror", "Ciencia ficción", "Fantasía", "Policíaco", "Crimen", "Misterio", "Histórico", "Bélico", "Western", "Animación", "Biografía", "Documental")
R_DIA, R_HR = re.compile(r"(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)", re.I), re.compile(r"(\d{2}):(\d{2})\s*[–-]\s*(\d{2}):(\d{2})")
R_DUR, R_TMP = re.compile(r"^[·\s]*(?:\d+\s*h(?:\s*\d+\s*min)?|\d+\s*min)\s*", re.I), re.compile(r"(Temporada\s+\d+(?:,\s*episodio\s+\d+)?)", re.I)
R_YR, R_AG = re.compile(r"\b(19\d{2}|20[0-3]\d)\b"), re.compile(r"(?<!\d)(\+\s*(?:7|12|13|16|18)|TP|NR\s*(?:7|12|13|16|18))\b", re.I)
R_SC, R_G = re.compile(r"(?:★\s*|\"(?:rating|score|nota)\"\s*:\s*\"?)(\d(?:\.\d)?|10(?:\.0)?)\b", re.I), re.compile(r"\b(" + "|".join(re.escape(g) for g in SUB) + r")\b", re.I)

def ses():
    if not hasattr(LOC, "s"):
        LOC.s = requests.Session()
        LOC.s.headers.update(HDR)
    return LOC.s

norm = lambda t: re.sub(r"\s+", " ", "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")).strip()

def extraer_meta_pagina(html):
    limpio = html.replace("\\u0022", '"').replace('\\"', '"').replace("\\/", "/")
    if "John Landis" not in limpio and "Canal Hollywood" in limpio:
        print("APIS_DETECTADAS:", sorted(set(re.findall(r'["\'](/(?:api|ajax|ficha|programa|epg)[^"\'\s]{2,80})["\']', limpio, re.I)))[:10])
    meta = {}
    for m in re.finditer(r"\{[^{}]{20,2500}\}", limpio):
        b = m.group(0)
        mt = re.search(r'"(?:title|titulo|name|nombre|programa)"\s*:\s*"([^"]{2,90})"', b, re.I)
        if not mt:
            continue
        my = re.search(r'"(?:year|anio|año|releaseYear|fecha)"\s*:\s*"?(19\d{2}|20[0-3]\d)', b, re.I)
        ma = re.search(r'"(?:age|ageRating|calificacion|edad|ratingAge)"\s*:\s*"?(\+\s*(?:7|12|13|16|18)|TP|NR\s*\d+)', b, re.I)
        ms = re.search(r'"(?:rating|score|nota|valoracion|puntuacion|imdb)"\s*:\s*"?(\d(?:\.\d)?|10(?:\.0)?)\b', b, re.I)
        md = re.search(r'"(?:director|direccion|dir)"\s*:\s*"([^"]{2,120})"', b, re.I)
        mr = re.search(r'"(?:cast|reparto|actors|actores)"\s*:\s*(?:"([^"]{2,240})"|\[([^\]]{2,240})\])', b, re.I)
        mp = re.search(r'"(?:country|pais|nacionalidad)"\s*:\s*"([^"]{2,60})"', b, re.I)
        rep = (mr.group(1) or mr.group(2).replace('"', "")).strip() if mr else ""
        if any((my, ma, ms, md, rep, mp)):
            meta[norm(mt.group(1))] = {"y": my.group(1) if my else "", "a": re.sub(r"\s+", "", ma.group(1)).upper() if ma else "", "s": f"{ms.group(1)}/10" if ms else "", "dir": md.group(1).strip() if md else "", "rep": rep, "pai": mp.group(1).strip() if mp else ""}
    return meta

def canales():
    try:
        al = {norm(p[0]): p[-1].strip() for p in (x.strip().split("=", 1) for x in open("canales.txt", encoding="utf-8") if x.strip() and not x.startswith("#"))}
    except FileNotFoundError:
        al = {}
    soup, out = BeautifulSoup(ses().get(BASE, params={"_ts": int(time.time())}, timeout=25).text, "lxml"), {}
    for a in soup.select("a[href]"):
        tx = a.get_text(" ", strip=True)
        if tx.startswith("Programación de ") and (not al or norm(tx[16:]) in al):
            u, im = urljoin(BASE, a["href"].strip()), a.find("img") or (a.parent.find("img") if a.parent else None)
            out[u] = {"channel_id": al[norm(tx[16:])] if al else tx[16:].strip(), "name": tx[16:].strip(), "url": u, "logo": urljoin(BASE, im["src"]) if im and im.get("src") else ""}
    pid = {c["channel_id"]: c for c in out.values()}
    for cid, rt in FIJOS:
        pid[cid] = {**pid.get(cid, {"channel_id": cid, "name": cid, "logo": ""}), "url": urljoin(BASE, rt)}
    return list(pid.values())

def parrilla(c):
    html = ses().get(c["url"], params={"_ts": int(time.time())}, timeout=25).text
    meta_pag, soup, hoy = extraer_meta_pagina(html), BeautifulSoup(html, "lxml"), datetime.now(TZ).date()
    progs, vis, fch = [], set(), datetime(hoy.year, hoy.month, hoy.day, tzinfo=TZ)
    for el in soup.find_all(["h2", "h3", "li", "article"]):
        if el.name in ("h2", "h3"):
            m = R_DIA.search(el.get_text(" ", strip=True))
            ms = MES.get(norm(m.group(2))) if m else None
            if ms:
                fch = datetime(hoy.year + (1 if ms < hoy.month - 6 else (-1 if ms > hoy.month + 6 else 0)), ms, int(m.group(1)), tzinfo=TZ)
            continue
        full = " ".join(t for t in (re.sub(r"\s+", " ", s).strip() for s in el.stripped_strings) if t and t not in ("·", "|", "En emisión", "Plato fuerte"))
        mh = R_HR.search(full)
        if not mh:
            continue
        h1, m1, h2, m2 = map(int, mh.groups())
        ini, fin = fch.replace(hour=h1, minute=m1), fch.replace(hour=h2, minute=m2)
        fin = fin + timedelta(days=1) if fin <= ini else fin
        resto = R_DUR.sub("", full[mh.end():].strip()).strip(" ·|")
        gs = []
        for k in sorted(CATS, key=len, reverse=True):
            if resto == k or resto.endswith(f" {k}"):
                resto, gs = resto[:-len(k)].strip(" ·|"), [k]
                break
        if not resto:
            continue
        im = el.find("img")
        ic = "" if not (im and im.get("src")) or "/logos/ch/" in im["src"] else urljoin(BASE, im["src"])
        alt = re.sub(r"^Cartel de\s+", "", (im.get("alt") or "").strip(), flags=re.I) if im else ""
        tit = (alt if alt and len(alt) <= 90 else resto.split(". ", 1)[0])[:90]
        sin = resto[len(tit):].strip(" :·-") if resto.lower().startswith(tit.lower()) else resto
        ms = R_TMP.search(sin)
        sub = ms.group(1) if ms else ""
        sin = (sin[:ms.start()] + " " + sin[ms.end():]).strip(" :·-") if ms else sin
        raw = f"{sub} {sin} {el}"
        ma = R_YR.search(f"{sub} {sin}") or re.search(r'"(?:year|anio|releaseYear)"\s*:\s*"?(19\d{2}|20[0-3]\d)', raw, re.I)
        me = R_AG.search(raw) or re.search(r'"(?:age|ageRating|calificacion)"\s*:\s*"([^"]+)"', raw, re.I)
        mn = R_SC.search(raw)
        ex = meta_pag.get(norm(tit), {})
        yr = (ma.group(1) if ma else "") or ex.get("y", "")
        ag = (re.sub(r"\s+", "", me.group(1)).upper() if me else "") or ex.get("a", "")
        sc = (f"{mn.group(1)}/10" if mn else "") or ex.get("s", "")
        eg = list(dict.fromkeys(m.capitalize() for m in R_G.findall(sin)))[:2]
        gs = (["Cine"] + eg) if ((not gs or gs == ["Ficción"]) and not sub and (fin - ini).total_seconds() >= 4500) else (eg if (gs == ["Ficción"] and eg) else gs)
        gt = ", ".join(gs)
        pie = [f"{k}: {ex[v]}" for k, v in (("Dirección", "dir"), ("Reparto", "rep"), ("País", "pai")) if ex.get(v)]
        ln = ([f"Genre(s): {gt}", gt] if gt else []) + [x for x in (yr, ag, sc, sin) if x] + pie
        if tit and (ini, tit) not in vis:
            vis.add((ini, tit))
            progs.append((ini, fin, tit, sub, "\n".join(ln), ic, gs, yr, ag, sc))
    return c, sorted(progs, key=lambda x: x[0])

def main():
    cs = canales()
    with ThreadPoolExecutor(max_workers=12) as pool:
        res = [f.result() for f in as_completed([pool.submit(parrilla, c) for c in cs])]
    tv, esc = ET.Element("tv", {"generator-info-name": "tvguia-xmltv"}), set()
    for c, _ in sorted(res, key=lambda x: x[0]["channel_id"].lower()):
        if c["channel_id"] not in esc:
            esc.add(c["channel_id"])
            ch = ET.SubElement(tv, "channel", {"id": c["channel_id"]})
            ET.SubElement(ch, "display-name", {"lang": "es"}).text = c["name"]
            if c["logo"]:
                ET.SubElement(ch, "icon", {"src": c["logo"]})
    for c, ps in res:
        for ini, fin, tit, sub, desc, ic, gs, yr, ag, sc in ps:
            el = ET.SubElement(tv, "programme", {"start": ini.astimezone(TZ).strftime("%Y%m%d%H%M%S %z"), "stop": fin.astimezone(TZ).strftime("%Y%m%d%H%M%S %z"), "channel": c["channel_id"]})
            ET.SubElement(el, "title", {"lang": "es"}).text = tit
            if sub:
                ET.SubElement(el, "sub-title", {"lang": "es"}).text = sub
            if desc:
                ET.SubElement(el, "desc", {"lang": "es"}).text = desc
            for g in gs:
                ET.SubElement(el, "category", {"lang": "es"}).text = g
            if yr:
                ET.SubElement(el, "date").text = yr
            if ic:
                ET.SubElement(el, "icon", {"src": ic})
            if ag:
                ET.SubElement(ET.SubElement(el, "rating"), "value").text = ag
            if sc:
                ET.SubElement(ET.SubElement(el, "star-rating"), "value").text = sc
    ET.indent(tv, space="  ")
    data = ET.tostring(tv, encoding="utf-8", xml_declaration=True)
    with open("epg.xml", "wb") as f:
        f.write(data)
    with gzip.open("epg.xml.gz", "wb", compresslevel=6) as gz:
        gz.write(data)
    print(f"VERSION_NUEVA_OK | Canales: {len(cs)} | Emisiones: {sum(len(p) for _, p in res)}")

if __name__ == "__main__":
    main()

