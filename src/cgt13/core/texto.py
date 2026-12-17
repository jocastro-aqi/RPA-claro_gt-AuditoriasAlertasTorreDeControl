"""Normalización de texto de pantalla y de datos."""
import re
import unicodedata

# Página de códigos de PISA: algunas letras llegan cambiadas.
_ARTEFACTOS = str.maketrans({"¦": "Ñ", "î": "ó", "þ": "ú", "©": "ñ"})


def normalizar(texto: str) -> str:
    """Sin tildes, mayúsculas y espacios simples: para comparar anclas."""
    texto = (texto or "").translate(_ARTEFACTOS)
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sin_tildes.upper().split())


def solo_digitos(valor) -> str:
    """Número de orden: solo dígitos (2.3). 'PISAOS26814106' -> '26814106'."""
    return re.sub(r"\D", "", str(valor or ""))


def contiene_todas(texto_normalizado: str, anclas) -> bool:
    return all(normalizar(a) in texto_normalizado for a in anclas)


def contiene_alguna(texto_normalizado: str, anclas) -> bool:
    return any(normalizar(a) in texto_normalizado for a in anclas)
