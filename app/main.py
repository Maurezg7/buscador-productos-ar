"""API HTTP. Rutas en español; documentación interactiva en /docs."""
import asyncio
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request

from . import proveedores, rastreo
from .almacen import Almacen
from .config import Settings
from .servicio import Buscador


def crear_app(cfg: Settings | None = None, proveedor: proveedores.Proveedor | None = None, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    cfg = cfg or Settings()
    llamadas: dict[str, deque] = defaultdict(deque)

    async def mantenimiento(b: Buscador):
        while True:
            await asyncio.sleep(cfg.auto_refresh_hours * 3600)
            try:
                await b.actualizar_frecuentes(cfg.auto_refresh_top)
                for c in b.almacen.comercios_a_revisar(cfg.auto_refresh_top):
                    await rastreo.rastrear(b.descargador, b.almacen, c["dominio"])
            except Exception:  # una falla externa no debe detener la API
                pass

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        client = httpx.AsyncClient(headers={"User-Agent": cfg.user_agent, "Accept-Language": "es-AR,es"}, timeout=20, transport=transport)
        app.state.buscador = Buscador(cfg, Almacen(cfg.db_path), proveedor or proveedores.crear(cfg), client)
        tarea = asyncio.create_task(mantenimiento(app.state.buscador)) if cfg.auto_refresh_hours > 0 else None
        yield
        if tarea:
            tarea.cancel()
        await client.aclose()

    def control(request: Request, x_api_key: str = Header(default="")):
        if cfg.api_key and x_api_key != cfg.api_key:
            raise HTTPException(401, "Clave de API inválida")
        ip, t = request.client.host if request.client else "?", time.monotonic()
        q = llamadas[ip]
        while q and t - q[0] > 60:
            q.popleft()
        if len(q) >= cfg.rate_limit_per_min:
            raise HTTPException(429, "Demasiadas consultas; probá de nuevo en un minuto")
        q.append(t)

    app = FastAPI(title="Buscador de productos AR", version="1.0", lifespan=lifespan, dependencies=[Depends(control)])

    @app.get("/buscar", summary="Busca un producto de cualquier rubro")
    async def buscar(request: Request,
                     q: str = Query(..., min_length=2, max_length=300, description="Consulta libre, por ejemplo: notebook gamer rtx 4050 hasta $1.500.000 en Salta"),
                     ubicacion: str = Query("", description="Provincia o localidad; si falta se toma de la consulta o del valor por defecto"),
                     precio_min: float | None = None, precio_max: float | None = None,
                     web: str = Query("auto", pattern="^(auto|si|no)$", description="auto: busca en la web si el catálogo no alcanza"),
                     limite: int = Query(10, ge=1, le=50)):
        return await request.app.state.buscador.buscar(q, ubicacion, precio_min, precio_max, web, limite)

    @app.get("/comercios", summary="Comercios conocidos y descubiertos")
    async def comercios(request: Request, tipo: str = Query("", pattern="^(|local|nacional_con_envio|desconocida)$"), limite: int = Query(200, ge=1, le=2000)):
        return request.app.state.buscador.almacen.comercios(tipo, limite)

    @app.post("/actualizar", summary="Repite las consultas más pedidas con búsqueda web")
    async def actualizar(request: Request, cantidad: int = Query(10, ge=1, le=100)):
        return await request.app.state.buscador.actualizar_frecuentes(cantidad)

    @app.post("/rastrear", summary="Recorre el catálogo de un comercio y actualiza sus precios")
    async def rastrear(request: Request, dominio: str = Query(..., pattern=r"^[a-z0-9.-]+\.[a-z]{2,}$"), tope: int = Query(300, ge=1, le=5000)):
        b = request.app.state.buscador
        return await rastreo.rastrear(b.descargador, b.almacen, dominio, tope)

    @app.get("/salud", summary="Estado del servicio")
    async def salud(request: Request):
        b = request.app.state.buscador
        return {"ok": True, "proveedor_busqueda": b.proveedor.nombre, **b.almacen.estado()}

    return app


app = crear_app()
