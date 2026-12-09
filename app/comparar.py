"""Relevancia, agrupación de publicaciones equivalentes y puntaje. Sin reglas por rubro."""
import re
from datetime import datetime, timezone

from . import geo
from .consulta import UNIDADES, Consulta, cumple
from .text import norm, norm_medidas

_RUIDO = set("de del la el los las con para y en x por a un una".split())


def texto_producto(p: dict) -> str:
    return norm_medidas(" ".join(str(p.get(k) or "") for k in ("nombre", "marca", "categoria", "atributos", "descripcion")))


def relevancia(c: Consulta, p: dict) -> float:
    """Fracción de términos de la consulta presentes; el nombre pesa el doble que la descripción."""
    if not c.terminos:
        return 0.0
    partes = lambda s: set(s.split()) | set(re.findall(r"\d+|[a-z]+", s))  # "16gb" también cuenta como "16" y "gb"
    nombre = partes(norm_medidas(f"{p.get('nombre', '')} {p.get('marca', '')}"))
    resto = partes(texto_producto(p))
    en = lambda t, s: t in s or (len(t) > 3 and any(x.startswith(t[:-1]) and abs(len(x) - len(t)) <= 2 for x in s))  # singular/plural
    return sum(1.0 if en(t, nombre) else 0.5 if en(t, resto) else 0.0 for t in c.terminos) / len(c.terminos)


def identidad(p: dict) -> tuple[frozenset, frozenset]:
    """Tokens con números (modelo, capacidad, talle) y palabras del nombre: dos variantes distintas nunca comparten los primeros."""
    txt = re.sub(r"\b(\d+) ([a-z]+)\b", lambda m: m.group(1) + m.group(2) if m.group(2) in UNIDADES else m.group(0), norm_medidas(f"{p.get('marca', '')} {p.get('nombre', '')}"))
    toks = [t for t in txt.split() if t not in _RUIDO]  # "16 gb" y "16gb" son la misma especificación
    return frozenset(t for t in toks if re.search(r"\d", t)), frozenset(t for t in toks if not re.search(r"\d", t))


def equivalentes(a: dict, b: dict) -> bool:
    (na, pa), (nb, pb) = identidad(a), identidad(b)
    mismo_sku = a.get("sku") and a.get("sku") == b.get("sku") and len(str(a["sku"])) >= 6
    if mismo_sku and a.get("marca") and norm(a["marca"]) == norm(b.get("marca", "")) and (na <= nb or nb <= na):
        return True
    if na != nb or not pa or not pb:
        return False
    j = len(pa & pb) / len(pa | pb)
    return j >= (0.6 if na else 0.8)


def agrupar(items: list[dict]) -> list[list[dict]]:
    grupos: list[list[dict]] = []
    for it in items:
        for g in grupos:
            if equivalentes(g[0], it):
                g.append(it)
                break
        else:
            grupos.append([it])
    return grupos


def _dias(fecha: str) -> int | None:
    try:
        d = datetime.fromisoformat(str(fecha).replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - (d if d.tzinfo else d.replace(tzinfo=timezone.utc))).days
    except ValueError:
        return None


def puntuar(c: Consulta, items: list[dict]) -> None:
    """Puntaje 0-100: coincidencia 45, ubicación 20, precio 20, disponibilidad 10, vigencia 5."""
    precios = sorted(i["precio"] for i in items if i.get("precio"))
    mediana = precios[len(precios) // 2] if precios else None
    for i in items:
        ok, total = cumple(c, texto_producto(i))
        i["requisitos_cumplidos"], i["requisitos_total"] = ok, total
        coincidencia = 0.6 * i["relevancia"] + 0.4 * (ok / total if total else 1)
        u = i["ubicacion"]
        ubic = (1.0 if geo.es_capital(u.get("localidad", ""), c.lugar) or not u.get("localidad") else 0.85) if u["tipo"] == geo.LOCAL else 0.5 if u["tipo"] == geo.NACIONAL else 0.2
        precio = 0.0 if not i.get("precio") else 0.5 if not mediana else max(0.0, min(1.0, 1 - (i["precio"] - precios[0]) / (2 * mediana)))
        disp = {"En stock": 1.0, "Últimas unidades": 0.9, "": 0.5, "Preventa": 0.4, "A pedido": 0.4}.get(i.get("disponibilidad", ""), 0.0)
        d = _dias(i.get("consultado") or "")
        vig = 1.0 if d is not None and d <= 7 else 0.6 if d is not None and d <= 90 else 0.2
        i["posible_desactualizado"] = d is None or d > 90
        i["puntaje"] = round(100 * (0.45 * coincidencia + 0.20 * ubic + 0.20 * precio + 0.10 * disp + 0.05 * vig) * (1.0 if i["verificado"] else 0.7), 1)
