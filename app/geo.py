"""Datos geográficos (provincias, capitales, prefijos, localidades) y clasificación de comercios."""
import json
import re
from dataclasses import dataclass
from pathlib import Path

from .text import norm

_DATA = json.loads((Path(__file__).parent.parent / "data" / "provincias.json").read_text(encoding="utf-8"))

LOCAL = "local"
NACIONAL = "nacional_con_envio"
DESCONOCIDA = "desconocida"

_ENVIO = re.compile(r"envios? (gratis )?a todo el pais|enviamos a todo|envios a toda (la )?argentina|llegamos a todo el pais")


@dataclass
class Lugar:
    provincia: str
    localidad: str = ""  # vacío = toda la provincia

    @property
    def capital(self) -> str:
        return _DATA[self.provincia]["capital"]

    @property
    def prefijo(self) -> str:
        return _DATA[self.provincia]["prefijo"]

    def texto(self) -> str:
        return f"{self.localidad}, {self.provincia}" if self.localidad and norm(self.localidad) != norm(self.provincia) else self.provincia


def provincias() -> list[str]:
    return list(_DATA)


def _indice() -> dict[str, Lugar]:
    idx: dict[str, Lugar] = {}
    for prov, d in _DATA.items():
        for loc in d["localidades"]:
            idx.setdefault(norm(loc), Lugar(prov, loc))
        idx.setdefault(norm(d["capital"]), Lugar(prov, d["capital"]))
    for prov in _DATA:
        idx[norm(prov)] = Lugar(prov)
    idx["caba"] = idx["capital federal"] = Lugar("Ciudad Autónoma de Buenos Aires")
    return idx


_IDX = _indice()
_MAXW = max(len(k.split()) for k in _IDX)


def buscar_lugar(toks: list[str]) -> tuple[Lugar, int, int] | None:
    """Busca un lugar precedido por 'en' dentro de los tokens. Devuelve (lugar, inicio, fin)."""
    for i, t in enumerate(toks):
        if t != "en":
            continue
        for n in range(min(_MAXW, len(toks) - i - 1), 0, -1):
            cand = " ".join(toks[i + 1:i + 1 + n])
            if cand in _IDX:
                lugar = _IDX[cand]
                fin = i + 1 + n
                if toks[fin:fin + 1] == ["capital"]:
                    lugar, fin = Lugar(lugar.provincia, lugar.capital), fin + 1
                return lugar, i, fin
    return None


def lugar_de(texto: str, por_defecto: str) -> Lugar:
    return _IDX.get(norm(texto)) or _IDX.get(norm(por_defecto)) or Lugar("Salta")


def clasificar(texto_pagina: str, direcciones: list[dict], lugar: Lugar) -> tuple[str, str, str]:
    """Devuelve (tipo, localidad, evidencia) de un comercio respecto del lugar buscado.

    Un comercio solo es local si publica una dirección o un teléfono del lugar;
    que mencione la provincia (por ejemplo en "envíos a Salta") no alcanza.
    """
    prov = norm(lugar.provincia)
    for a in direcciones:
        region, loc = norm(str(a.get("addressRegion", ""))), norm(str(a.get("addressLocality", "")))
        if prov and (prov == region or prov in region.split(" ") and len(region) < 30 or loc in _IDX and _IDX[loc].provincia == lugar.provincia):
            return LOCAL, a.get("addressLocality") or lugar.capital, "Dirección publicada en la ficha del comercio"
    t = norm(texto_pagina)
    if re.search(rf"\b(0{lugar.prefijo}|54 ?9? ?{lugar.prefijo}) ?\d", t):
        return LOCAL, "", f"Teléfono con prefijo {lugar.prefijo}"
    m = re.search(rf"\b[a-z][a-z ]{{2,30}} \d{{2,5}}[a-z0-9 ]{{0,40}}\b{re.escape(prov)}\b", t)
    if m and not re.search(r"envio|enviamos|despacho", m.group(0)):
        return LOCAL, "", "Dirección en el sitio: " + m.group(0)[-80:]
    if _ENVIO.search(t):
        return NACIONAL, "", "El sitio declara envíos a todo el país"
    return DESCONOCIDA, "", ""


def es_capital(localidad: str, lugar: Lugar) -> bool:
    n = norm(localidad)
    return bool(n) and (norm(lugar.capital) in n or n.endswith("capital"))
