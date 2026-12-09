"""Interpretación de consultas libres. No hay categorías fijas: todo sale del texto y del catálogo."""
import re
import unicodedata
from dataclasses import dataclass, field

from . import geo
from .text import norm, parse_amount, norm_medidas

_NUM = r"\$?\s*(\d[\d.,]*)\s*(mil(?:lon(?:es)?)?|k|lucas?|palos?|m)?\b"
_MAX = re.compile(r"\b(?:hasta|menos de|maximo|max|no mas de|por debajo de|tope de?)\s*" + _NUM)
_MIN = re.compile(r"\b(?:desde|mas de|minimo|a partir de|arriba de)\s*" + _NUM)
_ENTRE = re.compile(r"\bentre\s*" + _NUM + r"\s*y\s*" + _NUM)

STOP = set(
    "a al algo algun alguna busca buscame buscando busco comprar compro con conseguir consigo cual cuales cuanto cuesta "
    "de del donde el ella en es esta este hay la las lo los me mejor mejores mi necesito o para por precio precios que "
    "quiero quisiera se si son sale salen tenes tiene tienen un una unas unos vende venden y ya barato barata baratos "
    "baratas economico economica oferta ofertas pesos ars".split()
)
# Unidades de medida (no categorías): sirven para leer "16 gb", "500 ml" o "15 kg" en cualquier rubro
UNIDADES = set(
    "gb tb mb kb g gr grs kg kgs mg ml l lt lts cc cm mm m mt mts km w kw hp cv v ah mah hz mhz ghz mp px btu "
    "litro litros kilo kilos gramos metro metros watts pulgadas pulgada unidades u un hs".split()
)


@dataclass
class Consulta:
    original: str
    terminos: list[str] = field(default_factory=list)
    requisitos: list[str] = field(default_factory=list)  # expresiones regulares sobre texto normalizado
    requisitos_texto: list[str] = field(default_factory=list)
    precio_min: float | None = None
    precio_max: float | None = None
    lugar: geo.Lugar | None = None
    lugar_explicito: bool = False
    marca: str = ""
    categoria: str = ""

    def nucleo(self) -> str:
        return legible(" ".join(self.terminos))

    def clave(self) -> str:
        return f"{self.nucleo()}|{self.precio_min}|{self.precio_max}|{self.lugar.texto() if self.lugar else ''}"


def legible(s: str) -> str:
    """Deshace la marca interna de decimales: "2coma5" vuelve a ser "2,5"."""
    return re.sub(r"(?<![a-z0-9])(\d+)coma(\d{1,2})(?!\d)", r"\1,\2", s)


def _requisitos(toks: list[str]) -> tuple[list[str], list[str]]:
    """Especificaciones con números ('rtx 4050', '16 gb', 'talle 42', 'a54') que el producto debe cumplir."""
    regs, txt, i = [], [], 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        sig = toks[i + 2] if i + 2 < len(toks) else ""
        if t.isalpha() and nxt.isdigit() and sig not in UNIDADES:  # rtx 4050, talle 42, iphone 15
            regs.append(rf"(?<![a-z0-9]){t} ?{nxt}(?![0-9])")
            txt.append(f"{t} {nxt}")
            i += 2
        elif t.isdigit() and nxt in UNIDADES:  # 16 gb, 500 ml
            regs.append(rf"(?<![0-9])(?<![0-9]coma){t} ?{nxt}(?![a-z0-9])")  # "2coma5" es el decimal 2,5; "m2" no es "m"
            txt.append(f"{t} {nxt}")
            i += 2
        elif m := re.fullmatch(r"(\d+)coma(\d{1,2})([a-z]*)", t):  # 2,5 litros, 2,5mm (ver norm_medidas)
            unidad = m.group(3) or (nxt if nxt in UNIDADES else "")
            regs.append(rf"(?<![a-z0-9]){m.group(1)}coma{m.group(2)} ?{unidad}(?![a-z0-9])" if unidad else rf"(?<![a-z0-9]){m.group(1)}coma{m.group(2)}(?![0-9])")
            txt.append(f"{m.group(1)},{m.group(2)} {unidad}".strip())
            i += 1 if m.group(3) or not unidad else 2
        elif re.search(r"\d", t) and re.search(r"[a-z]", t):  # 16gb, a54, 4k
            m = re.fullmatch(r"(\d+)([a-z]+)", t) or re.fullmatch(r"([a-z]+)(\d+)", t)
            regs.append(rf"(?<![a-z0-9]){m.group(1)} ?{m.group(2)}(?![a-z0-9])" if m else rf"(?<![a-z0-9]){t}(?![a-z0-9])")
            txt.append(t)
            i += 1
        else:
            i += 1
    return regs, txt


STOP.update("hoy ahora actual actuales actualizado momento".split())  # piden actualidad, no describen el producto


def interpretar(texto: str, provincia_defecto: str = "Salta", ubicacion: str = "") -> Consulta:
    c = Consulta(original=texto)
    crudo_n = _sin_acentos(re.sub(r"\s+", " ", texto.lower()))
    if m := _ENTRE.search(crudo_n):
        c.precio_min, c.precio_max = parse_amount(m.group(1), m.group(2)), parse_amount(m.group(3), m.group(4))
        crudo_n = crudo_n.replace(m.group(0), " ")
    if m := _MAX.search(crudo_n):
        c.precio_max = parse_amount(m.group(1), m.group(2))
        crudo_n = crudo_n.replace(m.group(0), " ")
    if m := _MIN.search(crudo_n):
        c.precio_min = parse_amount(m.group(1), m.group(2))
        crudo_n = crudo_n.replace(m.group(0), " ")
    toks = norm_medidas(crudo_n).split()
    if ubicacion:
        c.lugar, c.lugar_explicito = geo.lugar_de(ubicacion, provincia_defecto), True
    if hallado := geo.buscar_lugar(toks):
        lugar, ini, fin = hallado
        if not ubicacion:
            c.lugar, c.lugar_explicito = lugar, True
        toks = toks[:ini] + toks[fin:]
    if not c.lugar:
        c.lugar = geo.lugar_de(provincia_defecto, provincia_defecto)
    c.terminos = [x for x in toks if x not in STOP and (len(x) > 1 or x.isdigit())]
    c.requisitos, c.requisitos_texto = _requisitos(c.terminos)
    return c


def _sin_acentos(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))


def cumple(c: Consulta, texto_normalizado: str) -> tuple[int, int]:
    """Cantidad de requisitos cumplidos y total."""
    return sum(1 for r in c.requisitos if re.search(r, texto_normalizado)), len(c.requisitos)
