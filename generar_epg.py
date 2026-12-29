from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import gzip
import re
import time
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests

BASE_URL = "https://tvguia.info"
TZ = ZoneInfo("Europe/Madrid")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; XMLTV-Builder/1.0)"}


def formatear_fecha_xmltv(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    else:
        dt = dt.astimezone(TZ)
    return dt.strftime("%Y%m%d%H%M%S %z")


def obtener_canales(session: requests.Session) -> list[dict]:
    resp = session.get(BASE_URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    canales = {}
    for a in soup.select("a[href]"):
        href = a.get("href", "").strip()
        texto = a.get_text(" ", strip=True)
        if not texto.startswith("Programación de "):
            continue

        nombre = texto.removeprefix("Programación de ").strip()
        url = urljoin(BASE_URL, href)
        slug = re.sub(r"[^a-z0-9]+", "-", nombre.lower()).strip("-")
        img = a.find("img") or (a.parent.find("img") if a.parent else None)
        logo = urljoin(BASE_URL, img["src"]) if img and img.get("src") else ""

        canales[slug] = {
            "id": f"{slug}.es",
            "name": nombre,
            "url": url,
            "logo": logo,
        }

    return list(canales.values())


def obtener_parrilla_canal(canal: dict) -> tuple[dict, list[dict]]:
    time.sleep(0.15)
    resp = requests.get(canal["url"], headers=HEADERS, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # Ajusta estos selectores al HTML o sustituye la petición por el endpoint JSON
    # que veas en DevTools -> Red -> Fetch/XHR al abrir un canal en tvguia.info.
    programas = []
    for nodo in soup.select("[data-start][data-stop]"):
        titulo = nodo.select_one(".title, h3, h4")
        if not titulo:
            continue
        desc = nodo.select_one(".desc, .synopsis, p")
        img = nodo.select_one("img")
        cat = nodo.select_one(".category, .genre")

        programas.append(
            {
                "start": datetime.fromisoformat(nodo["data-start"]),
                "stop": datetime.fromisoformat(nodo["data-stop"]),
                "title": titulo.get_text(" ", strip=True),
                "desc": desc.get_text(" ", strip=True) if desc else "",
                "icon": urljoin(BASE_URL, img["src"]) if img and img.get("src") else "",
                "category": cat.get_text(" ", strip=True) if cat else "",
            }
        )

    return canal, programas


def construir_xmltv(resultados: list[tuple[dict, list[dict]]]) -> None:
    tv = ET.Element("tv", {"generator-info-name": "tvguia-xmltv"})

    for canal, _ in resultados:
        ch = ET.SubElement(tv, "channel", {"id": canal["id"]})
        ET.SubElement(ch, "display-name", {"lang": "es"}).text = canal["name"]
        if canal["logo"]:
            ET.SubElement(ch, "icon", {"src": canal["logo"]})

    for canal, programas in resultados:
        for p in programas:
            prog = ET.SubElement(
                tv,
                "programme",
                {
                    "start": formatear_fecha_xmltv(p["start"]),
                    "stop": formatear_fecha_xmltv(p["stop"]),
                    "channel": canal["id"],
                },
            )
            ET.SubElement(prog, "title", {"lang": "es"}).text = p["title"]
            if p["desc"]:
                ET.SubElement(prog, "desc", {"lang": "es"}).text = p["desc"]
            if p["category"]:
                ET.SubElement(prog, "category", {"lang": "es"}).text = p["category"]
            if p["icon"]:
                ET.SubElement(prog, "icon", {"src": p["icon"]})

    ET.indent(tv, space="  ")
    xml_bytes = ET.tostring(tv, encoding="utf-8", xml_declaration=True)

    with open("epg.xml", "wb") as f:
        f.write(xml_bytes)
    with gzip.open("epg.xml.gz", "wb", compresslevel=6) as gz:
        gz.write(xml_bytes)


def main() -> None:
    with requests.Session() as session:
        canales = obtener_canales(session)

    resultados = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futuros = [pool.submit(obtener_parrilla_canal, c) for c in canales]
        for fut in as_completed(futuros):
            try:
                resultados.append(fut.result())
            except Exception as exc:
                print(f"Error en canal: {exc}")

    resultados.sort(key=lambda item: item[0]["name"].lower())
    construir_xmltv(resultados)


if __name__ == "__main__":
    main()
