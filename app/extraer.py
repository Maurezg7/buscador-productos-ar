"""Descarga de páginas y extracción de productos publicados (JSON-LD y metadatos Open Graph)."""
import asyncio
import html as htmlmod
import ipaddress
import json
import re
import time
import urllib.robotparser
from urllib.parse import urljoin, urlparse

import httpx

from .text import parse_number

_LD = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_DISP = {"instock": "En stock", "outofstock": "Sin stock", "preorder": "Preventa", "soldout": "Sin stock", "limitedavailability": "Últimas unidades", "discontinued": "Discontinuado", "backorder": "A pedido"}


def dominio(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


def limpiar(s) -> str:
    return " ".join(htmlmod.unescape(_TAG.sub(" ", str(s or ""))).split())


def meta(h: str, prop: str) -> str:
    m = re.search(rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop)}["\'][^>]*content=["\']([^"\']*)', h, re.I) or re.search(
        rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']{re.escape(prop)}["\']', h, re.I
    )
    return htmlmod.unescape(m.group(1)).strip() if m else ""


def nodos_ld(h: str) -> list[dict]:
    out: list[dict] = []

    def walk(x):
        if isinstance(x, list):
            for y in x:
                walk(y)
        elif isinstance(x, dict):
            out.append(x)
            for k in ("@graph", "itemListElement", "item", "mainEntity", "hasVariant"):
                if k in x:
                    walk(x[k])

    for raw in _LD.findall(h):
        try:
            walk(json.loads(raw.strip(), strict=False))
        except ValueError:
            continue
    return out


def _tipo(n: dict, t: str) -> bool:
    v = n.get("@type")
    return t in v if isinstance(v, list) else v == t


def _oferta(o) -> dict:
    if isinstance(o, list):
        o = min((x for x in o if isinstance(x, dict)), key=lambda x: parse_number(str(x.get("price") or x.get("lowPrice") or "")) or 9e18, default={})
    if not isinstance(o, dict):
        return {}
    if isinstance(o.get("offers"), (list, dict)) and not o.get("price") and not o.get("lowPrice"):
        return _oferta(o["offers"])
    spec = o.get("priceSpecification")
    spec = spec[0] if isinstance(spec, list) and spec else spec
    precio = o.get("price") or o.get("lowPrice") or (spec.get("price") if isinstance(spec, dict) else None)
    disp = str(o.get("availability") or "").rsplit("/", 1)[-1].lower()
    return {"precio": parse_number(str(precio)) if precio not in (None, "") else None, "moneda": o.get("priceCurrency") or "ARS", "disponibilidad": _DISP.get(disp, "")}


def _nombre(x) -> str:
    return limpiar(x.get("name") if isinstance(x, dict) else x)


def _imagen(x, base: str) -> str:
    if isinstance(x, list):
        x = x[0] if x else ""
    if isinstance(x, dict):
        x = x.get("url") or x.get("contentUrl") or ""
    return urljoin(base, str(x)) if x else ""


def productos(h: str, url: str) -> list[dict]:
    """Productos publicados en una página. Solo datos presentes en la página; nada se completa por inferencia."""
    out = []
    for n in nodos_ld(h):
        if not (_tipo(n, "Product") or _tipo(n, "ProductGroup")) or not n.get("name"):
            continue
        of = _oferta(n.get("offers"))
        enlace = n.get("url") or (n["offers"].get("url") if isinstance(n.get("offers"), dict) else "")
        attrs = [f"{_nombre(p)}: {limpiar(p.get('value'))}" for p in n.get("additionalProperty", []) if isinstance(p, dict) and p.get("name") and p.get("value")] if isinstance(n.get("additionalProperty"), list) else []
        out.append(dict(
            nombre=_nombre(n), descripcion=limpiar(n.get("description"))[:3000], marca=_nombre(n.get("brand") or ""),
            sku=str(n.get("sku") or n.get("mpn") or n.get("gtin13") or ""), categoria=limpiar(n.get("category") if isinstance(n.get("category"), str) else ""),
            precio=of.get("precio"), moneda=of.get("moneda", "ARS"), disponibilidad=of.get("disponibilidad", ""),
            foto=_imagen(n.get("image"), url), url=urljoin(url, str(enlace)) if enlace else url,
            atributos="; ".join(attrs)[:1500],
        ))
    if out:
        vistos, unicos = set(), []
        for p in out:
            if (p["url"], p["nombre"]) not in vistos:
                vistos.add((p["url"], p["nombre"]))
                unicos.append(p)
        return unicos
    precio = meta(h, "product:price:amount") or meta(h, "og:price:amount")
    if precio and meta(h, "og:title"):
        disp = meta(h, "product:availability").replace(" ", "").lower()
        return [dict(
            nombre=limpiar(meta(h, "og:title")), descripcion=limpiar(meta(h, "og:description"))[:3000], marca=meta(h, "product:brand"), sku=meta(h, "product:retailer_item_id"),
            categoria=meta(h, "product:category"), precio=parse_number(precio), moneda=meta(h, "product:price:currency") or "ARS",
            disponibilidad=_DISP.get(disp, ""), foto=urljoin(url, meta(h, "og:image")) if meta(h, "og:image") else "", url=url, atributos="",
        )]
    return []


