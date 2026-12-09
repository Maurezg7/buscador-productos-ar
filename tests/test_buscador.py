
import httpx
import pytest
from fastapi.testclient import TestClient

from app import comparar, extraer, geo
from app.almacen import CAL_CATALOGO, CAL_WEB, CAL_WEB_NO_VERIFICADO, Almacen
from app.config import Settings
from app.consulta import cumple, interpretar
from app.main import crear_app
from app.proveedores import Proveedor, Resultado
from app.text import norm, parse_number

FICHA = """<html><head><title>Notebook Gamer Acme | CompuSalta</title>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product","name":"Notebook Gamer Acme Nitro RTX 4050 16GB",
"brand":{"@type":"Brand","name":"Acme"},"sku":"NITRO-4050","image":"/img/nitro.jpg","description":"Pantalla 15.6, RTX 4050 6GB, 16 GB RAM",
"offers":{"@type":"Offer","price":"1450000.00","priceCurrency":"ARS","availability":"https://schema.org/InStock"}}</script></head>
<body>Sucursal: Caseros 650, Salta. Tel 0387 4221100</body></html>"""
NACIONAL = FICHA.replace("CompuSalta", "TecnoPais").replace("1450000.00", "1390000.00").replace("Sucursal: Caseros 650, Salta. Tel 0387 4221100", "Envíos a todo el país. Envíos a Salta en 5 días.")
CARA = FICHA.replace("1450000.00", "1900000.00")


@pytest.mark.parametrize("txt,esperado", [("$ 1.499.999,50", 1499999.5), ("1499999.00", 1499999.0), ("1.500.000", 1500000.0), ("12,5", 12.5), ("1,499,999", 1499999.0), ("abc", None)])
def test_precios_argentinos(txt, esperado):
    assert parse_number(txt) == esperado


def test_interpreta_cualquier_rubro():
    c = interpretar("Buscame una notebook gamer en Salta, con RTX 4050, hasta $1.500.000")
    assert c.terminos == ["notebook", "gamer", "rtx", "4050"] and c.precio_max == 1500000 and c.lugar.provincia == "Salta"
    c = interpretar("zapatillas running talle 42 entre 80 mil y 150 mil en Tartagal")
    assert (c.precio_min, c.precio_max, c.lugar.localidad) == (80000, 150000, "Tartagal") and c.requisitos_texto == ["talle 42"]
    c = interpretar("alimento para perro 15 kg en córdoba")
    assert c.requisitos_texto == ["15 kg"] and c.lugar.provincia == "Córdoba"
    assert cumple(c, norm("Alimento perro adulto 15kg")) == (1, 1) and cumple(c, norm("Alimento perro 3 kg")) == (0, 1)


def test_extrae_producto_y_no_inventa():
    p = extraer.productos(FICHA, "https://compusalta.com.ar/p/nitro")[0]
    assert (p["precio"], p["marca"], p["disponibilidad"], p["foto"]) == (1450000.0, "Acme", "En stock", "https://compusalta.com.ar/img/nitro.jpg")
    assert extraer.productos("<html><body>Notebook $ 100.000</body></html>", "https://x.com/") == []


def test_no_confunde_envio_con_comercio_local():
    lugar = geo.Lugar("Salta")
    assert geo.clasificar(extraer.texto_visible(FICHA), [], lugar)[0] == geo.LOCAL
    assert geo.clasificar(extraer.texto_visible(NACIONAL), [], lugar)[0] == geo.NACIONAL
    assert geo.clasificar("Tienda de ropa", [], lugar)[0] == geo.DESCONOCIDA
    assert geo.clasificar("", [{"addressRegion": "Salta", "addressLocality": "Cafayate"}], lugar)[:2] == (geo.LOCAL, "Cafayate")


def test_no_agrupa_variantes_distintas():
    a = {"nombre": "Notebook Acme Nitro RTX 4050 16GB", "marca": "Acme"}
    assert comparar.equivalentes(a, {"nombre": "Acme Nitro Notebook 16GB RTX 4050", "marca": "Acme"})
    assert not comparar.equivalentes(a, {"nombre": "Notebook Acme Nitro RTX 4060 16GB", "marca": "Acme"})
    assert not comparar.equivalentes(a, {"nombre": "Notebook Acme Nitro RTX 4050 32GB", "marca": "Acme"})


