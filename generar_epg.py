from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
import gzip, os, re, threading, time, unicodedata
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import requests

BASE, TZ = "https://tvguia.info", ZoneInfo("Europe/Madrid")
TMDB_BASE = "https://themoviedb.org"
TMDB_KEY = os.getenv("TMDB_API_KEY", "").strip()
HDR = {"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache", "Pragma": "no-cache"}
LOC, CACHE, CACHE_TMDB, LCK = threading.local(), {}, {}, threading.Lock()
FIJOS = [
    ("TPA Asturias", "/programacion-tpa-asturias/"), ("TVG2", "/programacion-tvg2/"),
    ("Punt 3 Vall Uixó", "/programacion-punt-3-vall-uixo/"), ("Canal Terres Ebre", "/programacion-canal-terres-de-l-ebre/"),
    ("M+ Cero", "/programacion-m-cero/"), ("Movistar Plus+ HD", "/programacion-movistar-plus/"),
    ("SyFy HD", "/programacion-syfy/"), ("SELEKT", "/programacion-selekt/"),
    ("Cine Español (Rakuten TV)", "/programacion-cine-espanol-rakuten-tv/"), ("ES3200001F1", "/programacion-bbc-earth/"),
    ("ESBC3900004ED", "/programacion-pocoyo/"), ("El Confidencial.es", "/programacion-el-confidencial/"),
    ("Canal Parlamento.es", "/programacion-canal-parlamento/"), ("Factoría de Ficción", "/programacion-fdf/"),
]
MES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12, "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
CATS = ("Entretenimiento", "Informativo", "Ficción", "Cine", "Deportes", "Música", "Documental", "Infantil")
SUB = ("Drama", "Comedia", "Thriller", "Suspense", "Acción", "Aventuras", "Romance", "Romántico", "Terror", "Ciencia ficción", "Fantasía", "Policíaco", "Crimen", "Misterio", "Histórico", "Bélico", "Western", "Animación", "Biografía", "Documental")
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
R_DIA, R_HR = re.compile(r"(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)", re.I), re.compile(r"(\d{2}):(\d{2})\s*[–-]\s*(\d{2}):(\d{2})")
R_TMP, R_G = re.compile(r"(Temporada\s+\d+(?:,\s*episodio\s+\d+)?)", re.I), re.compile(r"\b(" + "|".join(re.escape(g) for g in SUB) + r")\b", re.I)

def ses():
    if not hasattr(LOC, "s"):
        LOC.s = requests.Session()
        LOC.s.headers.update(HDR)
    return LOC.s

norm = lambda t: re.sub(r"\s+", " ", "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")).strip()

def _limpiar(m):
    return re.sub(r"\s*,\s*", ", ", re.sub(r"\s+", " ", (m.group(1) or m.group(2) or "").replace('"', ""))).strip(" ,") if m else ""

