from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import gzip, re, threading, time, unicodedata
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import requests

BASE, TZ = "https://tvguia.info", ZoneInfo("Europe/Madrid")
SPARQL_URL = "https://" + "query.wikidata.org" + "/sparql"
WD_API = "https://" + "www.wikidata.org" + "/w/api.php"
HDR = {"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache", "Pragma": "no-cache"}
WD_HDR = {"User-Agent": "tvguia-xmltv/1.0 (https://github.com)"}
LOC, CACHE, CACHE_WD, LCK, WD_SEM = threading.local(), {}, {}, threading.Lock(), threading.Semaphore(2)
FIJOS = [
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
MES = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12,
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}
CATS = ("Entretenimiento", "Informativo", "Ficción", "Cine", "Deportes", "Música", "Documental", "Infantil")
SUB = (
    "Drama", "Comedia", "Thriller", "Suspense", "Acción", "Aventuras", "Romance", "Romántico",
    "Terror", "Ciencia ficción", "Fantasía", "Policíaco", "Crimen", "Misterio", "Histórico",
    "Bélico", "Western", "Animación", "Biografía", "Documental",
)
CIRC = {"+7": "⑦", "+12": "⑫", "+13": "⑬", "+16": "⑯", "+18": "⑱", "TP": "ⓉⓅ"}
CAMPOS = [
    ("País", "pai", r"country|countries|pais|paises|nacionalidad", 80),
    ("Presenta", "pre", r"presenter|presenters|host|hosts|presenta|presentador|presentadora", 150),
    ("Dirección", "dir", r"director|directors|direccion", 150),
    ("Reparto", "rep", r"cast|reparto|actors|actores|starring", 260),
    ("Guion", "gui", r"guion", 180),
    ("Música", "mus", r"musica", 180),
    ("Producción", "pro", r"produccion", 180),
    ("Productora", "pda", r"productora", 180),
]
R_DIA = re.compile(r"(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)", re.I)
R_HR = re.compile(r"(\d{2}):(\d{2})\s*[–-]\s*(\d{2}):(\d{2})")
R_TMP = re.compile(r"(Temporada\s+\d+(?:,\s*episodio\s+\d+)?)", re.I)
R_G = re.compile(r"\b(" + "|".join(re.escape(g) for g in SUB) + r")\b", re.I)


def ses():
    if not hasattr(LOC, "s"):
        LOC.s = requests.Session()
        LOC.s.headers.update(HDR)
    return LOC.s


norm = lambda t: re.sub(
    r"\s+",
    " ",
    "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn"),
).strip()


def _limpiar(m):
    return (
        re.sub(r"\s*,\s*", ", ", re.sub(r"\s+", " ", (m.group(1) or m.group(2) or "").replace('"', ""))).strip(" ,")
        if m
        else ""
    )


def extra_wikidata(tit, year=""):
    k = (norm(tit), year)
    with LCK:
        if k in CACHE_WD:
            return CACHE_WD[k]
    out = {}
    try:
        with WD_SEM:
            sr = ses().get(
                WD_API,
                params={
                    "action": "wbsearchentities",
                    "search": tit,
                    "language": "es",
                    "uselang": "es",
                    "format": "json",
                    "limit": 5,
                },
                headers=WD_HDR,
                timeout=8,
            )
            hits = sr.json().get("search", []) if sr.ok else []
            qid = next((h["id"] for h in hits if not year or year in h.get("description", "")), hits[0]["id"] if hits else "")
            if qid:
                q = (
                    "SELECT ?prop (GROUP_CONCAT(DISTINCT ?lbl; separator=' | ') AS ?vals) WHERE { "
                    "VALUES (?prop ?p) { ('pre' wdt:P371) ('gui' wdt:P58) ('mus' wdt:P86) ('pro' wdt:P162) ('pda' wdt:P272) } "
                    f"wd:{qid} ?p ?ent . ?ent rdfs:label ?lbl . FILTER(LANG(?lbl) IN ('es','en')) }} GROUP BY ?prop"
                )
                r = ses().get(
                    SPARQL_URL,
                    params={"query": q, "format": "json"},
                    headers={**WD_HDR, "Accept": "application/sparql-results+json"},
                    timeout=10,
                )
                if r.ok:
                    for b in r.json().get("results", {}).get("bindings", []):
                        cv, vals = b["prop"]["value"], [x.strip() for x in b["vals"]["value"].split("|") if x.strip()]
                        if vals:
                            out[cv] = ", ".join(dict.fromkeys(vals))[:180]
    except Exception:
        pass
    with LCK:
        CACHE_WD[k] = out
    return out


def buscar_meta(tit):
    k = norm(tit)
    with LCK:
        if k in CACHE:
            return CACHE[k]
    d = {}
    try:
        r = ses().get(f"{BASE}/api/epg/search", params={"q": tit}, timeout=8)
        if r.ok and r.text.strip().startswith(("{", "[")):
            t = r.text
            my = re.search(r'"(?:year|anio|año|releaseYear|release_year)"\s*:\s*"?(19\d{2}|20[0-3]\d)', t, re.I)
            ma = re.search(
                r'"(?:age|ageRating|age_rating|calificacion|edad|certification|mpaa)"\s*:\s*"?(\+?\s*(?:0|7|12|13|16|18)|TP|NR\s*\d+)',
                t,
                re.I,
            )
            ms = re.search(
                r'"(?:rating|score|nota|valoracion|puntuacion|imdb|imdbRating|vote_average|voteAverage|stars|rate)"\s*:\s*"?(\d(?:\.\d{1,2})?|10(?:\.0)?)"?',
                t,
                re.I,
            )
            ag = re.sub(r"\s+", "", ma.group(1)).upper() if ma else ""
            ag = "TP" if ag in ("0", "+0") else (f"+{ag}" if ag.isdigit() else ag)
            sc = f"{round(float(ms.group(1)), 1)}/10" if ms and float(ms.group(1)) > 0 else ""
            d = {
                "y": my.group(1) if my else "",
                "a": ag,
                "s": sc,
                "g": list(dict.fromkeys(g.capitalize() for g in R_G.findall(t)))[:3],
            }
            for _, cv, pat, mx in CAMPOS:
                d[cv] = _limpiar(re.search(rf'"(?:{pat})"\s*:\s*(?:"([^"]{{2,{mx}}})"|\[([^\]]{{2,{mx}}})\])', t, re.I))
            for cv, val in extra_wikidata(tit, d["y"]).items():
                if val and not d.get(cv):
                    d[cv] = val
    except Exception:
        pass
    with LCK:
        CACHE[k] = d
    return d


