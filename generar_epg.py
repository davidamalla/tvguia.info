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
LOC, CACHE, LCK = threading.local(), {}, threading.Lock()
FIJOS = [("TPA Asturias", "/programacion-tpa-asturias/"), ("TVG2", "/programacion-tvg2/"), ("Punt 3 Vall Uixó", "/programacion-punt-3-vall-uixo/"), ("Canal Terres Ebre", "/programacion-canal-terres-de-l-ebre/"), ("M+ Cero", "/programacion-m-cero/"), ("Movistar Plus+ HD", "/programacion-movistar-plus/"), ("SyFy HD", "/programacion-syfy/"), ("SELEKT", "/programacion-selekt/"), ("Cine Español (Rakuten TV)", "/programacion-cine-espanol-rakuten-tv/"), ("ES3200001F1", "/programacion-bbc-earth/"), ("ESBC3900004ED", "/programacion-pocoyo/"), ("El Confidencial.es", "/programacion-el-confidencial/"), ("Canal Parlamento.es", "/programacion-canal-parlamento/"), ("Factoría de Ficción", "/programacion-fdf/")]
MES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12, "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
CATS = {"Entretenimiento", "Informativo", "Ficción", "Cine", "Deportes", "Música", "Documental", "Infantil"}
SUBGEN = ("Drama", "Comedia", "Thriller", "Suspense", "Acción", "Aventuras", "Romance", "Romántico", "Terror", "Ciencia ficción", "Fantasía", "Policíaco", "Crimen", "Misterio", "Histórico", "Bélico", "Western", "Animación", "Biografía", "Documental")
R_DIA, R_HORA = re.compile(r"(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)", re.I), re.compile(r"(\d{2}):(\d{2})\s*[–-]\s*(\d{2}):(\d{2})")
R_DUR, R_TMP = re.compile(r"^[·\s]*\d+\s*h(?:\s*\d+\s*min)?\s*|^[·\s]*\d+\s*min\s*", re.I), re.compile(r"(Temporada\s+\d+(?:,\s*episodio\s+\d+)?)", re.I)
R_YR, R_AGE = re.compile(r"\b(19\d{2}|20[0-3]\d)\b"), re.compile(r"(?<!\d)(\+\s*(?:7|12|13|16|18)|TP|NR\s*(?:7|12|13|16|18))\b", re.I)
R_SC, R_SC2 = re.compile(r"\b(\d(?:\.\d)?|10(?:\.0)?)\s*/\s*10\b"), re.compile(r"\b([1-9]\.\d|10\.0)\b")
R_GEN = re.compile(r"\b(" + "|".join(re.escape(g) for g in SUBGEN) + r")\b", re.I)

def ses():
    if not hasattr(LOC, "s"):
        s = requests.Session()
        s.mount("https://", requests.adapters.HTTPAdapter(16, 16))
        s.headers.update(HDR)
        LOC.s = s
    return LOC.s

def norm(t):
    return re.sub(r"\s+", " ", "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")).strip()

def alias_map():
    try:
        with open("canales.txt", encoding="utf-8") as f:
            return {norm(p[0]): p[-1].strip() for p in (x.strip().split("=", 1) for x in f if x.strip() and not x.startswith("#"))}
    except FileNotFoundError:
        return {}

def parse_h2(txt, hoy):
    m = R_DIA.search(txt)
    mes = MES.get(norm(m.group(2))) if m else None
    yr = hoy.year + (1 if mes and mes < hoy.month - 6 else (-1 if mes and mes > hoy.month + 6 else 0))
    try:
        return datetime(yr, mes, int(m.group(1)), tzinfo=TZ) if mes else None
    except ValueError:
        return None

def ficha(url):
    with LCK:
        if url in CACHE:
            return CACHE[url]
    d = {}
    try:
        r = ses().get(url, timeout=12)
        if r.ok:
            t = re.sub(r"\s+", " ", BeautifulSoup(r.text, "lxml").get_text(" ", strip=True))
            ma, me, mn = R_YR.search(t), R_AGE.search(t), R_SC.search(t) or R_SC2.search(t)
            gs = list(dict.fromkeys(mg.capitalize() for mg in R_GEN.findall(t[:1200])))[:3]
            d = {"y": ma.group(1) if ma else "", "a": re.sub(r"\s+", "", me.group(1)).upper() if me else "", "s": f"{mn.group(1)}/10" if mn else "", "g": gs}
    except Exception:
        pass
    with LCK:
        CACHE[url] = d
    return d

def canales():
    al, r = alias_map(), ses().get(BASE, params={"_ts": int(time.time())}, timeout=25)
    r.raise_for_status()
    soup, out = BeautifulSoup(r.text, "lxml"), {}
    for a in soup.select("a[href]"):
        tx = a.get_text(" ", strip=True)
        if tx.startswith("Programación de "):
            nm, cl = tx[16:].strip(), norm(tx[16:].strip())
            if not al or cl in al:
                u, im = urljoin(BASE, a["href"].strip()), a.find("img") or (a.parent.find("img") if a.parent else None)
                out[u] = {"channel_id": al[cl] if al else nm, "name": nm, "url": u, "logo": urljoin(BASE, im["src"]) if im and im.get("src") else ""}
    pid = {c["channel_id"]: c for c in out.values()}
    for cid, rt in FIJOS:
        pid[cid] = {**pid.get(cid, {"channel_id": cid, "name": cid, "logo": ""}), "url": urljoin(BASE, rt)}
    return list(pid.values())

