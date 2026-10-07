"""A study's name as the patient reads it (ADR 0081).

LabWin's nomenclator names are an index: upper case, the subject first
(«COLONIAS RECUENTO DE», «PLAQUETAS,RECUENTO DE»). The summary and the
closing show them in reading order and sentence case: «Recuento de
colonias». Conservative on purpose — acronyms («TSH», «HIV», «IgG»), letters
(«Vitamina A»), numbers and words already in mixed case stay as they are; it
reorders, lowers and puts back the accents of common words (and «-ción»),
never rewrites a word.
"""

from __future__ import annotations

import re

# Prepositions that end an inverted index name: «… RECUENTO DE».
_TRAILING = ("DE LA", "DEL", "DE")

# What an inverted name measures; only these are moved to the front, so
# «ETANOL TEST TOTAL DE» is not turned into «Total de etanol test».
_OPERATIONS = frozenset(
    {
        "RECUENTO", "TIEMPO", "PRUEBA", "REACCION", "TEST", "DOSAJE", "CONSUMO",
        "RETRACCION", "CRISTALIZACION", "PROTEINAS", "EXTRACCION",
    }
)  # fmt: skip

# Short words that are Spanish, not acronyms: lowered with the rest.
_WORDS = frozenset(
    {
        "DE", "DEL", "LA", "LAS", "EL", "LOS", "EN", "Y", "O", "CON", "SIN", "POR", "PARA",
        "AL", "POST", "PRE", "TEST", "UREA", "ANTI", "TIPO", "MOCO", "ZINC", "AGUA", "BETA",
        "ALFA", "GAMA", "AC", "FASE", "PH", "MIN", "HS", "BONO", "ANAL", "PIEL", "PELO", "ORAL",
        "SUDOR", "OJOS",
    }
)  # fmt: skip

# Accents the nomenclator drops, for words common on orders. Lowered text
# without them reads wrong; anything not here keeps its letters as they are.
_ACCENTS = {
    "acido": "ácido", "acida": "ácida", "urico": "úrico", "germenes": "gérmenes",
    "globulos": "glóbulos", "antigeno": "antígeno", "antigenos": "antígenos",
    "prostatico": "prostático", "especifico": "específico", "proteina": "proteína",
    "proteinas": "proteínas", "hemolitico": "hemolítico", "serico": "sérico", "serica": "sérica",
    "albumina": "albúmina", "latex": "látex", "basico": "básico", "basica": "básica",
    "hepatico": "hepático", "fosforo": "fósforo", "calcico": "cálcico", "quimico": "químico",
    "fisico": "físico", "bacteriologico": "bacteriológico", "micologico": "micológico",
    "parasitologico": "parasitológico", "citologico": "citológico", "glucemico": "glucémico",
    "lipidico": "lipídico", "trigliceridos": "triglicéridos", "folico": "fólico",
    "celulas": "células", "periferico": "periférico", "sanguineo": "sanguíneo",
    "toxico": "tóxico",
}  # fmt: skip

# Immunoglobulins keep their usual spelling.
_IG = re.compile(r"^IG([AGMED])$")


def readable_study(name: str) -> str:
    text = " ".join((name or "").split())
    if not text:
        return text
    return _sentence_case(_reading_order(text))


def _reading_order(text: str) -> str:
    """«COLONIAS RECUENTO DE» → «RECUENTO DE COLONIAS»; «PLAQUETAS,RECUENTO DE»
    → «RECUENTO DE PLAQUETAS». Only names that end in the preposition."""
    upper = text.upper()
    trailing = next(
        (p for p in _TRAILING if upper.endswith(" " + p) or upper.endswith("," + p)), None
    )
    if trailing is None:
        return text
    body = text[: -len(trailing)].rstrip(" ,")
    preposition = text[-len(trailing) :]
    if "," in body:
        head, _, operation = body.rpartition(",")
    else:
        head, _, operation = body.rpartition(" ")
    head, operation = head.strip(" -"), operation.strip()
    if not head or operation.upper() not in _OPERATIONS:
        return text
    return f"{operation} {preposition} {head}"


def _sentence_case(text: str) -> str:
    out: list[str] = []
    for token in re.split(r"(\s+|[-,/().])", text):
        out.append(_lower_word(token))
    joined = "".join(out)
    first = next((i for i, c in enumerate(joined) if c.isalpha()), None)
    if first is None:
        return joined
    return joined[:first] + joined[first].upper() + joined[first + 1 :]


def _lower_word(token: str) -> str:
    if not token.isalpha() or token != token.upper():
        return token  # digits, punctuation, already cased («HBsAg», «Aedes»): left alone
    ig = _IG.match(token)
    if ig:
        return f"Ig{ig.group(1)}"
    if len(token) <= 4 and token not in _WORDS:
        return token  # an acronym («TSH», «HIV») or a letter («Vitamina A»)
    word = token.lower()
    if word in _ACCENTS:
        return _ACCENTS[word]
    if word.endswith("cion"):
        word = word[:-4] + "ción"
    elif word.endswith("sion"):
        word = word[:-4] + "sión"
    return word
