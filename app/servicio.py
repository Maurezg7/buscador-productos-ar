"""Orquesta la búsqueda: catálogo propio, búsqueda web cuando hace falta, extracción, comparación y guardado."""
import asyncio
import re
from collections import Counter

import httpx

from . import comparar, extraer, geo
from .almacen import CAL_WEB, CAL_WEB_NO_VERIFICADO, Almacen, ahora
from .config import Settings
from .consulta import Consulta, interpretar, legible
from .proveedores import Proveedor, Resultado
from .text import norm, price_in_text

# Sitios que no son tiendas o que el proyecto excluye (Facebook Marketplace: precios sin actualizar)
EXCLUIDOS = re.compile(r"(^|\.)(facebook|instagram|youtube|tiktok|pinterest|twitter|x|wikipedia|linkedin|reddit)\.(com|org)$")
_AHORA = re.compile(r"\b(hoy|ahora|actual(es|izado)?|ultimo precio|en este momento)\b")
REL_MIN = 0.6


class Buscador:
    def __init__(self, cfg: Settings, almacen: Almacen, proveedor: Proveedor, client: httpx.AsyncClient):
        self.cfg, self.almacen, self.proveedor, self.client = cfg, almacen, proveedor, client
        self.descargador = extraer.Descargador(client, cfg.user_agent)

    # --- armado de resultados ---
    def _ubicacion(self, comercio: dict | None, c: Consulta) -> dict:
        if not comercio:
            return {"tipo": geo.DESCONOCIDA, "localidad": "", "evidencia": ""}
        tipo = comercio.get("tipo_ubicacion") or geo.DESCONOCIDA
        if tipo == geo.LOCAL and norm(comercio.get("provincia") or "") != norm(c.lugar.provincia):
            # Local de otra provincia: para quien busca acá no es un comercio local
            return {"tipo": geo.DESCONOCIDA, "localidad": "", "evidencia": f"Comercio de {comercio.get('provincia')}; no se verificó si envía"}
        return {"tipo": tipo, "localidad": comercio.get("localidad") or "", "evidencia": comercio.get("evidencia") or ""}

    def _item(self, p: dict, comercio: dict | None, c: Consulta) -> dict:
        return dict(
            nombre=p.get("nombre", ""), marca=p.get("marca") or "", sku=p.get("sku") or "", categoria=p.get("categoria") or "",
            descripcion=(p.get("descripcion") or "")[:600], atributos=p.get("atributos") or "",
            precio=p.get("precio") if p.get("precio") not in ("", None) else None, moneda=p.get("moneda") or "ARS",
            disponibilidad=p.get("disponibilidad") or "", comercio=p.get("comercio") or (comercio or {}).get("nombre") or p.get("dominio", ""),
            url=p.get("url", ""), foto=p.get("foto") or "", ubicacion=self._ubicacion(comercio, c),
            verificado=bool(p.get("verificado")), fuente=p.get("fuente") or "", consultado=p.get("consultado") or ahora(),
            fecha_publicada=p.get("fecha_fuente") or "", relevancia=round(comparar.relevancia(c, p), 2),
        )

    # --- búsqueda web ---
    def _consultas_web(self, c: Consulta, ronda: int) -> list[str]:
        nucleo, lugar = c.nucleo(), c.lugar
        if ronda == 0:
            return [f"{nucleo} precio {lugar.texto()}", f"{nucleo} comprar tienda online {lugar.provincia}"]
        corto = legible(" ".join(dict.fromkeys(([c.marca] if c.marca else []) + c.terminos[:2] + c.requisitos_texto)))
        return [f"{nucleo} precio Argentina envío", f"{corto} comprar {lugar.capital}"]

    async def _clasificar(self, dom: str, h: str, url: str, c: Consulta) -> dict:
        conocido = self.almacen.comercio(dom)
        if conocido and conocido["tipo_ubicacion"] != geo.DESCONOCIDA:
            return conocido
        tipo, loc, evid = geo.clasificar(extraer.texto_visible(h), extraer.direcciones(h), c.lugar)
        nombre = extraer.nombre_sitio(h, url)
        if tipo != geo.LOCAL:  # la dirección suele estar en la portada o el pie del sitio
            portada = await self.descargador.get(f"https://{dom}/")
            if portada:
                t2, l2, e2 = geo.clasificar(extraer.texto_visible(portada), extraer.direcciones(portada), c.lugar)
                if t2 == geo.LOCAL or tipo == geo.DESCONOCIDA:
                    tipo, loc, evid = t2, l2, e2
                nombre = extraer.nombre_sitio(portada, f"https://{dom}/") or nombre
        com = dict(dominio=dom, nombre=nombre, tipo_ubicacion=tipo, provincia=c.lugar.provincia if tipo == geo.LOCAL else "", localidad=loc, evidencia=evid, fuente="búsqueda web")
        self.almacen.guardar_comercio(com)
        return self.almacen.comercio(dom) or com

    async def _procesar(self, r: Resultado, c: Consulta, stats: Counter) -> list[dict]:
        dom = extraer.dominio(r.url)
        if EXCLUIDOS.search(dom) or "marketplace" in r.url:
            return []
        h = await self.descargador.get(r.url)
        if not h:
            stats["paginas_sin_acceso"] += 1
            return []
        nuevo = self.almacen.comercio(dom) is None
        com = await self._clasificar(dom, h, r.url, c)
        stats["comercios_nuevos"] += nuevo
        items = []
        ps = extraer.productos(h, r.url)
        for p in ps[:60]:
            p.update(dominio=dom, comercio=com.get("nombre") or dom, fuente="web", calidad=CAL_WEB, verificado=1 if p.get("precio") else 0)
            if comparar.relevancia(c, p) > 0:
                stats["productos_" + {"nuevo": "nuevos", "actualizado": "actualizados", "conservado": "conservados"}[self.almacen.guardar_producto(p, commit=False)]] += 1
                items.append(self._item(p, com, c))
        if not ps:
            # Sin ficha legible: el precio del resumen del buscador queda como dato no verificado
            p = dict(nombre=r.titulo, descripcion=r.resumen, precio=price_in_text(r.resumen) or price_in_text(r.titulo), moneda="ARS", url=r.url, dominio=dom,
                     comercio=com.get("nombre") or dom, fuente="web (resumen del buscador)", calidad=CAL_WEB_NO_VERIFICADO, verificado=0)
            # Si ya hay un dato mejor y vigente de esa publicación, el resumen no lo reemplaza
            if p["precio"] and comparar.relevancia(c, p) >= REL_MIN and self.almacen.guardar_producto(p, commit=False) != "conservado":
                # Si completó una ficha existente, se devuelve esa ficha con su foto y sus atributos, más el texto del resumen
                ficha = self.almacen.producto(p["url"], p["nombre"])
                if ficha and ficha["descripcion"] != p["descripcion"]:
                    ficha["descripcion"] = f"{p['descripcion']} {ficha['descripcion'] or ''}".strip()
                items.append(self._item(ficha or p, com, c))
        return items

    async def _web(self, c: Consulta, ronda: int, vistos: set[str], avisos: list[str], stats: Counter) -> list[dict]:
        resultados: list[Resultado] = []
        for q in self._consultas_web(c, ronda)[: max(0, self.cfg.max_web_queries - stats["busquedas_web"])]:
            stats["busquedas_web"] += 1
            try:
                resultados += await self.proveedor.buscar(self.client, q, 10)
            except (httpx.HTTPError, ValueError, KeyError) as e:
                avisos.append(f"La búsqueda web falló ({self.proveedor.nombre}: {type(e).__name__}); se muestran solo datos del catálogo.")
                break
        pend = []
        for r in resultados:
            if r.url not in vistos and len(pend) < self.cfg.max_pages:
                vistos.add(r.url)
                pend.append(r)
        lotes = await asyncio.gather(*(self._procesar(r, c, stats) for r in pend), return_exceptions=True)
        self.almacen.commit()
        return [i for lote in lotes if isinstance(lote, list) for i in lote]

    # --- punto de entrada ---
    async def buscar(self, texto: str, ubicacion: str = "", precio_min: float | None = None, precio_max: float | None = None,
                     web: str = "auto", limite: int = 10, usar_cache: bool = True) -> dict:
        c = interpretar(texto, self.cfg.default_provincia, ubicacion)
        c.precio_min = precio_min if precio_min is not None else c.precio_min
        c.precio_max = precio_max if precio_max is not None else c.precio_max
        marcas = self.almacen.marcas()
        c.marca = next((m for m in [" ".join(c.terminos[i:i + 2]) for i in range(len(c.terminos) - 1)] + c.terminos if m in marcas), "")
        clave = f"{c.clave()}|{web}|{limite}"
        if not c.terminos:
            return {"consulta": texto, "resultados": [], "alternativas": [], "avisos": ["No se reconoció ningún producto en la consulta."]}
        pide_actualidad = bool(_AHORA.search(norm(texto)))
        if usar_cache and not (pide_actualidad and web == "auto") and (hit := self.almacen.cache_get(clave, self.cfg.cache_ttl_min * 60)):
            self.almacen.registrar_consulta(c.clave(), texto, ubicacion, False)
            return {**hit, "desde_cache": True}

        avisos: list[str] = []
        stats: Counter = Counter()
        items = {}
        for row in self.almacen.buscar([x for t in c.terminos for x in legible(t).split(",")]):  # el índice guarda "2,5" como "2" y "5"
            it = self._item(row, row if row.get("tipo_ubicacion") else None, c)
            items[(it["url"], norm(it["nombre"]))] = it
        buenos = self._filtrar(c, list(items.values()))[0]

        hay_web = self.proveedor.nombre != "ninguno"
        usar_web = web == "si" or (web == "auto" and (len(buenos) < self.cfg.min_catalog_hits or pide_actualidad))
        if usar_web and not hay_web:
            avisos.append("La búsqueda web no está configurada; se muestran solo datos del catálogo.")
        elif usar_web:
            vistos: set[str] = set()
            for ronda in (0, 1):
                for it in await self._web(c, ronda, vistos, avisos, stats):
                    items[(it["url"], norm(it["nombre"]))] = it
                buenos = self._filtrar(c, list(items.values()))[0]
                if len(buenos) >= self.cfg.min_catalog_hits or stats["busquedas_web"] >= self.cfg.max_web_queries:
                    break

        principales, parciales = self._filtrar(c, list(items.values()))
        comparar.puntuar(c, principales + parciales)
        c.categoria = next((k for k, _ in Counter(i["categoria"] for i in principales if i["categoria"]).most_common(1)), "")
        if not principales:
            avisos.append("No se encontraron publicaciones confiables que cumplan todo lo pedido." + (" Se listan alternativas parecidas." if parciales else ""))
        if any(not i["verificado"] for i in principales[:limite]):
            avisos.append("Hay resultados con precio no verificado: confirmarlo en el enlace antes de informarlo.")
        out = {
            "consulta": texto,
            "interpretacion": {"terminos": [legible(t) for t in c.terminos], "marca": c.marca, "categoria_detectada": c.categoria, "requisitos": [legible(t) for t in c.requisitos_texto],
                               "precio_min": c.precio_min, "precio_max": c.precio_max, "ubicacion": c.lugar.texto()},
            "resultados": self._grupos(principales)[:limite],
            "alternativas": self._grupos(parciales)[: max(0, limite - len(principales))],
            "busqueda_web": {"usada": bool(stats["busquedas_web"]), "proveedor": self.proveedor.nombre, **stats},
            "avisos": avisos, "consultado": ahora(), "desde_cache": False,
        }
        self.almacen.cache_set(clave, out)
        self.almacen.registrar_consulta(c.clave(), texto, ubicacion, bool(stats["busquedas_web"]))
        return out

    def _filtrar(self, c: Consulta, items: list[dict]) -> tuple[list[dict], list[dict]]:
        """Separa lo que cumple todo lo pedido de lo que solo se parece. Lo que está fuera de precio se descarta."""
        principales, parciales = [], []
        for i in items:
            if i["relevancia"] < REL_MIN:
                continue
            p = i["precio"]
            if p is not None and i["moneda"] == "ARS" and ((c.precio_max and p > c.precio_max) or (c.precio_min and p < c.precio_min)):
                continue
            ok, total = comparar.cumple(c, comparar.texto_producto(i))
            # El primer término nombra el producto: si solo aparece en la descripción suele ser un accesorio o repuesto
            es_el_producto = comparar.relevancia(Consulta(c.original, terminos=c.terminos[:1]), {"nombre": i["nombre"], "categoria": i["categoria"]}) > 0
            sin_precio = p is None and (c.precio_max or c.precio_min)  # no se sabe si entra en el presupuesto
            (principales if ok == total and i["relevancia"] >= 0.8 and es_el_producto and i["moneda"] == "ARS" and not sin_precio else parciales).append(i)
        return principales, parciales

    @staticmethod
    def _grupos(items: list[dict]) -> list[dict]:
        grupos = []
        for g in comparar.agrupar(sorted(items, key=lambda i: -i["puntaje"])):
            mejor, precios = g[0], [i["precio"] for i in g if i["precio"]]
            grupos.append({**mejor, "ofertas_equivalentes": len(g), "precio_desde": min(precios) if precios else None,
                           "otras_ofertas": [{k: i[k] for k in ("comercio", "precio", "moneda", "url", "disponibilidad", "ubicacion", "verificado", "consultado", "puntaje")} for i in g[1:6]]})
        return sorted(grupos, key=lambda x: -x["puntaje"])

    async def actualizar_frecuentes(self, n: int) -> list[dict]:
        """Repite con búsqueda web las consultas más pedidas, para mantener precios al día."""
        out = []
        for q in self.almacen.consultas_frecuentes(n):
            r = await self.buscar(q["texto"], q["ubicacion"] or "", web="si", usar_cache=False)
            out.append({"consulta": q["texto"], "resultados": len(r["resultados"]), **r["busqueda_web"]})
        return out