def test_no_pisa_datos_mejores(tmp_path):
    a = Almacen(str(tmp_path / "t.db"))
    base = dict(url="https://t.com/p/1", nombre="Mate Imperial", dominio="t.com", fuente="web")
    assert a.guardar_producto({**base, "precio": 30000, "calidad": CAL_WEB, "verificado": 1}) == "nuevo"
    assert a.guardar_producto({**base, "precio": 10, "calidad": CAL_WEB_NO_VERIFICADO, "verificado": 0}) == "conservado"
    assert a.guardar_producto({**base, "precio": 32000, "calidad": CAL_WEB, "verificado": 1}) == "actualizado"
    fila = a.buscar(["mate"])[0]
    assert fila["precio"] == 32000 and [h["precio"] for h in a.historial(fila["id"])] == [30000, 32000]
    assert a.estado()["productos"] == 1


class Falso(Proveedor):
    nombre = "falso"

    def __init__(self, falla=False):
        self.falla, self.llamadas = falla, 0

    async def buscar(self, client, consulta, n=10):
        self.llamadas += 1
        if self.falla:
            raise httpx.ConnectError("sin red")
        return [Resultado("Notebook Nitro", "https://compusalta.com.ar/p/nitro"), Resultado("Notebook Nitro", "https://tecnopais.com.ar/p/nitro"),
                Resultado("Notebook Nitro cara", "https://caro.com.ar/p/nitro"), Resultado("Vendo notebook", "https://www.facebook.com/marketplace/item/1")]


@pytest.fixture(autouse=True)
def _dns_falso(monkeypatch):
    async def publico(host):
        return host not in ("localhost", "interno.test")
    monkeypatch.setattr(extraer, "es_publico", publico)


def _cliente(tmp_path, proveedor):
    paginas = {"compusalta.com.ar": FICHA, "tecnopais.com.ar": NACIONAL, "caro.com.ar": CARA}

    def handler(req: httpx.Request):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        assert "facebook" not in req.url.host
        return httpx.Response(200, text=paginas[req.url.host], headers={"content-type": "text/html"})

    cfg = Settings()
    cfg.db_path, cfg.api_key, cfg.rate_limit_per_min = str(tmp_path / "api.db"), "", 1000
    return TestClient(crear_app(cfg, proveedor, httpx.MockTransport(handler)))


def test_busqueda_completa(tmp_path):
    prov = Falso()
    with _cliente(tmp_path, prov) as api:
        r = api.get("/buscar", params={"q": "notebook gamer rtx 4050 hasta $1.500.000 en Salta"}).json()
        assert r["busqueda_web"]["usada"] and r["busqueda_web"]["comercios_nuevos"] == 3
        res = r["resultados"]
        assert len(res) == 1 and res[0]["ofertas_equivalentes"] == 2  # la de $1.900.000 queda fuera de precio
        assert res[0]["ubicacion"]["tipo"] == "local" and res[0]["precio"] == 1450000 and res[0]["precio_desde"] == 1390000
        assert res[0]["otras_ofertas"][0]["ubicacion"]["tipo"] == "nacional_con_envio"
        assert res[0]["verificado"] and res[0]["url"] == "https://compusalta.com.ar/p/nitro"
        # segunda vez: sale del caché y no vuelve a buscar
        antes = prov.llamadas
        assert api.get("/buscar", params={"q": "notebook gamer rtx 4050 hasta $1.500.000 en Salta"}).json()["desde_cache"] and prov.llamadas == antes
        tipos = {c["dominio"]: c["tipo_ubicacion"] for c in api.get("/comercios").json()}
        assert tipos == {"compusalta.com.ar": "local", "tecnopais.com.ar": "nacional_con_envio", "caro.com.ar": "local"}
        assert api.get("/salud").json()["productos"] == 3


def test_falla_externa_no_rompe(tmp_path):
    with _cliente(tmp_path, Falso(falla=True)) as api:
        r = api.get("/buscar", params={"q": "termo acero 1 litro"})
        assert r.status_code == 200 and r.json()["resultados"] == [] and any("falló" in a for a in r.json()["avisos"])


