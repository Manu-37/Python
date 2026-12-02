import pyodbc
from sysclasses.clsDBA_SQL import clsDBA_SQL
from db.clsTableMetadata import clsTableMetadata

# Mapping type SQL Server -> (catégorie canonique, sous-type canonique).
# Les sous-types reprennent ceux de clsSQL_Postgre lorsqu'un équivalent existe,
# pour que les consommateurs du mapping (BaseRef_Manager...) ne voient pas de différence.
_TYPE_MAPPING = {
    # --- NUMERIC ---
    "tinyint"          : ("NUMERIC", "SMALLINT"),
    "smallint"         : ("NUMERIC", "SMALLINT"),
    "int"              : ("NUMERIC", "INTEGER"),
    "bigint"           : ("NUMERIC", "BIGINT"),
    "decimal"          : ("NUMERIC", "DECIMAL"),
    "numeric"          : ("NUMERIC", "DECIMAL"),
    "money"            : ("NUMERIC", "DECIMAL"),
    "smallmoney"       : ("NUMERIC", "DECIMAL"),
    "real"             : ("NUMERIC", "FLOAT"),
    "float"            : ("NUMERIC", "DOUBLE"),
    # --- STRING ---
    "varchar"          : ("STRING", "VARCHAR"),
    "nvarchar"         : ("STRING", "VARCHAR"),
    "char"             : ("STRING", "CHAR"),
    "nchar"            : ("STRING", "CHAR"),
    "text"             : ("STRING", "TEXT"),
    "ntext"            : ("STRING", "TEXT"),
    "sysname"          : ("STRING", "NAME"),
    # --- BOOLEAN ---
    "bit"              : ("BOOLEAN", "BOOLEAN"),
    # --- TEMPORAL ---
    "date"             : ("TEMPORAL", "DATE"),
    "smalldatetime"    : ("TEMPORAL", "TIMESTAMP"),
    "datetime"         : ("TEMPORAL", "TIMESTAMP"),
    "datetime2"        : ("TEMPORAL", "TIMESTAMP"),
    "datetimeoffset"   : ("TEMPORAL", "TIMESTAMP_TZ"),
    "time"             : ("TEMPORAL", "TIME"),
    # --- BINARY ---
    "binary"           : ("BINARY", "BYTEA"),
    "varbinary"        : ("BINARY", "BYTEA"),
    "image"            : ("BINARY", "BYTEA"),
    "timestamp"        : ("BINARY", "BYTEA"),     # rowversion
    "rowversion"       : ("BINARY", "BYTEA"),
    # --- JSON (SQL Server 2025) ---
    "json"             : ("JSON", "JSON"),
    # --- UUID ---
    "uniqueidentifier" : ("UUID", "UUID"),
}


