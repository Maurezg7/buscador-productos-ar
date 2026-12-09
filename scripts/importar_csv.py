"""Importa el CSV de productos de YoBot al almacén. Uso: python -m scripts.importar_csv data/YoBot-productos-Salta.csv"""
import csv
import sys
from urllib.parse import urlparse

from app.almacen import CAL_CATALOGO, Almacen
from app.config import Settings
from app.text import parse_number

csv.field_size_limit(10**9)
_DISP = {"instock": "En stock", "outofstock": "Sin stock", "preorder": "Preventa"}


def dom(u: str) -> str:
    p = urlparse(u)
    d = p.netloc.lower().removeprefix("www.")
    # Un canal de WhatsApp no tiene dominio propio: se identifica con su ruta para no mezclar comercios
    partes = p.path.split("/")
    return f"{d}/channel/{partes[2]}" if d == "whatsapp.com" and len(partes) > 2 and partes[1] == "channel" and partes[2] else d


def main(path: str, provincia: str = "Salta"):
    a = Almacen(Settings().db_path)
    n: dict[str, int] = {}
    vistos = set()
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            d = dom(r.get("sitio") or r.get("producto_url") or "")
            if not d or not r.get("producto"):
                continue
            if d not in vistos:
                vistos.add(d)
                ev = r.get("evidencia_salta", "")
                # "Menciona Salta en el sitio" no prueba que el comercio esté en la provincia
                # La columna opcional tipo_ubicacion sirve para listas cargadas a mano de un comercio conocido
                local = ev.startswith("Ficha Google Maps") or ev.startswith("Teléfono") or r.get("tipo_ubicacion") == "local"
                a.guardar_comercio(dict(dominio=d, nombre=r.get("comercio", ""), tipo_ubicacion="local" if local else "desconocida", provincia=provincia if local else "",
                                        localidad=r.get("localidad", ""), evidencia=ev, plataforma=r.get("plataforma", ""), fuente="catálogo CSV"), commit=False)
            desc = r.get("descripcion_caracteristicas") or r.get("descripcion_web_referencia") or ""
            precio = parse_number(r.get("precio", ""))
            disp = (r.get("disponibilidad") or "").rsplit("/", 1)[-1].replace(" ", "").lower()
            e = a.guardar_producto(dict(
                url=r.get("producto_url", ""), nombre=r["producto"], descripcion=desc[:3000], atributos=r.get("atributos_variantes", "")[:1500], marca=r.get("marca", ""),
                sku=r.get("sku", ""), categoria=r.get("categoria", ""), precio=precio, moneda=r.get("moneda") or "ARS", disponibilidad=_DISP.get(disp, r.get("disponibilidad", "")),
                foto=r.get("foto_url", ""), dominio=d, comercio=r.get("comercio", ""), fecha_fuente=r.get("fecha_actualizacion_producto", ""), fuente="catálogo CSV",
                calidad=CAL_CATALOGO, verificado=1 if precio else 0), commit=False)
            n[e] = n.get(e, 0) + 1
            if sum(n.values()) % 20000 == 0:
                a.commit()
                print(n, flush=True)
    a.commit()
    print("Listo:", n, "| comercios:", len(vistos))


if __name__ == "__main__":
    main(*sys.argv[1:3])
