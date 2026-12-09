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

## Instalación en una PC o laptop como servidor

Sistema recomendado: **Debian estable** sin entorno gráfico, o **Ubuntu Server LTS**. Se recomienda Linux y no BSD porque todo se levanta con Docker, que corre nativo en Linux.
Requisitos mínimos: 2 núcleos, 2 GB de RAM y 10 GB de disco. Alcanza una laptop con Intel Celeron y 4 GB.

Consumo medido con el catálogo de 100.000 productos cargado: la API usa unos 65 MB de memoria y SearXNG unos 100 MB; la base ocupa 150 MB en disco y las imágenes de Docker unos 650 MB.
En máquinas con poca memoria conviene instalar el sistema sin entorno gráfico y administrarlo por SSH.

### 1. Preparar el sistema

```bash
sudo apt update && sudo apt install -y git curl
curl -fsSL https://get.docker.com | sudo sh        # instala Docker y Docker Compose
sudo usermod -aG docker $USER                      # cerrar sesión y volver a entrar
```

En una laptop, para que no se suspenda al cerrar la tapa, editar `/etc/systemd/logind.conf`, dejar `HandleLidSwitch=ignore` y ejecutar `sudo systemctl restart systemd-logind`.

#### Alternativa: Alpine Linux

Más liviana que Debian y con menos paquetes y servicios instalados. No usa `apt` ni `systemd`, así que este paso cambia; los siguientes son iguales.
Como root, con el repositorio `community` habilitado en `/etc/apk/repositories`:

```sh
apk add docker docker-cli-compose git curl openssl
rc-update add docker default        # Docker arranca con la máquina
service docker start
```

Para mantenerla al día: `apk upgrade`.

### 2. Bajar y configurar

```bash
git clone https://github.com/Maurezg7/buscador-productos-ar.git
cd buscador-productos-ar
cp .env.example .env
sed -i "s/^SEARXNG_SECRET=.*/SEARXNG_SECRET=$(openssl rand -hex 32)/" .env
sed -i "s/^API_KEY=.*/API_KEY=$(openssl rand -hex 16)/" .env
grep ^API_KEY .env        # anotar la clave: hay que enviarla en cada solicitud
```

La API queda accesible desde la red, por eso Docker Compose no arranca sin `API_KEY`. Cada solicitud debe llevar el encabezado `X-API-Key`.

### 3. Levantar

```bash
docker compose up -d --build
```

La API queda en `http://localhost:8000` y la documentación interactiva en `http://localhost:8000/docs`. Los contenedores arrancan solos cuando se reinicia la máquina.

### 4. Cargar el catálogo inicial

Copiar `YoBot-productos-Salta.csv` a la carpeta `data/` y ejecutar:

```bash
docker compose exec api python -m scripts.importar_csv data/YoBot-productos-Salta.csv
```

Las listas de precios de comercios sin tienda online se guardan en `data/fuentes/` con el mismo formato y se cargan igual. Por ejemplo, las publicaciones del [canal de WhatsApp de Black Salta](https://whatsapp.com/channel/0029VapUQbr2ER6i7Nwxfp1D):

```bash
docker compose exec api python -m scripts.importar_csv data/fuentes/black-salta-2026-12.csv
```

En estos archivos la columna opcional `tipo_ubicacion` con valor `local` marca al comercio como local. Volver a importar un archivo actualiza los precios sin duplicar productos.

### 5. Comprobar

```bash
CLAVE=$(grep ^API_KEY .env | cut -d= -f2)
curl -H "X-API-Key: $CLAVE" http://localhost:8000/salud
curl -H "X-API-Key: $CLAVE" "http://localhost:8000/buscar?q=heladera%20no%20frost"
```

### Uso diario

| Tarea | Comando |
|---|---|
| Ver registros | `docker compose logs -f api` |
| Actualizar a la última versión | `git pull && docker compose up -d --build` |
| Detener | `docker compose down` |
| Copia de seguridad | copiar el archivo `data/buscador.db` |

### Acceso desde otras máquinas

- **Red local:** `http://IP-DE-LA-PC:8000` (la IP se ve con `ip a`).
- **Internet, sin costo:** con un túnel como Cloudflare Tunnel, que no requiere abrir puertos del router.

### Seguridad del servidor

- Entrar por SSH solo con clave pública: en `/etc/ssh/sshd_config` dejar `PasswordAuthentication no`, `KbdInteractiveAuthentication no` y `PermitRootLogin no`, y reiniciar el servicio SSH. Antes, comprobar que se puede entrar con la clave.
- No redirigir el puerto 8000 desde el router. Docker publica ese puerto sin pasar por las reglas habituales del firewall del sistema (`ufw`, `iptables`), así que el aislamiento depende de la red.
- Dentro de la red local la clave `X-API-Key` viaja sin cifrar (HTTP). Para usar la API desde internet, exponerla con un túnel o un proxy con HTTPS.
- Aplicar las actualizaciones del sistema con regularidad.

### Varias máquinas

La base es un archivo SQLite, así que la API corre en una sola máquina. Una segunda PC sirve como respaldo: se copia `data/buscador.db` periódicamente y se levanta ahí si la primera falla.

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
