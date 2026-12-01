"""SQLite storage. Each request owns a connection; writes use short transactions."""
import json
from contextlib import contextmanager
from pathlib import Path
import re
import sqlite3

from .errors import bad_request, conflict, not_found

SEED = Path(__file__).resolve().parent / "data" / "initial_catalog.json"
SCHEMA_VERSION = "1"
PRODUCT_LIMITS = {
    "name": 300,
    "unit": 40,
    "temperature": 12000,
    "adr": 2000,
    "non_tariff_measures": 5000,
    "hs_code": 100,
    "notes": 12000,
}
MANUFACTURER_LIMITS = {"name": 300, "notes": 12000}
_UN = re.compile(r"\bUN\s*\d{4}\b", re.IGNORECASE)
_REF = re.compile(r"\bREF\b", re.IGNORECASE)


def casefold(value):
    return (value or "").casefold()


def has_un(value):
    return int(bool(_UN.search(value or "")))


def has_ref(value):
    return int(bool(_REF.search(value or "")))


def _text_fields(data, limits):
    result = {}
    for key, limit in limits.items():
        value = data.get(key, "")
        if not isinstance(value, str):
            raise bad_request(f"Поле «{key}» должно быть текстом.")
        value = value.strip()
        if "\x00" in value:
            raise bad_request(f"Поле «{key}» содержит недопустимый символ.")
        if len(value) > limit:
            raise bad_request(f"Поле «{key}» слишком длинное (не более {limit} символов).")
        result[key] = value
    if not result["name"]:
        raise bad_request("Укажите название.")
    return result