def extra_tmdb(tit, year=""):
    if not TMDB_KEY:
        return {}
    k = (norm(tit), year)
    with LCK:
        if k in CACHE_TMDB:
            return CACHE_TMDB[k]
    out = {}
    try:
        for tipo in ("movie", "tv"):
            params = {"api_key": TMDB_KEY, "query": tit, "language": "es-ES"}
            if year:
                params["year" if tipo == "movie" else "first_air_date_year"] = year
            r = ses().get(f"{TMDB_BASE}/search/{tipo}", params=params, timeout=8)
            res = r.json().get("results", []) if r.ok else []
            if not res:
                continue
            mid = res[0]["id"]
            det = ses().get(f"{TMDB_BASE}/{tipo}/{mid}", params={"api_key": TMDB_KEY, "language": "es-ES", "append_to_response": "credits"}, timeout=8).json()
            crew = det.get("credits", {}).get("crew", [])
            uniq = lambda xs: ", ".join(dict.fromkeys(x for x in xs if x))
            out = {
                "pre": uniq(x.get("name") for x in crew if x.get("job") == "Host"),
                "gui": uniq(x.get("name") for x in crew if x.get("job") in ("Screenplay", "Writer", "Story")),
                "mus": uniq(x.get("name") for x in crew if x.get("job") in ("Original Music Composer", "Music")),
                "pro": uniq(x.get("name") for x in crew if x.get("job") == "Producer"),
                "pda": uniq(x.get("name") for x in det.get("production_companies", [])),
            }
            break
    except Exception:
        pass
    with LCK:
        CACHE_TMDB[k] = out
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
            ma = re.search(r'"(?:age|ageRating|age_rating|calificacion|edad|certification|mpaa)"\s*:\s*"?(\+?\s*(?:0|7|12|13|16|18)|TP|NR\s*\d+)', t, re.I)
            ms = re.search(r'"(?:rating|score|nota|valoracion|puntuacion|imdb|imdbRating|vote_average|voteAverage|stars|rate)"\s*:\s*"?(\d(?:\.\d{1,2})?|10(?:\.0)?)"?', t, re.I)
            ag = re.sub(r"\s+", "", ma.group(1)).upper() if ma else ""
            ag = "TP" if ag in ("0", "+0") else (f"+{ag}" if ag.isdigit() else ag)
            sc = f"{round(float(ms.group(1)), 1)}/10" if ms and float(ms.group(1)) > 0 else ""
            gs = list(dict.fromkeys(g.capitalize() for g in R_G.findall(t)))[:3]
            d = {"y": my.group(1) if my else "", "a": ag, "s": sc, "g": gs}
            for _, cv, pat, mx in CAMPOS:
                d[cv] = _limpiar(re.search(rf'"(?:{pat})"\s*:\s*(?:"([^"]{{2,{mx}}})"|\[([^\]]{{2,{mx}}})\])', t, re.I))
            for cv, val in extra_tmdb(tit, d["y"]).items():
                if val and not d.get(cv):
                    d[cv] = val
    except Exception:
        pass
    with LCK:
        CACHE[k] = d
    return d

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
    soup, hoy = BeautifulSoup(ses().get(c["url"], params={"_ts": int(time.time())}, timeout=25).text, "lxml"), datetime.now(TZ).date()
    progs, vis, fch = [], set(), datetime(hoy.year, hoy.month, hoy.day, tzinfo=TZ)
    for el in soup.find_all(["h2", "h3", "li"]):
        if el.name in ("h2", "h3"):
            m = R_DIA.search(el.get_text(" ", strip=True))
            ms = MES.get(norm(m.group(2))) if m else None
            if ms:
                fch = datetime(hoy.year + (1 if ms < hoy.month - 6 else (-1 if ms > hoy.month + 6 else 0)), ms, int(m.group(1)), tzinfo=TZ)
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
        sub = ms.group(1) if ms else ""
        sin = (sin[:ms.start()] + " " + sin[ms.end():]).strip(" :·-") if ms else sin
        ex = buscar_meta(tit) if (not sub and (fin - ini).total_seconds() >= 4500) else {}
        yr, ag, sc = ex.get("y", ""), ex.get("a", ""), ex.get("s", "")
        eg = ex.get("g") or list(dict.fromkeys(m.capitalize() for m in R_G.findall(sin)))[:2]
        gs = (["Cine"] + [g for g in eg if g != "Cine"]) if ((not gs or gs == ["Ficción"]) and not sub and (fin - ini).total_seconds() >= 4500) else (eg if (gs == ["Ficción"] and eg) else gs)
        gt = ", ".join(gs)
        ag_vis = CIRC.get(ag, f"({ag})") if ag else ""
        cab = " | ".join(x for x in (gt, yr, ag_vis, f"★ {sc}" if sc else "") if x)
        pie = [f".{etq}: {ex[cv]}" for etq, cv, _, _ in CAMPOS if ex.get(cv)]
        ln = ([cab] if cab else []) + ([sin] if sin else []) + pie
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
            el = ET.SubElement(tv, "programme", {"start": ini.astimezone(TZ).strftime("%Y%m%d%H%M%S %z"), "stop": fin.astimezone(TZ).strftime("%Y%m%d%H%M%S %z"), "channel": c["channel_id"]})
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
