"""
DBFWMetadata.py
---------------
Implémentation IMetadata pour PyBAS.data.DBFW (ORM maison).

Emplacement : PyBAS/data/DBFW/DBFWMetadata.py

Délègue entièrement à clsTableMetadata — aucune logique nouvelle.
clsTableMetadata reste inchangée dans db/.

Usage :
    from PyBAS.data import DBFWMetadata
    meta = DBFWMetadata(entity_class.get_metadata())
"""

from PyBAS.data.IMetadata import IMetadata
from db.clsTableMetadata import clsTableMetadata


class DBFWMetadata(IMetadata):
    """
    Adaptateur IMetadata → clsTableMetadata.
    Wrapping pur — délègue tout, n'ajoute rien.
    """

    def __init__(self, table_metadata: clsTableMetadata):
        self._meta = table_metadata

    # ------------------------------------------------------------------
    # Colonnes
    # ------------------------------------------------------------------

    @property
    def columns(self) -> list[str]:
        return self._meta.columns

    @property
    def primary_keys(self) -> list[str]:
        return self._meta.primary_keys

    @property
    def display_columns(self) -> list[str]:
        return self._meta.display_columns

    def get_column(self, col_name: str) -> dict:
        return self._meta.get_column(col_name)

    # ------------------------------------------------------------------
    # Libellés et tooltips
    # ------------------------------------------------------------------

    def get_col_label(self, col_name: str) -> str:
        return self._meta.get_col_label(col_name)

    def get_col_label_court(self, col_name: str) -> str:
        return self._meta.get_col_label_court(col_name)

    def get_col_tooltip(self, col_name: str) -> str | None:
        return self._meta.get_col_tooltip(col_name)

    # ------------------------------------------------------------------
    # Présentation
    # ------------------------------------------------------------------

    def get_col_width_car(self, col_name: str) -> int | None:
        """Délègue à get_col_largeur_car() de clsTableMetadata."""
        return self._meta.get_col_largeur_car(col_name)

    def get_col_anchor(self, col_name: str) -> str:
        return self._meta.get_col_anchor(col_name)

    # ------------------------------------------------------------------
    # Libellé relation
    # ------------------------------------------------------------------

    @property
    def rel_label(self) -> str | None:
        return self._meta.rel_label

    @property
    def rel_tooltip(self) -> str | None:
        return self._meta.rel_tooltip