def parrilla(c):
    r = ses().get(c["url"], params={"_ts": int(time.time())}, timeout=25)
    r.raise_for_status()
    soup, hoy = BeautifulSoup(r.text, "lxml"), datetime.now(TZ).date()
    progs, vis, fch = [], set(), datetime(hoy.year, hoy.month, hoy.day, tzinfo=TZ)
    for el in soup.find_all(["h2", "h3", "li", "article"]):
        if el.name in ("h2", "h3"):
            fch = parse_h2(el.get_text(" ", strip=True), hoy) or fch
            continue
        tzs = [t for t in (re.sub(r"\s+", " ", s).strip() for s in el.stripped_strings) if t and t not in ("·", "|", "En emisión", "Plato fuerte")]
        mh = R_HORA.search(" ".join(tzs))
        if not mh:
            continue
        h1, m1, h2, m2 = map(int, mh.groups())
        ini, fin = fch.replace(hour=h1, minute=m1), fch.replace(hour=h2, minute=m2)
        fin = fin + timedelta(days=1) if fin <= ini else fin
        im = el.find("img")
        ic = urljoin(BASE, im["src"]) if im and im.get("src") else ""
        ic = "" if "/logos/ch/" in ic else ic
        alt = re.sub(r"^Cartel de\s+", "", (im.get("alt") or "").strip(), flags=re.I) if im else ""
        ut, ok = [], False
        for t in tzs:
            if not ok and R_HORA.search(t):
                ok, rs = True, R_DUR.sub("", R_HORA.split(t)[-1].strip()).strip()
                ut += [rs] if rs else []
            elif ok and not R_DUR.fullmatch(t):
                ut.append(t)
        gs = []
        while ut and (ut[-1] in CATS or ("," in ut[-1] and len(ut[-1]) <= 36 and not ut[-1].endswith("."))):
            gs = [g for g in (x.strip() for x in ut.pop().split(",") if x.strip()) if g not in gs] + gs
        for k in sorted(CATS, key=len, reverse=True):
            if ut and ut[-1].endswith(f" {k}"):
                ut[-1], gs = ut[-1][:-len(k)].strip(" ·|"), ([k] if k not in gs else []) + gs
                break
        if not ut:
            continue
        ut = [alt, ut[0][len(alt):].strip(" :·-")] + ut[1:] if alt and ut[0].startswith(alt) and len(ut[0]) > len(alt) else ut
        tit, sub, si = (alt or ut[0])[:120], "", []
        for it in (x for x in ut[1:] if x):
            if not sub and R_TMP.search(it):
                sub = it
            else:
                si.append(it)
        sin = " ".join(si).strip()
        mt = f"{sub} {sin}"
        ma, me, mn = R_YR.search(mt), R_AGE.search(mt), R_SC.search(mt)
        yr, ag, sc = (ma.group(1) if ma else ""), (re.sub(r"\s+", "", me.group(1)).upper() if me else ""), (f"{mn.group(1)}/10" if mn else "")
        if not (yr and ag and sc) or gs == ["Ficción"]:
            af = el.find("a", href=True)
            hf = af["href"].strip() if af else ""
            if hf and not hf.startswith("#") and "/programacion-" not in hf:
                ex = ficha(urljoin(BASE, hf))
                yr, ag, sc = yr or ex.get("y", ""), ag or ex.get("a", ""), sc or ex.get("s", "")
                gs = ([g for g in gs if g != "Ficción"] + [g for g in ex["g"] if g not in gs]) if ex.get("g") else gs
        gt = ", ".join(gs)
        ln = ([f"Genre(s): {gt}", gt] if gt else []) + [x for x in (yr, ag, sc, sin) if x]
        if tit and (ini, tit) not in vis:
            vis.add((ini, tit))
            progs.append((ini, fin, tit, sub, "\n".join(ln), ic, gs, yr, ag, sc))
    progs.sort(key=lambda x: x[0])
    return c, progs

def xmltv(res):
    tv, esc = ET.Element("tv", {"generator-info-name": "tvguia-xmltv"}), set()
    for c, _ in res:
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
    open("epg.xml", "wb").write(data)
    with gzip.open("epg.xml.gz", "wb", compresslevel=6) as gz:
        gz.write(data)

def main():
    cs = canales()
    print(f"Canales encontrados: {len(cs)}")
    res = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        for f in as_completed([pool.submit(parrilla, c) for c in cs]):
            try:
                res.append(f.result())
            except Exception as e:
                print(f"Error en canal: {e}")
    res.sort(key=lambda x: x[0]["channel_id"].lower())
    xmltv(res)
    vac = [c["name"] for c, p in res if not p]
    print(f"Canales sin emisiones ({len(vac)}): {', '.join(vac)}")
    print(f"Generado epg.xml y epg.xml.gz con {sum(len(p) for _, p in res)} emisiones")

if __name__ == "__main__":
    main()