def _positive_int(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise bad_request(f"Некорректное значение: {label}.")
    return value


def _validate_keys(data, allowed):
    if not isinstance(data, dict) or set(data) - set(allowed):
        raise bad_request("Некорректные поля запроса.")


class Store:
    def __init__(self, path, seed_path=SEED):
        self.path = Path(path).expanduser().resolve()
        self.seed_path = Path(seed_path)

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
        connection.create_function("casefold", 1, casefold, deterministic=True)
        connection.create_function("has_un", 1, has_un, deterministic=True)
        connection.create_function("has_ref", 1, has_ref, deterministic=True)
        try:
            yield connection
        finally:
            connection.close()  # An unfinished transaction is rolled back.

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        was_missing = not self.path.exists()
        with self.connection() as db:
            if was_missing:
                try:
                    self.path.chmod(0o600)
                except OSError:
                    pass  # On Windows, use filesystem ACLs instead.
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS manufacturers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL UNIQUE,
                notes TEXT NOT NULL DEFAULT '',
                source_row INTEGER,
                revision INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                manufacturer_id INTEGER NOT NULL REFERENCES manufacturers(id) ON DELETE RESTRICT,
                name TEXT NOT NULL,
                unit TEXT NOT NULL DEFAULT '',
                temperature TEXT NOT NULL DEFAULT '',
                adr TEXT NOT NULL DEFAULT '',
                non_tariff_measures TEXT NOT NULL DEFAULT '',
                hs_code TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                source_row INTEGER,
                revision INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS products_manufacturer_idx ON products(manufacturer_id)")
            schema = db.execute("SELECT value FROM metadata WHERE key = 'schema_version'").fetchone()
            if schema is None:
                if db.execute("SELECT COUNT(*) FROM products").fetchone()[0] or db.execute("SELECT COUNT(*) FROM manufacturers").fetchone()[0]:
                    raise RuntimeError("Database contains data but has no schema version; refusing to re-import")
                seed = json.loads(self.seed_path.read_text(encoding="utf-8"))
                for manufacturer in seed["manufacturers"]:
                    cursor = db.execute(
                        "INSERT INTO manufacturers (name, name_key, notes, source_row) VALUES (?, ?, ?, ?)",
                        (manufacturer["name"], casefold(manufacturer["name"]), manufacturer["notes"], manufacturer["source_row"]),
                    )
                    for product in manufacturer["products"]:
                        db.execute("""INSERT INTO products
                            (manufacturer_id, name, unit, temperature, adr, non_tariff_measures, hs_code, notes, source_row)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
                            cursor.lastrowid, product["name"], product["unit"], product["temperature"], product["adr"],
                            product["non_tariff_measures"], product["hs_code"], product["notes"], product["source_row"],
                        ))
                db.execute("INSERT INTO metadata (key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
                db.execute("INSERT INTO metadata (key, value) VALUES ('initial_source', ?)", (seed["source"],))
            elif schema["value"] != SCHEMA_VERSION:
                raise RuntimeError(f"Unsupported database schema version: {schema['value']}")
            db.commit()

    def summary(self):
        with self.connection() as db:
            db.execute("BEGIN")
            stats = dict(db.execute("""SELECT COUNT(*) AS products,
                COALESCE(SUM(has_ref(temperature)), 0) AS ref,
                COALESCE(SUM(has_un(adr)), 0) AS un FROM products""").fetchone())
            stats["manufacturers"] = db.execute("SELECT COUNT(*) FROM manufacturers").fetchone()[0]
            db.commit()
            return stats

    def manufacturers(self, search=""):
        with self.connection() as db:
            rows = db.execute("""SELECT m.id, m.name, m.notes, m.source_row, m.revision, m.updated_at,
                    COUNT(p.id) AS product_count
                FROM manufacturers m LEFT JOIN products p ON p.manufacturer_id = m.id
                WHERE instr(casefold(m.name || ' ' || m.notes), casefold(?)) > 0
                GROUP BY m.id ORDER BY casefold(m.name), m.id""", (search,)).fetchall()
            return [dict(row) for row in rows]

    def products(self, search="", manufacturer_id=None, marker="all", page=1, page_size=20):
        clauses = ["instr(casefold(p.name || ' ' || m.name || ' ' || p.unit || ' ' || p.temperature || ' ' || p.adr || ' ' || p.non_tariff_measures || ' ' || p.hs_code || ' ' || p.notes || ' ' || m.notes), casefold(?)) > 0"]
        params = [search]
        if manufacturer_id is not None:
            clauses.append("p.manufacturer_id = ?")
            params.append(manufacturer_id)
        if marker == "ref":
            clauses.append("has_ref(p.temperature) = 1")
        elif marker == "un":
            clauses.append("has_un(p.adr) = 1")
        elif marker != "all":
            raise bad_request("Неизвестный фильтр.")
        where = " AND ".join(clauses)
        with self.connection() as db:
            db.execute("BEGIN")
            total = db.execute(f"SELECT COUNT(*) FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id WHERE {where}", params).fetchone()[0]
            rows = db.execute(f"""SELECT p.*, m.name AS manufacturer_name, m.notes AS manufacturer_notes
                FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id WHERE {where}
                ORDER BY casefold(m.name), casefold(p.name), p.id LIMIT ? OFFSET ?""",
                (*params, page_size, (page - 1) * page_size)).fetchall()
            db.commit()
        return {"items": [dict(row) for row in rows], "total": total, "page": page, "page_size": page_size}

    @staticmethod
    def _manufacturer(db, manufacturer_id):
        row = db.execute("""SELECT m.id, m.name, m.notes, m.source_row, m.revision, m.updated_at,
            (SELECT COUNT(*) FROM products WHERE manufacturer_id = m.id) AS product_count
            FROM manufacturers m WHERE m.id = ?""", (manufacturer_id,)).fetchone()
        if row is None:
            raise not_found("Производитель не найден.")
        return dict(row)

    @staticmethod
    def _product(db, product_id):
        row = db.execute("""SELECT p.*, m.name AS manufacturer_name, m.notes AS manufacturer_notes
            FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id WHERE p.id = ?""", (product_id,)).fetchone()
        if row is None:
            raise not_found("Товар не найден.")
        return dict(row)

    def get_product(self, product_id):
        with self.connection() as db:
            return self._product(db, product_id)

    def create_manufacturer(self, data):
        _validate_keys(data, MANUFACTURER_LIMITS)
        fields = _text_fields(data, MANUFACTURER_LIMITS)
        with self.connection() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                cursor = db.execute("INSERT INTO manufacturers (name, name_key, notes) VALUES (?, ?, ?)",
                                    (fields["name"], casefold(fields["name"]), fields["notes"]))
                result = self._manufacturer(db, cursor.lastrowid)
                db.commit()
                return result
            except sqlite3.IntegrityError as exc:
                raise conflict("Производитель с таким названием уже существует.") from exc

    def update_manufacturer(self, manufacturer_id, data):
        _validate_keys(data, (*MANUFACTURER_LIMITS, "revision"))
        fields = _text_fields(data, MANUFACTURER_LIMITS)
        revision = _positive_int(data.get("revision"), "revision")
        with self.connection() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                current = self._manufacturer(db, manufacturer_id)
                if current["revision"] != revision:
                    raise conflict("Производитель уже изменён другим пользователем. Обновите данные.")
                db.execute("""UPDATE manufacturers SET name=?, name_key=?, notes=?, revision=revision+1,
                    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id=?""",
                    (fields["name"], casefold(fields["name"]), fields["notes"], manufacturer_id))
                result = self._manufacturer(db, manufacturer_id)
                db.commit()
                return result
            except sqlite3.IntegrityError as exc:
                raise conflict("Производитель с таким названием уже существует.") from exc

    def delete_manufacturer(self, manufacturer_id, revision):
        _positive_int(revision, "revision")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._manufacturer(db, manufacturer_id)
            if current["revision"] != revision:
                raise conflict("Производитель уже изменён другим пользователем. Обновите данные.")
            if current["product_count"]:
                raise conflict("Нельзя удалить производителя, пока у него есть товары.")
            db.execute("DELETE FROM manufacturers WHERE id=?", (manufacturer_id,))
            db.commit()

    def create_product(self, data):
        _validate_keys(data, (*PRODUCT_LIMITS, "manufacturer_id"))
        fields = _text_fields(data, PRODUCT_LIMITS)
        manufacturer_id = _positive_int(data.get("manufacturer_id"), "manufacturer_id")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._manufacturer(db, manufacturer_id)
            cursor = db.execute("""INSERT INTO products
                (manufacturer_id, name, unit, temperature, adr, non_tariff_measures, hs_code, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (manufacturer_id, *(fields[key] for key in PRODUCT_LIMITS)))
            result = self._product(db, cursor.lastrowid)
            db.commit()
            return result

    def update_product(self, product_id, data):
        _validate_keys(data, (*PRODUCT_LIMITS, "manufacturer_id", "revision"))
        fields = _text_fields(data, PRODUCT_LIMITS)
        manufacturer_id = _positive_int(data.get("manufacturer_id"), "manufacturer_id")
        revision = _positive_int(data.get("revision"), "revision")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._product(db, product_id)
            if current["revision"] != revision:
                raise conflict("Товар уже изменён другим пользователем. Скопируйте свои изменения и обновите данные.")
            self._manufacturer(db, manufacturer_id)
            db.execute("""UPDATE products SET manufacturer_id=?, name=?, unit=?, temperature=?, adr=?,
                non_tariff_measures=?, hs_code=?, notes=?, revision=revision+1,
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id=?""",
                (manufacturer_id, *(fields[key] for key in PRODUCT_LIMITS), product_id))
            result = self._product(db, product_id)
            db.commit()
            return result

    def delete_product(self, product_id, revision):
        _positive_int(revision, "revision")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._product(db, product_id)
            if current["revision"] != revision:
                raise conflict("Товар уже изменён другим пользователем. Обновите данные.")
            db.execute("DELETE FROM products WHERE id=?", (product_id,))
            db.commit()