def canales():
    try:
        with open("canales.txt", encoding="utf-8") as f:
            al = {
                norm(p[0]): p[-1].strip()
                for p in (
                    x.strip().split("=", 1)
                    for x in f
                    if x.strip() and not x.startswith("#") and "=" in x
                )
            }
    except FileNotFoundError:
        return []
    if not al:
        return []
    soup = BeautifulSoup(ses().get(BASE, params={"_ts": int(time.time())}, timeout=25).text, "lxml")
    pid = {}
    for a in soup.select("a[href]"):
        tx = a.get_text(" ", strip=True)
        if tx.startswith("Programación de "):
            clave = norm(tx[16:])
            if clave in al:
                cid = al[clave]
                im = a.find("img") or (a.parent.find("img") if a.parent else None)
                pid[cid] = {
                    "channel_id": cid,
                    "name": tx[16:].strip(),
                    "url": urljoin(BASE, a["href"].strip()),
                    "logo": urljoin(BASE, im["src"]) if im and im.get("src") else "",
                }
    for nombre_fijo, rt in FIJOS:
        clave = norm(nombre_fijo)
        if clave in al:
            cid = al[clave]
            pid[cid] = {
                **pid.get(cid, {"channel_id": cid, "name": nombre_fijo, "logo": ""}),
                "url": urljoin(BASE, rt),
            }
    return list(pid.values())


def parrilla(c):
    soup = BeautifulSoup(ses().get(c["url"], params={"_ts": int(time.time())}, timeout=25).text, "lxml")
    hoy = datetime.now(TZ).date()
    progs, vis, fch = [], set(), datetime(hoy.year, hoy.month, hoy.day, tzinfo=TZ)
    for el in soup.find_all(["h2", "h3", "li"]):
        if el.name in ("h2", "h3"):
            m = R_DIA.search(el.get_text(" ", strip=True))
            ms = MES.get(norm(m.group(2))) if m else None
            if ms:
                fch = datetime(
                    hoy.year + (1 if ms < hoy.month - 6 else (-1 if ms > hoy.month + 6 else 0)),
                    ms,
                    int(m.group(1)),
                    tzinfo=TZ,
                )
            continue
        mh = R_HR.search(el.get_text(" ", strip=True))
        if not mh:
            continue
        h1, m1, h2, m2 = map(int, mh.groups())
        ini, fin = fch.replace(hour=h1, minute=m1), fch.replace(hour=h2, minute=m2)
        fin = fin + timedelta(days=1) if fin <= ini else fin
        im = el.find("img")
        ic = "" if not (im and im.get("src")) or "/logos/ch/" in im["src"] else urljoin(BASE, im["src"])
        pt = el.select_one("p.font-semibold")
        tit = (pt.get_text(" ", strip=True) if pt else "")[:100]
        if not tit:
            continue
        ps = el.select_one("p.line-clamp-2")
        sin = ps.get_text(" ", strip=True) if ps else ""
        sp = el.find("span", string=lambda s: s and s.strip() in CATS)
        gs = [sp.get_text(strip=True)] if sp else []
        ms = R_TMP.search(sin)
        sub, sin = (ms.group(1), (sin[:ms.start()] + " " + sin[ms.end():]).strip(" :·-")) if ms else ("", sin)
        ex = buscar_meta(tit) if (not sub and (fin - ini).total_seconds() >= 4500) else {}
        yr, ag, sc = ex.get("y", ""), ex.get("a", ""), ex.get("s", "")
        eg = ex.get("g") or list(dict.fromkeys(m.capitalize() for m in R_G.findall(sin)))[:2]
        gs = (
            (["Cine"] + [g for g in eg if g != "Cine"])
            if ((not gs or gs == ["Ficción"]) and not sub and (fin - ini).total_seconds() >= 4500)
            else (eg if (gs == ["Ficción"] and eg) else gs)
        )
        gt = ", ".join(gs)
        cab = " | ".join(x for x in (gt, yr, CIRC.get(ag, f"({ag})") if ag else "", f"★ {sc}" if sc else "") if x)
        ln = ([cab] if cab else []) + ([sin] if sin else []) + [f".{etq}: {ex[cv]}" for etq, cv, _, _ in CAMPOS if ex.get(cv)]
        if (ini, tit) not in vis:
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
            el = ET.SubElement(
                tv,
                "programme",
                {
                    "start": ini.astimezone(TZ).strftime("%Y%m%d%H%M%S %z"),
                    "stop": fin.astimezone(TZ).strftime("%Y%m%d%H%M%S %z"),
                    "channel": c["channel_id"],
                },
            )
            ET.SubElement(el, "title", {"lang": "es"}).text = tit
            for tg, val in (("sub-title", sub), ("desc", desc)):
                if val:
                    ET.SubElement(el, tg, {"lang": "es"}).text = val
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