def test_sin_proveedor_usa_catalogo(tmp_path):
    with _cliente(tmp_path, Proveedor()) as api:
        a = api.app.state.buscador.almacen
        a.guardar_comercio(dict(dominio="mates.com.ar", nombre="Mates Salta", tipo_ubicacion="local", provincia="Salta", localidad="Salta Capital"))
        a.guardar_producto(dict(url="https://mates.com.ar/p/1", nombre="Termo acero 1 litro", precio=45000, dominio="mates.com.ar", comercio="Mates Salta", fuente="catálogo CSV", calidad=CAL_CATALOGO, verificado=1))
        a.guardar_producto(dict(url="https://mates.com.ar/p/2", nombre="Tapa para termo", descripcion="repuesto termo acero 1 litro", precio=5000, dominio="mates.com.ar", comercio="Mates Salta", fuente="catálogo CSV", calidad=CAL_CATALOGO, verificado=1))
        r = api.get("/buscar", params={"q": "termo acero 1 litro"}).json()
        assert [x["nombre"] for x in r["resultados"]] == ["Termo acero 1 litro"] and r["resultados"][0]["ubicacion"]["tipo"] == "local"
        assert [x["nombre"] for x in r["alternativas"]] == ["Tapa para termo"]
        assert any("no está configurada" in x for x in r["avisos"])


def test_no_descarga_destinos_internos():
    import asyncio
    pedidos = []

    def handler(req: httpx.Request):
        pedidos.append(req.url.host)
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        if req.url.host == "redirige.com.ar":
            return httpx.Response(302, headers={"location": "http://interno.test/admin"})
        return httpx.Response(200, text="secreto", headers={"content-type": "text/html"})

    async def correr():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as cl:
            d = extraer.Descargador(cl, "prueba", pausa=0)
            return await d.get("http://localhost/x"), await d.get("https://redirige.com.ar/p"), await d.get("file:///etc/passwd")

    assert asyncio.run(correr()) == (None, None, None)
    assert set(pedidos) == {"redirige.com.ar"}


def test_direcciones_privadas_no_son_publicas(monkeypatch):
    import asyncio
    monkeypatch.undo()
    assert asyncio.run(extraer.es_publico("127.0.0.1")) is False
    assert asyncio.run(extraer.es_publico("192.168.1.10")) is False
    assert asyncio.run(extraer.es_publico("169.254.169.254")) is False


def test_ficha_sin_precio_no_altera_el_precio_anterior(tmp_path):
    a = Almacen(str(tmp_path / "t.db"))
    base = dict(url="https://t.com/p/1", nombre="Mate Imperial", dominio="t.com")
    a.guardar_producto({**base, "precio": 30000, "moneda": "ARS", "fuente": "web", "calidad": CAL_WEB, "verificado": 1})
    antes = a.buscar(["mate"])[0]
    a.guardar_producto({**base, "moneda": "USD", "descripcion": "Calabaza forrada", "fuente": "otra", "calidad": CAL_WEB, "verificado": 0})
    f = a.buscar(["mate"])[0]
    assert (f["precio"], f["moneda"], f["verificado"], f["fuente"], f["consultado"]) == (30000, "ARS", 1, "web", antes["consultado"])
    assert f["descripcion"] == "Calabaza forrada"


def test_pedir_actualidad_no_es_un_termino():
    assert interpretar("heladera hoy").terminos == ["heladera"]
    assert interpretar("precio actual de heladera ahora").terminos == ["heladera"]


def test_relevancia_con_numero_y_unidad_pegados():
    assert comparar.relevancia(interpretar("memoria 16 gb"), {"nombre": "Memoria 16GB"}) == 1


def test_mismo_sku_no_agrupa_variantes_distintas():
    a = {"nombre": "Notebook Acme RTX 4050", "marca": "Acme", "sku": "ACME-000123"}
    assert not comparar.equivalentes(a, {"nombre": "Notebook Acme RTX 4060", "marca": "Acme", "sku": "ACME-000123"})
    assert comparar.equivalentes(a, {"nombre": "Acme portátil gamer RTX 4050 16GB", "marca": "Acme", "sku": "ACME-000123"})
    assert not comparar.equivalentes({"nombre": "Mate", "sku": "000123"}, {"nombre": "Termo", "sku": "000123"})


def test_sin_precio_no_cumple_presupuesto(tmp_path):
    with _cliente(tmp_path, Proveedor()) as api:
        a = api.app.state.buscador.almacen
        a.guardar_producto(dict(url="https://m.com.ar/p/1", nombre="Termo acero 1 litro", moneda="ARS", dominio="m.com.ar", fuente="catálogo CSV", calidad=CAL_CATALOGO))
        r = api.get("/buscar", params={"q": "termo acero 1 litro hasta 50000"}).json()
        assert r["resultados"] == [] and [x["nombre"] for x in r["alternativas"]] == ["Termo acero 1 litro"]


