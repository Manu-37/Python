"""
SQLAMetadata.py
---------------
Implémentation IMetadata pour PyBAS.data.DBSQLA (SQLAlchemy).

Emplacement : PyBAS/data/DBSQLA/SQLAMetadata.py

Construit les métadonnées depuis sqlalchemy.inspect() sur la classe mappée.
Aucune dépendance à pg_catalog, clsSQL_Postgre ou clsTableMetadata.

Famille de types canoniques (compatible avec QtFicheVue/QtListeVue) :
    ("NUMERIC",  sous-type) — INTEGER, BIGINT, SMALLINT, FLOAT, DECIMAL
    ("STRING",   sous-type) — VARCHAR, TEXT
    ("BOOLEAN",  "BOOLEAN")
    ("TEMPORAL", sous-type) — DATE, TIMESTAMP, TIMESTAMP_TZ
    ("BINARY",   "BYTEA")   — LargeBinary, clsEncryptedBytes
    ("JSON",     sous-type) — JSON, JSONB
    ("UUID",     "UUID")
    ("OTHER",    db_type)   — tout le reste

NOTE UI :
    get_col_width_car() retourne la largeur en caractères depuis max_length
    ou des valeurs de fallback par type. La conversion en pixels appartient
    à la couche UI (QtMetaHelper).

Usage :
    from PyBAS.data import SQLAMetadata
    meta = SQLAMetadata(cBAS)
"""

from sqlalchemy import inspect as sqla_inspect
from PyBAS.data.IMetadata import IMetadata


# ------------------------------------------------------------------
# Mapping nom de type SQLAlchemy → famille canonique
# ------------------------------------------------------------------
_SQLA_TYPE_MAP = {
    "VARCHAR"           : ("STRING",   "VARCHAR"),
    "CHAR"              : ("STRING",   "CHAR"),
    "TEXT"              : ("STRING",   "TEXT"),
    "STRING"            : ("STRING",   "VARCHAR"),
    "INTEGER"           : ("NUMERIC",  "INTEGER"),
    "BIGINTEGER"        : ("NUMERIC",  "BIGINT"),
    "BIGINT"            : ("NUMERIC",  "BIGINT"),
    "SMALLINTEGER"      : ("NUMERIC",  "SMALLINT"),
    "SMALLINT"          : ("NUMERIC",  "SMALLINT"),
    "FLOAT"             : ("NUMERIC",  "FLOAT"),
    "DOUBLE"            : ("NUMERIC",  "DOUBLE"),
    "NUMERIC"           : ("NUMERIC",  "DECIMAL"),
    "DECIMAL"           : ("NUMERIC",  "DECIMAL"),
    "BOOLEAN"           : ("BOOLEAN",  "BOOLEAN"),
    "DATE"              : ("TEMPORAL", "DATE"),
    "DATETIME"          : ("TEMPORAL", "TIMESTAMP"),
    "TIMESTAMP"         : ("TEMPORAL", "TIMESTAMP_TZ"),
    "LARGEBINARY"       : ("BINARY",   "BYTEA"),
    "BYTEA"             : ("BINARY",   "BYTEA"),
    "CLSENCRYPTEDBYTES" : ("BINARY",   "BYTEA"),  # TypeDecorator sur LargeBinary
    "JSON"              : ("JSON",     "JSON"),
    "JSONB"             : ("JSON",     "JSONB"),
    "UUID"              : ("UUID",     "UUID"),
}

# Largeurs de fallback en caractères par famille — utilisées quand
# max_length n'est pas disponible (types non-STRING).
# TODO UI : ces valeurs servent de base au calcul pixels dans QtMetaHelper.
_LARGEURS_CAR_DEFAUT = {
    "NUMERIC" : 10,
    "STRING"  : 20,
    "BOOLEAN" : 5,
    "TEMPORAL": 20,
    "BINARY"  : 10,
    "JSON"    : 30,
    "UUID"    : 36,
    "OTHER"   : 15,
}


