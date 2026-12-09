"""Almacén SQLite: catálogo, comercios, historial de precios, caché y consultas frecuentes."""
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone

from .text import norm

# Calidad de la fuente: un dato nunca pisa a otro de mayor calidad que siga vigente
CAL_WEB_NO_VERIFICADO = 1  # precio leído del resumen del buscador
CAL_CATALOGO = 2           # importado de un CSV
CAL_WEB = 3                # ficha del producto leída en vivo
VIGENCIA_DIAS = 30

_SCHEMA = """
CREATE TABLE IF NOT EXISTS comercios(
  dominio TEXT PRIMARY KEY, nombre TEXT, tipo_ubicacion TEXT, provincia TEXT, localidad TEXT, evidencia TEXT,
  plataforma TEXT, fuente TEXT, descubierto TEXT, ultima_revision TEXT, productos INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS productos(
  id INTEGER PRIMARY KEY, url TEXT, nombre TEXT, nombre_norm TEXT, descripcion TEXT, atributos TEXT, marca TEXT, sku TEXT,
  categoria TEXT, precio REAL, moneda TEXT, disponibilidad TEXT, foto TEXT, dominio TEXT, comercio TEXT,
  fecha_fuente TEXT, consultado TEXT, fuente TEXT, calidad INTEGER, verificado INTEGER,
  UNIQUE(url, nombre_norm));
CREATE INDEX IF NOT EXISTS productos_dominio ON productos(dominio);
CREATE VIRTUAL TABLE IF NOT EXISTS productos_fts USING fts5(
  nombre, descripcion, marca, categoria, content='productos', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS productos_ai AFTER INSERT ON productos BEGIN
  INSERT INTO productos_fts(rowid, nombre, descripcion, marca, categoria) VALUES (new.id, new.nombre, new.descripcion || ' ' || new.atributos, new.marca, new.categoria); END;
CREATE TRIGGER IF NOT EXISTS productos_ad AFTER DELETE ON productos BEGIN
  INSERT INTO productos_fts(productos_fts, rowid, nombre, descripcion, marca, categoria) VALUES ('delete', old.id, old.nombre, old.descripcion || ' ' || old.atributos, old.marca, old.categoria); END;
CREATE TRIGGER IF NOT EXISTS productos_au AFTER UPDATE ON productos BEGIN
  INSERT INTO productos_fts(productos_fts, rowid, nombre, descripcion, marca, categoria) VALUES ('delete', old.id, old.nombre, old.descripcion || ' ' || old.atributos, old.marca, old.categoria);
  INSERT INTO productos_fts(rowid, nombre, descripcion, marca, categoria) VALUES (new.id, new.nombre, new.descripcion || ' ' || new.atributos, new.marca, new.categoria); END;
CREATE TABLE IF NOT EXISTS precios(producto_id INTEGER, precio REAL, fecha TEXT, fuente TEXT);
CREATE INDEX IF NOT EXISTS precios_producto ON precios(producto_id);
CREATE TABLE IF NOT EXISTS cache(clave TEXT PRIMARY KEY, valor TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS consultas(clave TEXT PRIMARY KEY, texto TEXT, ubicacion TEXT, veces INTEGER, ultima TEXT, actualizada TEXT);
"""

CAMPOS = ("url nombre descripcion atributos marca sku categoria precio moneda disponibilidad foto dominio comercio fecha_fuente fuente calidad verificado").split()


def ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Almacen:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("PRAGMA journal_mode=WAL;" + _SCHEMA)
        self.lock = threading.Lock()
        self._marcas: set[str] | None = None

    # --- productos ---
    def guardar_producto(self, p: dict, commit: bool = True) -> str:
        """Inserta o actualiza sin duplicar. Devuelve 'nuevo', 'actualizado' o 'conservado'."""
        if not p.get("nombre") or not p.get("url"):
            return "conservado"
        p = {**{c: "" for c in CAMPOS}, **p}
        nn, t = norm(p["nombre"]), ahora()
        with self.lock:
            v = self.db.execute("SELECT id, precio, calidad, consultado FROM productos WHERE url=? AND nombre_norm=?", (p["url"], nn)).fetchone()
            if v is None:
                cur = self.db.execute(
                    f"INSERT INTO productos({','.join(CAMPOS)},nombre_norm,consultado) VALUES ({','.join('?' * len(CAMPOS))},?,?)",
                    [p[c] for c in CAMPOS] + [nn, t])
                if p["precio"] is not None and p["precio"] != "":
                    self.db.execute("INSERT INTO precios VALUES (?,?,?,?)", (cur.lastrowid, p["precio"], t, p["fuente"]))
                estado = "nuevo"
            else:
                dias = (datetime.now(timezone.utc) - datetime.fromisoformat(v["consultado"])).days
                peor = (v["calidad"] or 0) > (p["calidad"] or 0) and dias < VIGENCIA_DIAS
                if peor and (v["precio"] not in ("", None) or p["precio"] in ("", None)):
                    return "conservado"
                # Los campos vacíos de la fuente nueva no borran lo que ya se sabía
                sets = [c for c in CAMPOS if c != "url" and p[c] not in ("", None)]
                if peor:  # solo aporta el precio que faltaba; el resto de la ficha mejor se mantiene
                    sets = [c for c in sets if c in ("precio", "moneda", "verificado", "fuente")]
                if p["precio"] in ("", None):
                    # Sin precio nuevo, el anterior conserva su moneda, su fuente y su fecha de consulta
                    sets, t = [c for c in sets if c not in ("moneda", "verificado", "calidad", "fuente")], v["consultado"]
                if sets:
                    self.db.execute(f"UPDATE productos SET {','.join(c + '=?' for c in sets)},consultado=? WHERE id=?", [p[c] for c in sets] + [t, v["id"]])
                if p["precio"] not in ("", None) and p["precio"] != v["precio"]:
                    self.db.execute("INSERT INTO precios VALUES (?,?,?,?)", (v["id"], p["precio"], t, p["fuente"]))
                estado = "actualizado"
            if commit:
                self.db.commit()
        self._marcas = None
        return estado

    def commit(self):
        with self.lock:
            self.db.commit()

    def buscar(self, terminos: list[str], limite: int = 300) -> list[dict]:
        ts = [t for t in terminos if t.isalnum()]
        if not ts:
            return []
        q = " OR ".join(f'"{t}"' for t in ts)
        with self.lock:
            rows = self.db.execute(
                "SELECT p.*, c.tipo_ubicacion, c.provincia, c.localidad, c.evidencia FROM productos_fts f JOIN productos p ON p.id=f.rowid "
                "LEFT JOIN comercios c ON c.dominio=p.dominio WHERE productos_fts MATCH ? ORDER BY bm25(productos_fts, 10, 1, 4, 2) LIMIT ?", (q, limite)).fetchall()
        return [dict(r) for r in rows]

    def marcas(self) -> set[str]:
        if self._marcas is None:
            with self.lock:
                self._marcas = {norm(r[0]) for r in self.db.execute("SELECT marca FROM productos WHERE marca<>'' GROUP BY marca HAVING COUNT(*)>=3")}
        return self._marcas

    def historial(self, producto_id: int) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT precio, fecha, fuente FROM precios WHERE producto_id=? ORDER BY fecha", (producto_id,))]

    # --- comercios ---
    def producto(self, url: str, nombre: str) -> dict | None:
        with self.lock:
            r = self.db.execute("SELECT * FROM productos WHERE url=? AND nombre_norm=?", (url, norm(nombre))).fetchone()
        return dict(r) if r else None

    def comercio(self, dominio: str) -> dict | None:
        with self.lock:
            r = self.db.execute("SELECT * FROM comercios WHERE dominio=?", (dominio,)).fetchone()
        return dict(r) if r else None

    def guardar_comercio(self, c: dict, commit: bool = True) -> bool:
        """Registra un comercio. No degrada una ubicación ya confirmada. Devuelve True si es nuevo."""
        v = self.comercio(c["dominio"])
        t = ahora()
        with self.lock:
            if v is None:
                self.db.execute(
                    "INSERT INTO comercios(dominio,nombre,tipo_ubicacion,provincia,localidad,evidencia,plataforma,fuente,descubierto,ultima_revision) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (c["dominio"], c.get("nombre", ""), c.get("tipo_ubicacion", "desconocida"), c.get("provincia", ""), c.get("localidad", ""),
                     c.get("evidencia", ""), c.get("plataforma", ""), c.get("fuente", ""), t, t))
            elif v["tipo_ubicacion"] != "local" and c.get("tipo_ubicacion") in ("local", "nacional_con_envio") and c.get("tipo_ubicacion") != v["tipo_ubicacion"]:
                self.db.execute("UPDATE comercios SET tipo_ubicacion=?,provincia=?,localidad=?,evidencia=?,ultima_revision=? WHERE dominio=?",
                                (c["tipo_ubicacion"], c.get("provincia", ""), c.get("localidad", ""), c.get("evidencia", ""), t, c["dominio"]))
            if commit:
                self.db.commit()
        return v is None

    def comercios(self, tipo: str = "", limite: int = 500) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT c.*, (SELECT COUNT(*) FROM productos p WHERE p.dominio=c.dominio) AS productos FROM comercios c "
                + ("WHERE tipo_ubicacion=? " if tipo else "") + "ORDER BY 12 DESC LIMIT ?", ((tipo, limite) if tipo else (limite,))).fetchall()
        # La tabla tiene su propia columna "productos" sin usar: vale el conteo, que es la última columna
        return [{**dict(r), "productos": r[len(r) - 1]} for r in rows]

    def marcar_revision(self, dominio: str):
        with self.lock:
            self.db.execute("UPDATE comercios SET ultima_revision=? WHERE dominio=?", (ahora(), dominio))
            self.db.commit()

    def comercios_a_revisar(self, n: int) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM comercios WHERE dominio NOT LIKE '%/%' ORDER BY ultima_revision LIMIT ?", (n,))]

    # --- caché y consultas frecuentes ---
    def cache_get(self, clave: str, ttl_seg: float):
        with self.lock:
            r = self.db.execute("SELECT valor, ts FROM cache WHERE clave=?", (clave,)).fetchone()
        return json.loads(r["valor"]) if r and time.time() - r["ts"] < ttl_seg else None

    def cache_set(self, clave: str, valor):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (clave, json.dumps(valor, ensure_ascii=False), time.time()))
            self.db.commit()

    def registrar_consulta(self, clave: str, texto: str, ubicacion: str, actualizada: bool):
        t = ahora()
        with self.lock:
            self.db.execute(
                "INSERT INTO consultas VALUES (?,?,?,1,?,?) ON CONFLICT(clave) DO UPDATE SET veces=veces+1, ultima=excluded.ultima, "
                "actualizada=COALESCE(excluded.actualizada, actualizada)", (clave, texto, ubicacion, t, t if actualizada else None))
            self.db.commit()

    def consultas_frecuentes(self, n: int) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM consultas ORDER BY veces DESC, ultima DESC LIMIT ?", (n,))]

    def estado(self) -> dict:
        with self.lock:
            g = lambda q: self.db.execute(q).fetchone()[0]
            return dict(productos=g("SELECT COUNT(*) FROM productos"), comercios=g("SELECT COUNT(*) FROM comercios"),
                        comercios_locales=g("SELECT COUNT(*) FROM comercios WHERE tipo_ubicacion='local'"),
                        productos_descubiertos_web=g("SELECT COUNT(*) FROM productos WHERE fuente='web'"), consultas=g("SELECT COUNT(*) FROM consultas"))