class clsSQL_MSSQL(clsDBA_SQL):
    """
    Moteur SQL Server (pyodbc). Pendant de clsSQL_Postgre.

    Particularités par rapport à PostgreSQL :
      - marqueur de paramètre '?' ;
      - RETURNING remplacé par OUTPUT INSERTED / OUTPUT DELETED ;
      - transactions : pyodbc est en autocommit=False, comme psycopg2 ;
      - pyodbc traite un paramètre None comme UNE valeur NULL (psycopg2 : "pas de paramètre") :
        execute_select / execute_non_query sont donc redéfinis ;
      - execute_many (nouveau) : chargement en masse, fast_executemany activé.
    """

    # Paramètres de connexion surchargeables (sous-classe ou affectation sur l'instance)
    DRIVER                   = "ODBC Driver 18 for SQL Server"
    ENCRYPT                  = "yes"
    TRUST_SERVER_CERTIFICATE = "yes"   # serveur local à certificat auto-signé
    LOGIN_TIMEOUT            = 15      # secondes

    def __init__(self, log):
        super().__init__(log)

    # =========================================================================
    # Connexion
    # =========================================================================

    @staticmethod
    def _odbc_val(valeur) -> str:
        """Protège une valeur de chaîne ODBC (accolades) — utile pour les mots de passe."""
        return "{" + str(valeur).replace("}", "}}") + "}"

    def connect(self, host, port, dbname, user, pwd):
        try:
            chaine = (
                f"DRIVER={{{self.DRIVER}}};"
                f"SERVER={host},{port};"
                f"DATABASE={self._odbc_val(dbname)};"
                f"UID={self._odbc_val(user)};"
                f"PWD={self._odbc_val(pwd)};"
                f"Encrypt={self.ENCRYPT};"
                f"TrustServerCertificate={self.TRUST_SERVER_CERTIFICATE};"
            )
            self._connection = pyodbc.connect(
                chaine, autocommit=False, timeout=self.LOGIN_TIMEOUT
            )
            self._log.debug(f"SQL | Connexion établie : {dbname} sur {host}:{port}")
        except Exception as e:
            # La chaîne de connexion n'est jamais journalisée (mot de passe).
            self._log.error(f"SQL | Échec connexion : {e}")
            raise

    def _get_cursor(self):
        if not self._connection:
            raise ConnectionError("Aucune connexion active.")
        return self._connection.cursor()

    def begin(self):
        if self._connection:
            self._log.debug("SQL | BEGIN")

    def commit(self):
        if self._connection:
            self._connection.commit()
            self._log.debug("SQL | COMMIT")

    def rollback(self):
        if self._connection:
            self._connection.rollback()
            self._log.warning("SQL | ROLLBACK")

    # =========================================================================
    # Exécution (redéfinition : gestion de params=None propre à pyodbc)
    # =========================================================================

    @staticmethod
    def _executer(cursor, command: str, params):
        if params:
            cursor.execute(command, tuple(params))
        else:
            cursor.execute(command)

    def execute_select(self, command: str, params: tuple = None, as_dict: bool = True):
        try:
            self._log.debug(f"Exécution SQL : {command} | params={params}")
            cursor = self._get_cursor()
            self._executer(cursor, command, params)
            if as_dict:
                columns = [col[0] for col in cursor.description]
                self._log.debug(f"Colonnes retournées : {columns}")
                dataset = [dict(zip(columns, row)) for row in cursor.fetchall()]
                cursor.close()
                return dataset
            return cursor
        except Exception as e:
            self._log.error(f"SQL : {command}, params={params}  | Erreur Lecture : {e}")
            raise

    def execute_non_query(self, command: str, params: tuple = None):
        cursor = None
        try:
            cursor = self._get_cursor()
            self._executer(cursor, command, params)
            return cursor.rowcount
        except Exception as e:
            self._log.error(f"SQL : {command}, params={params}  | Erreur Action : {e}")
            raise
        finally:
            if cursor:
                cursor.close()

    def execute_many(self, command: str, lignes: list) -> int:
        """
        Exécute `command` pour chaque tuple de `lignes` (chargement en masse).
        fast_executemany envoie le lot en une fois : ~70 000 lignes en quelques secondes.
        Retourne le nombre de lignes traitées. Lève l'exception en cas d'échec
        (rollback à la charge de l'appelant).
        Précaution : les valeurs d'une même colonne doivent être de même type
        (pas de mélange int / str) ; None est accepté.
        """
        if not lignes:
            return 0
        cursor = None
        try:
            self._log.debug(f"Exécution SQL (lot de {len(lignes)}) : {command}")
            cursor = self._get_cursor()
            cursor.fast_executemany = True
            cursor.executemany(command, [tuple(l) for l in lignes])
            return len(lignes)
        except Exception as e:
            self._log.error(f"SQL : {command} (lot de {len(lignes)}) | Erreur Action : {e}")
            raise
        finally:
            if cursor:
                cursor.close()

    # =========================================================================
    # Métadonnées — méthodes publiques
    # =========================================================================

    def get_table_metadata(self, schema: str, table: str) -> clsTableMetadata:
        """
        Retourne les métadonnées complètes d'une TABLE :
        colonnes, types, PK, FK, identity, comments (propriété étendue MS_Description).
        """
        rows    = self.execute_select(self._sql_colonnes(), (schema, table))
        pk_set  = self._fetch_pk_set(schema, table)
        fk_map  = self._fetch_fk_map(schema, table)
        com_map = self._fetch_comment_map(schema, table)

        canonical_rows = self._build_metadata_columns(
            rows    = rows,
            pk_set  = pk_set,
            fk_map  = fk_map,
            com_map = com_map,
        )

        self._log.debug(f"get_table_metadata | {schema}.{table} — {len(canonical_rows)} colonnes")
        return clsTableMetadata(table, canonical_rows)

    def get_view_metadata(self, schema: str, view: str) -> clsTableMetadata:
        """
        Retourne les métadonnées d'une VUE : colonnes, types, comments.
        Pas de PK ni FK — non pertinents sur une vue.
        """
        rows    = self.execute_select(self._sql_colonnes(), (schema, view))
        com_map = self._fetch_comment_map(schema, view)

        canonical_rows = self._build_metadata_columns(
            rows    = rows,
            pk_set  = set(),
            fk_map  = {},
            com_map = com_map,
        )

        self._log.debug(f"get_view_metadata | {schema}.{view} — {len(canonical_rows)} colonnes")
        return clsTableMetadata(view, canonical_rows)

    def get_mview_metadata(self, schema: str, mview: str) -> clsTableMetadata:
        """
        SQL Server n'a pas de vue matérialisée au sens PostgreSQL (l'équivalent,
        la vue indexée, est une vue ordinaire pour le catalogue). Même traitement
        que get_view_metadata ; list_relations() ne retourne jamais 'MVIEW'.
        """
        return self.get_view_metadata(schema, mview)

    def list_schemas(self) -> list[str]:
        """
        Retourne les noms des schémas utilisateur, dbo compris.
        Exclus : guest (2), INFORMATION_SCHEMA (3), sys (4) et les rôles fixes db_* (>= 16384).
        """
        sql = """
            SELECT name AS schema_nom
            FROM sys.schemas
            WHERE schema_id NOT IN (2, 3, 4)
              AND schema_id < 16384
            ORDER BY name
        """
        rows = self.execute_select(sql, ())
        schemas = [r["schema_nom"] for r in rows]
        self._log.debug(f"list_schemas | {len(schemas)} schéma(s) trouvé(s)")
        return schemas

    def list_relations(self, schema: str) -> list[dict]:
        """
        Retourne les relations (tables, vues) d'un schéma.
        Chaque élément : {"rel_nom": str, "rel_type": "TABLE"|"VIEW"}.
        """
        sql = """
            SELECT o.name AS rel_nom,
                   CASE o.type WHEN 'U' THEN 'TABLE' WHEN 'V' THEN 'VIEW' END AS rel_type
            FROM sys.objects o
            JOIN sys.schemas s ON s.schema_id = o.schema_id
            WHERE s.name = ?
              AND o.type IN ('U', 'V')
              AND o.is_ms_shipped = 0
            ORDER BY o.name
        """
        rows = self.execute_select(sql, (schema,))
        relations = [{"rel_nom": r["rel_nom"], "rel_type": r["rel_type"]} for r in rows]
        self._log.debug(f"list_relations | {schema} — {len(relations)} relation(s)")
        return relations

    # =========================================================================
    # Métadonnées — méthodes privées
    # =========================================================================

    def _sql_colonnes(self) -> str:
        """
        Requête catalogue (sys.*) commune tables et vues.
        information_schema.columns n'expose pas IDENTITY : on passe par sys.columns.
        Les alias reprennent ceux de la version PostgreSQL.
        """
        return """
            SELECT
                c.name                                              AS column_name,
                t.name                                              AS data_type,
                CASE WHEN t.name IN ('char','varchar','binary','varbinary')
                          THEN CASE WHEN c.max_length = -1 THEN NULL ELSE c.max_length END
                     WHEN t.name IN ('nchar','nvarchar')
                          THEN CASE WHEN c.max_length = -1 THEN NULL ELSE c.max_length / 2 END
                     ELSE NULL END                                  AS character_maximum_length,
                CASE WHEN t.name IN ('tinyint','smallint','int','bigint','decimal','numeric',
                                     'money','smallmoney','real','float')
                     THEN c.precision ELSE NULL END                 AS numeric_precision,
                CASE WHEN t.name IN ('decimal','numeric')
                     THEN c.scale ELSE NULL END                     AS numeric_scale,
                CASE c.is_nullable WHEN 1 THEN 'YES' ELSE 'NO' END  AS is_nullable,
                dc.definition                                       AS column_default,
                CASE c.is_identity WHEN 1 THEN 'YES' ELSE 'NO' END  AS is_identity,
                CASE c.is_identity WHEN 1 THEN 'ALWAYS' ELSE NULL END AS identity_generation,
                c.column_id                                         AS ordinal_position
            FROM sys.columns c
            JOIN sys.objects o  ON o.object_id    = c.object_id
            JOIN sys.schemas s  ON s.schema_id    = o.schema_id
            JOIN sys.types   t  ON t.user_type_id = c.user_type_id
            LEFT JOIN sys.default_constraints dc ON dc.object_id = c.default_object_id
            WHERE s.name = ?
              AND o.name = ?
              AND o.type IN ('U', 'V')
            ORDER BY c.column_id
        """

    def _fetch_pk_set(self, schema: str, table: str) -> set:
        """Retourne le set des noms de colonnes de la clé primaire."""
        sql = """
            SELECT col.name AS column_name
            FROM sys.indexes i
            JOIN sys.index_columns ic ON ic.object_id = i.object_id
                                     AND ic.index_id  = i.index_id
            JOIN sys.columns col      ON col.object_id = ic.object_id
                                     AND col.column_id = ic.column_id
            JOIN sys.objects o        ON o.object_id  = i.object_id
            JOIN sys.schemas s        ON s.schema_id  = o.schema_id
            WHERE i.is_primary_key = 1
              AND s.name = ?
              AND o.name = ?
        """
        rows = self.execute_select(sql, (schema, table))
        pk_set = {r["column_name"] for r in rows}
        self._log.debug(f"_fetch_pk_set | {schema}.{table} : {pk_set}")
        return pk_set

    def _fetch_fk_map(self, schema: str, table: str) -> dict:
        """
        Retourne un dict {col_locale: {fk_schema, fk_table, fk_value_col}}.
        """
        sql = """
            SELECT
                pc.name   AS col_locale,
                rs.name   AS fk_schema,
                ro.name   AS fk_table,
                rc.name   AS fk_value_col
            FROM sys.foreign_key_columns fkc
            JOIN sys.objects o   ON o.object_id   = fkc.parent_object_id
            JOIN sys.schemas s   ON s.schema_id   = o.schema_id
            JOIN sys.columns pc  ON pc.object_id  = fkc.parent_object_id
                                AND pc.column_id  = fkc.parent_column_id
            JOIN sys.objects ro  ON ro.object_id  = fkc.referenced_object_id
            JOIN sys.schemas rs  ON rs.schema_id  = ro.schema_id
            JOIN sys.columns rc  ON rc.object_id  = fkc.referenced_object_id
                                AND rc.column_id  = fkc.referenced_column_id
            WHERE s.name = ?
              AND o.name = ?
        """
        rows = self.execute_select(sql, (schema, table))
        fk_map = {
            r["col_locale"]: {
                "fk_schema"   : r["fk_schema"],
                "fk_table"    : r["fk_table"],
                "fk_value_col": r["fk_value_col"],
            }
            for r in rows
        }
        self._log.debug(f"_fetch_fk_map | {schema}.{table} : {fk_map}")
        return fk_map

    def _fetch_comment_map(self, schema: str, obj_name: str) -> dict:
        """
        Retourne un dict {ordinal_position: comment} depuis les propriétés étendues
        'MS_Description' (équivalent des COMMENT ON COLUMN de PostgreSQL).
        """
        sql = """
            SELECT
                c.column_id                  AS ordinal_position,
                CAST(ep.value AS NVARCHAR(MAX)) AS comment
            FROM sys.columns c
            JOIN sys.objects o  ON o.object_id = c.object_id
            JOIN sys.schemas s  ON s.schema_id = o.schema_id
            LEFT JOIN sys.extended_properties ep
                   ON ep.class    = 1
                  AND ep.major_id = c.object_id
                  AND ep.minor_id = c.column_id
                  AND ep.name     = 'MS_Description'
            WHERE s.name = ?
              AND o.name = ?
            ORDER BY c.column_id
        """
        rows = self.execute_select(sql, (schema, obj_name))
        com_map = {r["ordinal_position"]: r["comment"] for r in rows}
        self._log.debug(f"_fetch_comment_map | {schema}.{obj_name} : {len(com_map)} comments")
        return com_map

    def _build_metadata_columns(self,
                                rows    : list[dict],
                                pk_set  : set,
                                fk_map  : dict,
                                com_map : dict) -> list[dict]:
        """
        Construit la liste canonical_rows alimentant clsTableMetadata.
        Même structure que clsSQL_Postgre._build_metadata_columns.
        """
        canonical_rows = []

        for row in rows:
            col_name = row["column_name"]
            fk_info  = fk_map.get(col_name)

            canonical_rows.append({
                "name"                : col_name,
                "db_type"             : row["data_type"],
                "canonical_type"      : self.map_to_canonical(row["data_type"]),
                "max_length"          : row["character_maximum_length"],
                "precision"           : row["numeric_precision"],
                "scale"               : row["numeric_scale"],
                "nullable"            : row["is_nullable"] == "YES",
                "is_pk"               : col_name in pk_set,
                "is_identity"         : row["is_identity"] == "YES",
                "identity_generation" : row["identity_generation"],
                "default"             : row["column_default"],
                "comment"             : com_map.get(row["ordinal_position"]),
                # FK — None sur tous les champs si colonne non FK
                "is_fk"               : fk_info is not None,
                "fk_schema"           : fk_info["fk_schema"]    if fk_info else None,
                "fk_table"            : fk_info["fk_table"]     if fk_info else None,
                "fk_value_col"        : fk_info["fk_value_col"] if fk_info else None,
            })

        return canonical_rows

    # =========================================================================
    # CRUD
    # =========================================================================

    @staticmethod
    def _output(returning_columns, pseudo_table: str) -> str:
        """Construit la clause OUTPUT (INSERTED pour insert/update, DELETED pour delete)."""
        cols = [returning_columns] if isinstance(returning_columns, str) else list(returning_columns)
        return "OUTPUT " + ", ".join(f"{pseudo_table}.{c}" for c in cols)

    @staticmethod
    def _fetch_returning(cursor):
        """Lit la ligne OUTPUT et la retourne sous forme de tuple (comme psycopg2)."""
        try:
            row = cursor.fetchone()
            return tuple(row) if row is not None else None
        finally:
            cursor.close()

    def insert(self, schema, table, columns, values, returning_columns=None):
        columns_sql  = ", ".join(columns)
        placeholders = ", ".join([self.placeholder] * len(columns))
        output_sql   = (self._output(returning_columns, "INSERTED") + " ") if returning_columns else ""
        sql = f"INSERT INTO {schema}.{table} ({columns_sql}) {output_sql}VALUES ({placeholders})"

        cursor = self._get_cursor()
        cursor.execute(sql, tuple(values))

        if returning_columns:
            return self._fetch_returning(cursor)
        cursor.close()
        return None

    def update(self, schema, table, columns, values,
               where_conditions: dict, returning_columns=None):
        if not columns:
            return None

        set_clause   = ", ".join(f"{col} = {self.placeholder}" for col in columns)
        where_clause = " AND ".join(f"{col} = {self.placeholder}" for col in where_conditions)
        output_sql   = (self._output(returning_columns, "INSERTED") + " ") if returning_columns else ""

        sql = f"UPDATE {schema}.{table} SET {set_clause} {output_sql}WHERE {where_clause}"

        cursor = self._get_cursor()
        cursor.execute(sql, tuple(values) + tuple(where_conditions.values()))

        if returning_columns:
            return self._fetch_returning(cursor)
        cursor.close()
        return None

    def delete(self, schema, table, where_conditions: dict, returning_columns=None):
        where_clause = " AND ".join(f"{col} = {self.placeholder}" for col in where_conditions)
        output_sql   = (self._output(returning_columns, "DELETED") + " ") if returning_columns else ""
        sql = f"DELETE FROM {schema}.{table} {output_sql}WHERE {where_clause}"

        cursor = self._get_cursor()
        cursor.execute(sql, tuple(where_conditions.values()))

        if returning_columns:
            return self._fetch_returning(cursor)
        cursor.close()
        return None

    # =========================================================================
    # Propriétés et mapping
    # =========================================================================

    @property
    def placeholder(self) -> str:
        return "?"

    @property
    def TYPE_MAPPING(self):
        return _TYPE_MAPPING

    def map_to_canonical(self, db_type: str):
        return self.TYPE_MAPPING.get(db_type.lower(), ("OTHER", db_type.upper()))