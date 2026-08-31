"""
IMetadata.py
------------
Interface abstraite de métadonnées — indépendante de tout ORM et de tout SGBDR.

Emplacement : PyBAS/data/IMetadata.py

Rôle :
    Contrat minimal consommé par la couche UI (uiQT, uiSTL...)
    pour accéder aux métadonnées d'une entité sans connaître
    l'ORM sous-jacent ni le SGBDR.

Implémentations :
    PyBAS/data/DBFW/DBFWMetadata.py   — délègue à clsTableMetadata (EDFW)
    PyBAS/data/DBSQLA/SQLAMetadata.py — construit depuis sqlalchemy.inspect()

NOTE UI :
    La largeur en caractères (get_col_width_car) est la seule donnée
    de présentation fournie par les métadonnées.
    La conversion en pixels est à la charge de la couche UI :
        largeur_px = get_col_width_car(col) * font_metrics.averageCharWidth()
    La hauteur des champs doit utiliser :
        font_metrics.height() + marge
    Ces calculs appartiennent à un helper UI (ex: QtMetaHelper) — jamais ici.
"""

from abc import ABC, abstractmethod


class IMetadata(ABC):
    """
    Contrat abstrait de métadonnées d'entité.
    Toutes les méthodes retournent des types Python natifs —
    jamais d'objet spécifique à un ORM ou un SGBDR.
    """

    # ------------------------------------------------------------------
    # Colonnes
    # ------------------------------------------------------------------

    @property
    @abstractmethod
    def columns(self) -> list[str]:
        """Noms de toutes les colonnes, dans l'ordre de définition."""
        ...

    @property
    @abstractmethod
    def primary_keys(self) -> list[str]:
        """Noms des colonnes PK."""
        ...

    @property
    @abstractmethod
    def display_columns(self) -> list[str]:
        """
        Colonnes affichables dans la liste.
        Exclut typiquement les colonnes BINARY et les identity purs.
        """
        ...

    @abstractmethod
    def get_column(self, col_name: str) -> dict:
        """
        Retourne le dict descripteur d'une colonne.

        Clés garanties (communes aux deux adapters) :
            name          : str
            is_pk         : bool
            is_fk         : bool
            is_identity   : bool
            nullable      : bool
            canonical_type: tuple(famille, sous-type) ex: ("STRING", "VARCHAR")
            max_length    : int | None
            fk_schema     : str | None
            fk_table      : str | None
            fk_value_col  : str | None
            comment       : str | None
        """
        ...

    # ------------------------------------------------------------------
    # Libellés et tooltips
    # ------------------------------------------------------------------

    @abstractmethod
    def get_col_label(self, col_name: str) -> str:
        """Label long — pour QtFicheVue."""
        ...

    @abstractmethod
    def get_col_label_court(self, col_name: str) -> str:
        """Label court — pour en-têtes de QtListeVue."""
        ...

    @abstractmethod
    def get_col_tooltip(self, col_name: str) -> str | None:
        """Tooltip — commun aux deux vues."""
        ...

    # ------------------------------------------------------------------
    # Présentation — données métier uniquement
    #
    # TODO UI : la conversion largeur_car → pixels appartient à la couche UI.
    #     Utiliser : largeur_px = get_col_width_car(col) * font_metrics.averageCharWidth()
    #     La hauteur des champs doit utiliser : font_metrics.height() + marge
    #     Ces calculs appartiennent à un helper UI (ex: QtMetaHelper).
    # ------------------------------------------------------------------

    @abstractmethod
    def get_col_width_car(self, col_name: str) -> int | None:
        """
        Largeur de la colonne en nombre de caractères.
        Retourne None si non définie — la couche UI applique alors
        un calcul de fallback basé sur max_length ou le type.
        """
        ...

    @abstractmethod
    def get_col_anchor(self, col_name: str) -> str:
        """
        Cadrage horizontal : 'e' (numérique, droite) ou 'w' (texte, gauche).
        Information purement sémantique — indépendante du rendu.
        """
        ...

    # ------------------------------------------------------------------
    # Libellé relation
    # ------------------------------------------------------------------

    @property
    @abstractmethod
    def rel_label(self) -> str | None:
        """Label de la relation/table — depuis référentiel IHM si dispo."""
        ...

    @property
    @abstractmethod
    def rel_tooltip(self) -> str | None:
        """Tooltip de la relation — depuis référentiel IHM si dispo."""
        ...
