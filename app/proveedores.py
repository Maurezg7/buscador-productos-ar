"""Proveedores de búsqueda web intercambiables por configuración (SEARCH_PROVIDER)."""
from dataclasses import dataclass

import httpx

from .config import Settings


@dataclass
class Resultado:
    titulo: str
    url: str
    resumen: str = ""


class Proveedor:
    nombre = "ninguno"

    async def buscar(self, client: httpx.AsyncClient, consulta: str, n: int = 10) -> list[Resultado]:
        return []


class SearXNG(Proveedor):
    """Metabuscador de código abierto autoalojado: sin clave y sin costo."""
    nombre = "searxng"

    def __init__(self, url: str):
        self.url = url.rstrip("/")

    async def buscar(self, client, consulta, n=10):
        r = await client.get(f"{self.url}/search", params={"q": consulta, "format": "json", "language": "es-AR"})
        r.raise_for_status()
        return [Resultado(x.get("title", ""), x["url"], x.get("content", "")) for x in r.json().get("results", [])[:n]]


class Brave(Proveedor):
    nombre = "brave"

    def __init__(self, key: str):
        self.key = key

    async def buscar(self, client, consulta, n=10):
        r = await client.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": consulta, "count": min(n, 20), "country": "AR", "search_lang": "es"},
            headers={"X-Subscription-Token": self.key, "Accept": "application/json"},
        )
        r.raise_for_status()
        return [Resultado(x.get("title", ""), x["url"], x.get("description", "")) for x in r.json().get("web", {}).get("results", [])]


class Tavily(Proveedor):
    nombre = "tavily"

    def __init__(self, key: str):
        self.key = key

    async def buscar(self, client, consulta, n=10):
        r = await client.post(
            "https://api.tavily.com/search",
            json={"query": consulta, "max_results": min(n, 20), "country": "argentina"},
            headers={"Authorization": f"Bearer {self.key}"},
        )
        r.raise_for_status()
        return [Resultado(x.get("title", ""), x["url"], x.get("content", "")) for x in r.json().get("results", [])]


class SerpApi(Proveedor):
    nombre = "serpapi"

    def __init__(self, key: str):
        self.key = key

    async def buscar(self, client, consulta, n=10):
        r = await client.get(
            "https://serpapi.com/search.json",
            params={"engine": "google", "q": consulta, "gl": "ar", "hl": "es", "num": n, "api_key": self.key},
        )
        r.raise_for_status()
        return [Resultado(x.get("title", ""), x["link"], x.get("snippet", "")) for x in r.json().get("organic_results", [])]


def crear(s: Settings) -> Proveedor:
    """Devuelve el proveedor configurado; sin configuración válida, uno vacío (la API sigue funcionando)."""
    p = s.search_provider
    if p == "searxng" and s.searxng_url:
        return SearXNG(s.searxng_url)
    if p == "brave" and s.brave_api_key:
        return Brave(s.brave_api_key)
    if p == "tavily" and s.tavily_api_key:
        return Tavily(s.tavily_api_key)
    if p == "serpapi" and s.serpapi_api_key:
        return SerpApi(s.serpapi_api_key)
    return Proveedor()
