from pathlib import Path
import re
import unicodedata

RE_EXTINF = re.compile(r"^#?\s*EXTINF\s*:", re.I)
RE_TVG_ID = re.compile(r'tvg[-\s]+id\s*=\s*"([^"]+)"', re.I)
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

def nombre_para_tvguia(tvg_id: str) -> str:
    limpio = RE_DOMINIO.sub("", tvg_id.strip())
    limpio = RE_SUFIJOS.sub("", limpio).strip()
    return ALIAS_WEB.get(norm(limpio), limpio)

def generar_canales(ruta_m3u: str = "lista.m3u", salida: str = "canales.txt") -> None:
    archivo = Path(ruta_m3u)
    if not archivo.exists():
        encontrados = sorted(Path(".").glob("*.m3u*"))
        if not encontrados:
            raise FileNotFoundError("No se encontró ningún archivo .m3u en el repo.")
        archivo = encontrados[0]

    mapeo: dict[str, str] = {}
    for linea in archivo.read_text(encoding="utf-8", errors="ignore").splitlines():
        txt = linea.strip().replace("”", '"').replace("“", '"')
        if not RE_EXTINF.match(txt):
            continue
        m = RE_TVG_ID.search(txt)
        if not m:
            continue
        tvg_id = m.group(1).strip()
        if not tvg_id or tvg_id in mapeo:
            continue
        mapeo[tvg_id] = nombre_para_tvguia(tvg_id)

    lineas = [f"{web} = {tvg_id}" for tvg_id, web in mapeo.items()]
    Path(salida).write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print(f"Generado {salida} con {len(lineas)} canales únicos desde {archivo.name}")

if __name__ == "__main__":
    generar_canales()
