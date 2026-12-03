# db/db_meteo/clsMeteo.py
from ..clsEntity_ABS import clsEntity_ABS
from sysclasses.clsLOG import clsLOG

class clsMeteo(clsEntity_ABS):
    """
    L'Ancre de la base DB_Meteo : nom symbolique (registre db_baseref) et moteur.
    """
    _DB_SYMBOLIC_NAME = "METEO"
    _DB_TYPE          = "MSSQL"

    def __init__(self, **kwargs):
        from sysclasses.clsDBAManager import clsDBAManager
        self.ogLog     = clsLOG()
        self.ogManager = clsDBAManager()
        self.ogEngine  = self.ogManager.get_db(self._DB_SYMBOLIC_NAME, db_type=self._DB_TYPE)
        super().__init__(**kwargs)
