import uuid


class LlavesPublicas:
    def __init__(self, desvincular: bool = False):
        self._desvincular = desvincular
        # This lookup stays in memory and is never written to either output zone.
        self._mapeo = {
            "hogares": {},
            "familias": {},
            "personas": {},
        }

    def hogar(self, llave_privada: str) -> str:
        return self._obtener("hogares", llave_privada)

    def familia(self, llave_privada: str) -> str:
        return self._obtener("familias", llave_privada)

    def persona(self, llave_privada: str) -> str:
        return self._obtener("personas", llave_privada)

    def _obtener(self, tabla: str, llave_privada: str) -> str:
        if not self._desvincular:
            return llave_privada

        mapeo_tabla = self._mapeo[tabla]
        if llave_privada not in mapeo_tabla:
            mapeo_tabla[llave_privada] = uuid.uuid4().hex
        return mapeo_tabla[llave_privada]