def test_resumen_del_buscador_no_reemplaza_precio_verificado(tmp_path):
    class Resumen(Proveedor):
        nombre = "falso"

        async def buscar(self, client, consulta, n=10):
            return [Resultado("Termo acero 1 litro", "https://vacio.com.ar/p/1", "Termo acero 1 litro a $ 9.000, color negro")]

    cfg = Settings()
    cfg.db_path, cfg.api_key, cfg.rate_limit_per_min = str(tmp_path / "api.db"), "", 1000
    handler = lambda req: httpx.Response(404) if req.url.path == "/robots.txt" else httpx.Response(200, text="<html><body>Tienda</body></html>", headers={"content-type": "text/html"})
    with TestClient(crear_app(cfg, Resumen(), httpx.MockTransport(handler))) as api:
        api.app.state.buscador.almacen.guardar_producto(dict(url="https://vacio.com.ar/p/1", nombre="Termo acero 1 litro", precio=45000, moneda="ARS", dominio="vacio.com.ar", fuente="web", calidad=CAL_WEB, verificado=1))
        r = api.get("/buscar", params={"q": "termo acero 1 litro", "web": "si"}).json()
        assert [(x["precio"], x["verificado"]) for x in r["resultados"]] == [(45000, True)]


def test_pedir_actualidad_no_usa_cache(tmp_path):
    prov = Falso()
    with _cliente(tmp_path, prov) as api:
        a = api.app.state.buscador.almacen
        for n in range(6):
            a.guardar_producto(dict(url=f"https://compusalta.com.ar/n/{n}", nombre=f"Notebook oficina modelo {n}", precio=900000 + n, moneda="ARS", dominio="compusalta.com.ar", fuente="catálogo CSV", calidad=CAL_CATALOGO, verificado=1))
        assert not api.get("/buscar", params={"q": "notebook"}).json()["busqueda_web"]["usada"]
        r = api.get("/buscar", params={"q": "notebook hoy"}).json()
        assert r["busqueda_web"]["usada"] and not r["desde_cache"]


def test_decimales_no_se_confunden_con_enteros():
    c = interpretar("bidon 5 litros")
    assert cumple(c, comparar.texto_producto({"nombre": "Bidón 5 litros"})) == (1, 1)
    assert cumple(c, comparar.texto_producto({"nombre": "Bidón 2,5 litros"})) == (0, 1)
    assert cumple(c, comparar.texto_producto({"nombre": "Bidón 2.5litros"})) == (0, 1)
    c = interpretar("bidon 2,5 litros")
    assert comparar.relevancia(c, {"nombre": "Bidón 2,5 litros"}) == 1 and comparar.relevancia(c, {"nombre": "Bidón 5 litros"}) < 1
    assert c.nucleo() == "bidon 2,5 litros"
    assert c.requisitos_texto == ["2,5 litros"]
    assert cumple(c, comparar.texto_producto({"nombre": "Bidón 2,5litros"})) == (1, 1)
    assert cumple(c, comparar.texto_producto({"nombre": "Bidón 2,5 galones"})) == (0, 1)
    assert cumple(interpretar("lona 2,5m"), comparar.texto_producto({"nombre": "Lona 2,5m2"})) == (0, 1)
    c = interpretar("mecha 2,5mm")
    assert c.nucleo() == "mecha 2,5mm" and cumple(c, comparar.texto_producto({"nombre": "Mecha widia 2,5 mm"})) == (1, 1)


def test_catalogo_encuentra_medida_decimal(tmp_path):
    with _cliente(tmp_path, Proveedor()) as api:
        api.app.state.buscador.almacen.guardar_producto(dict(url="https://f.com.ar/p/1", nombre="Mecha 2,5mm", precio=1500, moneda="ARS", dominio="f.com.ar", fuente="catálogo CSV", calidad=CAL_CATALOGO, verificado=1))
        r = api.get("/buscar", params={"q": "2,5mm"}).json()
        assert [x["nombre"] for x in r["resultados"]] == ["Mecha 2,5mm"] and r["interpretacion"]["terminos"] == ["2,5mm"]
        api.app.state.buscador.almacen.guardar_producto(dict(url="https://f.com.ar/p/2", nombre="Sensor 3D45", precio=900, moneda="ARS", dominio="f.com.ar", fuente="catálogo CSV", calidad=CAL_CATALOGO, verificado=1))
        r = api.get("/buscar", params={"q": "3D45"}).json()
        assert [x["nombre"] for x in r["resultados"]] == ["Sensor 3D45"] and r["interpretacion"]["terminos"] == ["3d45"]
        api.app.state.buscador.almacen.guardar_producto(dict(url="https://f.com.ar/p/2", nombre="Sensor 3D45", precio=900, moneda="ARS", dominio="f.com.ar", fuente="catálogo CSV", calidad=CAL_CATALOGO, verificado=1))
        r = api.get("/buscar", params={"q": "3D45"}).json()
        assert [x["nombre"] for x in r["resultados"]] == ["Sensor 3D45"] and r["interpretacion"]["terminos"] == ["3d45"]