def direcciones(h: str) -> list[dict]:
    out = []
    for n in nodos_ld(h):
        a = n.get("address")
        for x in a if isinstance(a, list) else [a]:
            if isinstance(x, dict):
                out.append(x)
    return out


def nombre_sitio(h: str, url: str) -> str:
    for n in nodos_ld(h):
        if any(_tipo(n, t) for t in ("Organization", "Store", "LocalBusiness", "WebSite", "OnlineStore")) and n.get("name"):
            return _nombre(n)
    m = re.search(r"<title[^>]*>(.*?)</title>", h, re.S | re.I)
    return meta(h, "og:site_name") or (limpiar(m.group(1)).split("|")[-1].split(" - ")[-1].strip() if m else "") or dominio(url)


def texto_visible(h: str, limite: int = 200_000) -> str:
    h = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", h[:1_500_000], flags=re.S | re.I)
    return limpiar(h)[:limite]


async def es_publico(host: str) -> bool:
    """Solo se descargan sitios de internet: nunca direcciones privadas, locales o del propio servidor."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


class Descargador:
    """Cliente HTTP que respeta robots.txt, limita el ritmo por dominio y nunca lanza excepciones."""

    def __init__(self, client: httpx.AsyncClient, user_agent: str, pausa: float = 1.0, max_bytes: int = 2_500_000):
        self.client, self.ua, self.pausa, self.max_bytes = client, user_agent, pausa, max_bytes
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._ultimo: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _permitido(self, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = None
            try:
                r = await self.client.get(base + "/robots.txt", timeout=8)
                if r.status_code == 200 and "<html" not in r.text[:300].lower():
                    rp = urllib.robotparser.RobotFileParser()
                    rp.parse(r.text.splitlines())
            except httpx.HTTPError:
                pass
            self._robots[base] = rp
        rp = self._robots[base]
        return rp is None or rp.can_fetch(self.ua, url)

    async def get(self, url: str) -> str | None:
        try:
            for _ in range(5):
                texto, url = await self._get(url)
                if not url:
                    return texto
        except (httpx.HTTPError, ValueError, LookupError):
            pass
        return None

    async def _get(self, url: str) -> tuple[str | None, str]:
        """Devuelve (contenido, "") o (None, destino) si hay una redirección; cada destino se valida de nuevo."""
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not await es_publico(p.hostname or ""):
            return None, ""
        host = dominio(url)
        if not await self._permitido(url):
            return None, ""
        async with self._locks.setdefault(host, asyncio.Lock()):
            espera = self._ultimo.get(host, 0) + self.pausa - time.monotonic()
            if espera > 0:
                await asyncio.sleep(espera)
            self._ultimo[host] = time.monotonic()
            async with self.client.stream("GET", url, follow_redirects=False, timeout=15) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    return None, urljoin(url, r.headers["location"])
                if r.status_code != 200 or not any(t in r.headers.get("content-type", "") for t in ("html", "json", "xml")):
                    return None, ""
                buf = b""
                async for ch in r.aiter_bytes():
                    buf += ch
                    if len(buf) >= self.max_bytes:
                        break
                return buf.decode(r.encoding or "utf-8", "replace"), ""