class SQLAMetadata(IMetadata):
    """
    Métadonnées construites depuis sqlalchemy.inspect() sur la classe C.
    Indépendant du SGBDR — fonctionne sur PostgreSQL et MSSQL.
    """

    def __init__(self, classe_c):
        """
        classe_c : classe C finale (ex: cBAS) — classe SQLAlchemy mappée.
        """
        self._classe = classe_c
        self._cols   = self._build_columns()

    # ------------------------------------------------------------------
    # Construction interne
    # ------------------------------------------------------------------

    def _build_columns(self) -> list[dict]:
        mapper   = sqla_inspect(self._classe)
        pk_names = {col.key for col in mapper.mapper.primary_key}
        fk_map   = self._build_fk_map(mapper)
        cols     = []

        for attr in mapper.mapper.column_attrs:
            col      = attr.columns[0]
            nom      = attr.key
            sqla_typ = type(col.type).__name__.upper()
            canon    = _SQLA_TYPE_MAP.get(sqla_typ, ("OTHER", sqla_typ))
            fk_info  = fk_map.get(nom)

            is_identity = (
                getattr(col, "autoincrement", False) is True
                and nom in pk_names
            )

            cols.append({
                "name"          : nom,
                "db_type"       : sqla_typ,
                "canonical_type": canon,
                "max_length"    : getattr(col.type, "length", None),
                "precision"     : getattr(col.type, "precision", None),
                "scale"         : getattr(col.type, "scale", None),
                "nullable"      : col.nullable,
                "is_pk"         : nom in pk_names,
                "is_identity"   : is_identity,
                "is_fk"         : fk_info is not None,
                "fk_schema"     : fk_info["fk_schema"]    if fk_info else None,
                "fk_table"      : fk_info["fk_table"]     if fk_info else None,
                "fk_value_col"  : fk_info["fk_value_col"] if fk_info else None,
                "comment"       : getattr(col, "comment", None),
            })
        return cols

    @staticmethod
    def _build_fk_map(mapper) -> dict:
        fk_map = {}
        for attr in mapper.mapper.column_attrs:
            col = attr.columns[0]
            for fk in col.foreign_keys:
                fk_map[attr.key] = {
                    "fk_schema"   : fk.column.table.schema,
                    "fk_table"    : fk.column.table.name,
                    "fk_value_col": fk.column.key,
                }
        return fk_map

    # ------------------------------------------------------------------
    # Colonnes
    # ------------------------------------------------------------------

    @property
    def columns(self) -> list[str]:
        return [col["name"] for col in self._cols]

    @property
    def primary_keys(self) -> list[str]:
        return [col["name"] for col in self._cols if col["is_pk"]]

    @property
    def display_columns(self) -> list[str]:
        return [
            col["name"] for col in self._cols
            if col["canonical_type"][0] != "BINARY"
        ]

    def get_column(self, col_name: str) -> dict:
        for col in self._cols:
            if col["name"] == col_name:
                return col
        raise KeyError(f"SQLAMetadata | Colonne '{col_name}' introuvable.")

    # ------------------------------------------------------------------
    # Libellés
    # ------------------------------------------------------------------

    @staticmethod
    def _fallback(col_name: str) -> str:
        return col_name.replace("_", " ").title()

    def _label_depuis_comment(self, col_name: str) -> str | None:
        comment = self.get_column(col_name).get("comment")
        if comment and "|" in comment:
            return comment.split("|", 1)[0].strip()
        return None

    def get_col_label(self, col_name: str) -> str:
        return self._label_depuis_comment(col_name) or self._fallback(col_name)

    def get_col_label_court(self, col_name: str) -> str:
        return self._label_depuis_comment(col_name) or self._fallback(col_name)

    def get_col_tooltip(self, col_name: str) -> str | None:
        comment = self.get_column(col_name).get("comment")
        if not comment:
            return None
        if "|" in comment:
            return comment.split("|", 1)[1].strip()
        return comment

    # ------------------------------------------------------------------
    # Présentation — largeur en caractères uniquement
    # TODO UI : conversion en pixels dans QtMetaHelper
    #     largeur_px = get_col_width_car(col) * font_metrics.averageCharWidth()
    # ------------------------------------------------------------------

    def get_col_width_car(self, col_name: str) -> int | None:
        """
        Retourne la largeur en caractères.
        Pour les STRING : depuis max_length si disponible.
        Pour les autres types : valeur de fallback par famille.
        Retourne None si indéterminable — fallback UI à prévoir.
        """
        col     = self.get_column(col_name)
        famille = col["canonical_type"][0]

        if famille == "STRING":
            max_length = col.get("max_length")
            if max_length:
                return min(max_length, 50)  # plafond raisonnable
            return _LARGEURS_CAR_DEFAUT["STRING"]

        return _LARGEURS_CAR_DEFAUT.get(famille)

    def get_col_anchor(self, col_name: str) -> str:
        col = self.get_column(col_name)
        return "e" if col["canonical_type"][0] == "NUMERIC" else "w"

    # ------------------------------------------------------------------
    # Libellé relation
    # ------------------------------------------------------------------

    @property
    def rel_label(self) -> str | None:
        return getattr(self._classe, "__tablename__", None)

    @property
    def rel_tooltip(self) -> str | None:
        return None
