# Buscador de productos AR

API de búsqueda de productos y precios para Salta, utilizable para cualquier provincia de Argentina.
Recibe una consulta libre de cualquier rubro y devuelve las mejores publicaciones con precio, comercio, enlace, foto y fecha de consulta.

Funciona sin servicios pagos: catálogo propio en SQLite, metabuscador [SearXNG](https://docs.searxng.org/) autoalojado y rastreo propio de las tiendas conocidas.

## Cómo funciona

1. **Interpreta la consulta** (`app/consulta.py`): saca términos, requisitos con números (`rtx 4050`, `talle 42`, `15 kg`), rango de precio y ubicación. No hay categorías fijas; la marca y la categoría se detectan contra lo que hay en el catálogo.
2. **Busca en el catálogo propio** (`app/almacen.py`, SQLite con búsqueda de texto completo).
3. **Busca en la web si el catálogo no alcanza** (`app/servicio.py`): genera varias consultas, abre las páginas, extrae los productos publicados (`app/extraer.py`) y repite con consultas alternativas si hay pocos resultados.
4. **Clasifica cada comercio** (`app/geo.py`) como `local`, `nacional_con_envio` o `desconocida`. Un comercio solo es local si publica una dirección o un teléfono del lugar; mencionar "envíos a Salta" no alcanza.
5. **Compara** (`app/comparar.py`): agrupa publicaciones del mismo producto sin mezclar variantes (una RTX 4050 no se agrupa con una 4060) y puntúa por coincidencia, ubicación, precio, disponibilidad y vigencia.
6. **Guarda lo descubierto**: comercios y productos nuevos, con fuente e historial de precios. Un dato de menor calidad no pisa a uno mejor que siga vigente.

Nada se inventa: lo que la página no publica queda vacío, y un precio leído solo del resumen del buscador se marca `verificado: false`.

## Instalación en una laptop o servidor (Docker)

```bash
cp .env.example .env          # completar SEARXNG_SECRET con un texto largo al azar
docker compose up -d --build
docker compose exec api python -m scripts.importar_csv data/YoBot-productos-Salta.csv   # carga inicial
```

El CSV se copia antes a `data/`. La API queda en `http://localhost:8000` y la documentación interactiva en `http://localhost:8000/docs`.

Para publicarla en internet sin costo desde una laptop se puede usar un túnel (por ejemplo Cloudflare Tunnel). En ese caso conviene definir `API_KEY`.

## Sin Docker

```bash
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --port 8000
```

SearXNG se levanta aparte y su dirección va en `SEARXNG_URL`. Con `SEARCH_PROVIDER=ninguno` la API responde solo con el catálogo.

## Rutas

| Ruta | Qué hace |
|---|---|
| `GET /buscar?q=...` | Búsqueda. Parámetros opcionales: `ubicacion`, `precio_min`, `precio_max`, `web` (`auto`, `si`, `no`), `limite` |
| `GET /comercios?tipo=local` | Comercios conocidos y descubiertos |
| `POST /rastrear?dominio=tienda.com.ar` | Recorre el catálogo de una tienda y actualiza precios y stock |
| `POST /actualizar?cantidad=10` | Repite con búsqueda web las consultas más pedidas |
| `GET /salud` | Estado y cantidades |

Ejemplo:

```bash
curl "http://localhost:8000/buscar?q=notebook%20gamer%20rtx%204050%20hasta%20%241.500.000%20en%20Salta"
```

La respuesta trae `interpretacion`, `resultados` (cumplen todo lo pedido), `alternativas` (parecidos que no cumplen algún requisito), `busqueda_web` y `avisos`.
Cada resultado incluye `precio`, `moneda`, `comercio`, `url`, `foto`, `disponibilidad`, `ubicacion` (tipo, localidad y evidencia), `verificado`, `fuente`, `consultado`, `posible_desactualizado`, `puntaje` y `otras_ofertas` del mismo producto en otros comercios.

## Automatización

Con `AUTO_REFRESH_HOURS` mayor que 0, la API repite sola cada N horas las `AUTO_REFRESH_TOP` consultas más pedidas y rastrea los comercios que llevan más tiempo sin revisar.

## Configuración

Todas las variables están en `.env.example`. Las claves van solo en `.env`, que no se sube al repositorio.

| Proveedor (`SEARCH_PROVIDER`) | Costo | Variable |
|---|---|---|
| `searxng` (por defecto) | Gratuito, autoalojado | `SEARXNG_URL` |
| `brave` | Pago | `BRAVE_API_KEY` |
| `tavily` | Pago, con cupo gratuito | `TAVILY_API_KEY` |
| `serpapi` | Pago | `SERPAPI_API_KEY` |

Para sumar otro proveedor se agrega una clase en `app/proveedores.py`; el resto del código no cambia.

## Límites conocidos

- SearXNG consulta buscadores públicos, que pueden frenarlo si recibe muchas consultas seguidas. Por eso hay caché (`CACHE_TTL_MIN`) y tope de búsquedas por consulta (`MAX_WEB_QUERIES`).
- Se respeta `robots.txt` y se hace una sola solicitud por segundo a cada sitio. Las páginas que no permiten acceso automático se omiten.
- Solo se leen productos publicados como datos estructurados (JSON-LD u Open Graph). Tiendas que cargan los precios con JavaScript quedan como "no verificado" o no aparecen.
- No se consultan Facebook, Instagram ni otras redes.

## Pruebas

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```
