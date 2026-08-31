# ui/views/gestion_bases/bas_controleur.py

from sysclasses.ui import QtControleur
from sysclasses import clsLOG
from db.db_baseref.SQLAlchemy.public.bas import cBAS


class BasControleur(QtControleur):
    """
    Contrôleur de la page Bases de données.
    Toute la logique générique est dans QtControleur.
    """

    _classe_entite = cBAS
    _ordre_tri     = cBAS.BAS_NOM

    def __init__(self, **kwargs):
        clsLOG.debug("BasControleur : initialisation")
        super().__init__(**kwargs)
        clsLOG.debug("BasControleur initialisé")
