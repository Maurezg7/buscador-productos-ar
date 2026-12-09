import re
import unicodedata

_MULT = {"mil": 1e3, "k": 1e3, "lucas": 1e3, "luca": 1e3, "millon": 1e6, "millones": 1e6, "palo": 1e6, "palos": 1e6, "m": 1e6}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower()).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def norm_medidas(s: str) -> str:
    """Como norm, pero conserva los decimales unidos ("2,5 litros" -> "2coma5 litros") para no confundirlos con "5 litros"."""
    return norm(re.sub(r"(\d)[.,](\d{1,2})(?!\d)", r"\1coma\2", s or ""))


def tokens(s: str) -> list[str]:
    return norm(s).split()


def parse_number(s: str) -> float | None:
    """Número en formato argentino (1.499.999,50) o con punto decimal (1499999.50)."""
    s = re.sub(r"[^\d.,]", "", s or "").strip(".,")
    if not s:
        return None
    if "." in s and "," in s:
        dec = max(s.rfind("."), s.rfind(","))
        s = re.sub(r"[.,]", "", s[:dec]) + "." + s[dec + 1:]
    elif "," in s:
        s = s.replace(",", ".") if re.fullmatch(r"\d+,\d{1,2}", s) else s.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_amount(num: str, mult: str | None = None) -> float | None:
    v = parse_number(num)
    if v is None:
        return None
    return v * _MULT.get(norm(mult or ""), 1)


def price_in_text(s: str) -> float | None:
    """Primer precio con signo $ en un texto libre."""
    m = re.search(r"\$\s?(\d[\d.,]*)", s or "")
    v = parse_number(m.group(1)) if m else None
    return v if v and v >= 100 else None
