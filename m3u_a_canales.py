import html
import re
import unicodedata
from pathlib import Path
from urllib.request import Request, urlopen

URL_GUIA = "https://tvguia.info"
RE_BLOQUE = re.compile(r"(?:#?\s*EXTINF\s*:)([^\r\n]+)", re.I)
RE_TVG_ID = re.compile(r'tvg[-\s]+id\s*=\s*\\?"([^"\\]+)', re.I)
RE_SUFIJOS = re.compile(r"\s+(hd|fhd|uhd|4k|sd|hdr|hevc)$", re.I)
RE_DOMINIO = re.compile(r"\.(es|hn|us|cr)$", re.I)

ALIAS_WEB = {
    "24 horas": "24h",
    "tpa asturias": "TPA7",
    "el 33 catalunya": "33",
    "esport3 catalunya": "Esport 3",
    "la 7 murcia": "7 Región de Murcia",
    "la ocho mediterraneo": "La 8 Mediterráneo",
    "canal terres ebre": "Canal Terres de l'Ebre",
    "tac12": "TAC 12",
    "deutsche w": "DW Español",
    "dazn 1": "DAZN",
    "qello concerts": "Qello concerts",
}


def norm(texto: str) -> str:
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", sin_tildes).strip()


def cargar_catalogo_tvguia() -> dict[str, str]:
    req = Request(URL_GUIA, headers={"User-Agent": "Mozilla/5.0"})
    bruto = urlopen(req, timeout=20).read().decode("utf-8", "ignore")
    plano = html.unescape(re.sub(r"<[^>]+>", "\n", bruto))
    return {
        norm(nombre): nombre.strip()
        for nombre in re.findall(r"Programaci[oó]n de ([^\r\n<]+)", plano)
        if nombre.strip()
    }


def nombre_para_tvguia(tvg_id: str, catalogo: dict[str, str]) -> str | None:
    limpio = RE_DOMINIO.sub("", tvg_id.strip())
    limpio = RE_SUFIJOS.sub("", limpio).strip()
    candidato = ALIAS_WEB.get(norm(limpio), limpio)
    return catalogo.get(norm(candidato))


def generar_canales(ruta_m3u: str = "lista.m3u", salida: str = "canales.txt") -> None:
    archivo = Path(ruta_m3u)
    if not archivo.exists():
        encontrados = sorted(Path(".").glob("*.m3u*"))
        if not encontrados:
            raise FileNotFoundError("No se encontró ningún archivo .m3u en el repo.")
        archivo = encontrados[0]

    catalogo = cargar_catalogo_tvguia()
    crudo = archivo.read_text(encoding="utf-8", errors="ignore")
    crudo = crudo.replace("\r\n", "\n").replace("\r", "\n")
    crudo = re.sub(r"(?<!\n)(#?\s*EXTINF\s*:)", r"\n\1", crudo, flags=re.I)

    mapeo: dict[str, str] = {}
    for cabecera in RE_BLOQUE.findall(crudo):
        m = RE_TVG_ID.search(cabecera)
        if m:
            tvg_id = m.group(1).strip()
        elif "," in cabecera:
            tvg_id = cabecera.rsplit(",", 1)[-1].strip()
        else:
            continue

        if tvg_id and tvg_id not in mapeo:
            oficial = nombre_para_tvguia(tvg_id, catalogo)
            if oficial:
                mapeo[tvg_id] = oficial

    if not mapeo:
        raise SystemExit(f"0 canales coincidentes con tvguia.info en {archivo.name}")

    lineas = [f"{web} = {tvg_id}" for tvg_id, web in mapeo.items()]
    Path(salida).write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print(f"Generado {salida} con {len(lineas)} canales de tvguia.info desde {archivo.name}")


if __name__ == "__main__":
    generar_canales()
