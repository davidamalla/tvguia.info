from datetime import datetime
import xml.etree.ElementTree as ET
import requests

tv = ET.Element("tv", {"generator-info-name": "epg-tvguia"})

channel = ET.SubElement(tv, "channel", {"id": "la-1.es"})
ET.SubElement(channel, "display-name").text = "La 1"

# Sustituye esta parte por la lectura del HTML o del JSON de cada canal
programas = [
    ("20261229145500 +0100", "20261229153000 +0100", "Telediario 1"),
    ("20261229153000 +0100", "20261229160000 +0100", "Deportes 1"),
]

for start, stop, title in programas:
    prog = ET.SubElement(
        tv,
        "programme",
        {"start": start, "stop": stop, "channel": "la-1.es"},
    )
    ET.SubElement(prog, "title", {"lang": "es"}).text = title

ET.indent(tv, space="  ")
ET.ElementTree(tv).write("epg.xml", encoding="utf-8", xml_declaration=True)