def test_fuente_menor_completa_precio_faltante(tmp_path):
    a = Almacen(str(tmp_path / "t.db"))
    base = dict(url="https://t.com/p/1", nombre="Mate Imperial", dominio="t.com")
    a.guardar_producto({**base, "descripcion": "Calabaza forrada en cuero", "fuente": "catálogo CSV", "calidad": CAL_CATALOGO})
    assert a.guardar_producto({**base, "descripcion": "resumen", "precio": 30000, "moneda": "ARS", "fuente": "web (resumen del buscador)", "calidad": CAL_WEB_NO_VERIFICADO, "verificado": 0}) == "actualizado"
    f = a.buscar(["mate"])[0]
    assert (f["precio"], f["verificado"], f["descripcion"], f["calidad"]) == (30000, 0, "Calabaza forrada en cuero", CAL_CATALOGO)
    assert a.producto(base["url"], "MATE imperial")["precio"] == 30000
    assert a.guardar_producto({**base, "precio": 10, "fuente": "web (resumen del buscador)", "calidad": CAL_WEB_NO_VERIFICADO, "verificado": 0}) == "conservado"


def test_agrupa_misma_medida_con_o_sin_espacio():
    a = {"nombre": "Notebook Acme Nitro 16GB", "marca": "Acme", "sku": "ACME-000123"}
    assert comparar.equivalentes(a, {"nombre": "Notebook Acme Nitro 16 GB", "marca": "Acme", "sku": "ACME-000123"})
    assert comparar.equivalentes({"nombre": "Yerba Suave 500 g"}, {"nombre": "Yerba suave 500g"})
    assert not comparar.equivalentes({"nombre": "Yerba Suave 500 g"}, {"nombre": "Yerba suave 1 kg"})


def test_resumen_completa_ficha_sin_perder_datos(tmp_path):
    class Resumen(Proveedor):
        nombre = "falso"

        async def buscar(self, client, consulta, n=10):
            return [Resultado("Termo acero 1 litro", "https://vacio.com.ar/p/1", "Termo acero 1 litro a $ 9.000, color negro")]

    cfg = Settings()
    cfg.db_path, cfg.api_key, cfg.rate_limit_per_min = str(tmp_path / "api.db"), "", 1000
    handler = lambda req: httpx.Response(404) if req.url.path == "/robots.txt" else httpx.Response(200, text="<html><body>Tienda</body></html>", headers={"content-type": "text/html"})
    with TestClient(crear_app(cfg, Resumen(), httpx.MockTransport(handler))) as api:
        api.app.state.buscador.almacen.guardar_producto(dict(url="https://vacio.com.ar/p/1", nombre="Termo acero 1 litro", moneda="USD", foto="https://vacio.com.ar/t.jpg", dominio="vacio.com.ar", fuente="catálogo CSV", calidad=CAL_CATALOGO))
        r = api.get("/buscar", params={"q": "termo acero 1 litro negro", "web": "si"}).json()
        x = r["resultados"][0]
        assert (x["precio"], x["moneda"], x["verificado"], x["foto"]) == (9000, "ARS", False, "https://vacio.com.ar/t.jpg")


def test_importa_lista_de_canal_de_whatsapp(tmp_path, monkeypatch):
    from scripts import importar_csv
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    for _ in range(2):  # repetir la importación no duplica
        importar_csv.main("data/fuentes/black-salta-2026-12.csv")
    a = Almacen(str(tmp_path / "t.db"))
    assert a.estado()["productos"] == 113
    c = a.comercios()[0]
    assert c["dominio"] == "whatsapp.com/channel/0029VapUQbr2ER6i7Nwxfp1D" and c["tipo_ubicacion"] == "local" and c["productos"] == 113
    assert a.comercios_a_revisar(5) == []  # un canal no se puede rastrear como tienda
    # El enlace a una publicación pertenece al mismo canal
    assert importar_csv.dom("https://www.whatsapp.com/channel/0029VapUQbr2ER6i7Nwxfp1D/123") == c["dominio"]
    fila = next(f for f in a.buscar(["knup", "kc920"]) if f["sku"] == "KC920")
    assert fila["precio"] == 25600 and fila["comercio"] == "Black Salta"
