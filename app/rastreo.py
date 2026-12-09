"""Índice propio: recorre el catálogo de un comercio conocido y actualiza productos y precios. No usa buscadores."""
import json
import re
from urllib.parse import urljoin

from . import extraer
from .almacen import CAL_WEB, Almacen

_PROD_URL = re.compile(r"/(productos?|products?|p|item|articulo|tienda|shop)/[^/?#]+", re.I)


def _precio(v, divisor=1.0):
    try:
        return float(v) / divisor if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


async def _shopify(d: extraer.Descargador, base: str, tope: int) -> list[dict]:
    out = []
    for pg in range(1, tope // 250 + 2):
        raw = await d.get(f"{base}/products.json?limit=250&page={pg}")
        try:
            ps = json.loads(raw)["products"] if raw else []
        except (ValueError, KeyError, TypeError):
            break
        if not ps:
            break
        for p in ps:
            v = (p.get("variants") or [{}])[0]
            out.append(dict(nombre=p.get("title", ""), descripcion=extraer.limpiar(p.get("body_html"))[:3000], marca=p.get("vendor", ""), sku=v.get("sku") or "",
                            categoria=p.get("product_type", ""), precio=_precio(v.get("price")), moneda="ARS",
                            disponibilidad="En stock" if any(x.get("available") for x in p.get("variants", [])) else "Sin stock",
                            foto=(p.get("images") or [{}])[0].get("src", ""), url=f"{base}/products/{p.get('handle')}", fecha_fuente=p.get("updated_at", ""),
                            atributos="; ".join(f"{o.get('name')}: {', '.join(o.get('values', []))}" for o in p.get("options", []) if o.get("name") != "Title")))
    return out[:tope]


async def _woo(d: extraer.Descargador, base: str, tope: int) -> list[dict]:
    out = []
    for pg in range(1, tope // 100 + 2):
        raw = await d.get(f"{base}/wp-json/wc/store/products?per_page=100&page={pg}")
        try:
            ps = json.loads(raw) if raw else []
        except ValueError:
            break
        if not isinstance(ps, list) or not ps:
            break
        for p in ps:
            pr = p.get("prices") or {}
            out.append(dict(nombre=extraer.limpiar(p.get("name")), descripcion=extraer.limpiar(p.get("description") or p.get("short_description"))[:3000],
                            marca="", sku=p.get("sku") or "", categoria=", ".join(extraer.limpiar(c.get("name")) for c in p.get("categories", [])),
                            precio=_precio(pr.get("price"), 10 ** int(pr.get("currency_minor_unit") or 0)), moneda=pr.get("currency_code") or "ARS",
                            disponibilidad="En stock" if p.get("is_in_stock") else "Sin stock", foto=(p.get("images") or [{}])[0].get("src", ""), url=p.get("permalink", ""),
                            atributos="; ".join(f"{a.get('name')}: {', '.join(t.get('name', '') for t in a.get('terms', []))}" for a in p.get("attributes", []))))
    return out[:tope]


async def _sitemap(d: extraer.Descargador, base: str, tope: int) -> list[dict]:
    urls, cola, vistos = [], [f"{base}/sitemap.xml"], set()
    while cola and len(vistos) < 15 and len(urls) < tope:
        sm = cola.pop(0)
        vistos.add(sm)
        xml = await d.get(sm) or ""
        locs = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", xml)
        if "<sitemapindex" in xml:
            cola += sorted((u for u in locs if u not in vistos), key=lambda u: "product" not in u.lower())
        else:
            urls += [u for u in locs if _PROD_URL.search(u)]
    out = []
    for u in dict.fromkeys(urls[:tope]):
        h = await d.get(u)
        if h:
            out += [p for p in extraer.productos(h, u)[:1]]
    return out


async def rastrear(d: extraer.Descargador, almacen: Almacen, dominio: str, tope: int = 300) -> dict:
    """Actualiza el catálogo de un comercio. Prueba las API públicas de la plataforma y después el sitemap."""
    base = f"https://{dominio}"
    c = almacen.comercio(dominio) or {}
    metodo, ps = "", []
    for nombre, fn in (("shopify", _shopify), ("woocommerce", _woo), ("sitemap", _sitemap)):
        ps = await fn(d, base, tope)
        if ps:
            metodo = nombre
            break
    n = {"nuevo": 0, "actualizado": 0, "conservado": 0}
    for p in ps:
        p["url"] = urljoin(base, p.get("url") or "")
        n[almacen.guardar_producto({**p, "dominio": dominio, "comercio": c.get("nombre") or dominio, "fuente": "web", "calidad": CAL_WEB, "verificado": 1 if p.get("precio") else 0}, commit=False)] += 1
    almacen.commit()
    almacen.marcar_revision(dominio)
    return {"dominio": dominio, "metodo": metodo or "sin catálogo legible", "productos": len(ps), **n}
