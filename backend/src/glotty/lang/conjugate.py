"""
A small Spanish conjugator for minimal pairs and error injection: the
preterite or imperfect indicative of a verb, by lemma, person and number. It
covers regular verbs, the common irregular preterites, -ir stem changes, vowel
stems (leer, construir) and 1sg spelling changes (-car, -gar, -zar). Anything
it is not sure of returns None, and the form is skipped: a generated form must
be a real form of the verb, only in the other aspect.
"""

import re
from typing import Literal

Person = Literal[1, 2, 3]
Num = Literal["Sing", "Plur"]


def _slot(person: int, num: str) -> int:
    return person - 1 if num == "Sing" else person + 2


IMPERFECT_IRREGULAR = {
    "ser": ["era", "eras", "era", "éramos", "erais", "eran"],
    "ir": ["iba", "ibas", "iba", "íbamos", "ibais", "iban"],
    "ver": ["veía", "veías", "veía", "veíamos", "veíais", "veían"],
}

PRETERITE_IRREGULAR = {
    "ser": ["fui", "fuiste", "fue", "fuimos", "fuisteis", "fueron"],
    "ir": ["fui", "fuiste", "fue", "fuimos", "fuisteis", "fueron"],
    "dar": ["di", "diste", "dio", "dimos", "disteis", "dieron"],
    "ver": ["vi", "viste", "vio", "vimos", "visteis", "vieron"],
    "hacer": ["hice", "hiciste", "hizo", "hicimos", "hicisteis", "hicieron"],
    "reír": ["reí", "reíste", "rió", "reímos", "reísteis", "rieron"],
    "sonreír": ["sonreí", "sonreíste", "sonrió", "sonreímos", "sonreísteis", "sonrieron"],
}

# Strong (irregular-stem) preterites: stem + e, iste, o, imos, isteis, ieron (eron after j).
STRONG = {
    "estar": "estuv", "tener": "tuv", "andar": "anduv", "poder": "pud", "poner": "pus", "saber": "sup", "caber": "cup",
    "haber": "hub", "querer": "quis", "venir": "vin", "decir": "dij", "traer": "traj", "conducir": "conduj",
    "producir": "produj", "traducir": "traduj", "reducir": "reduj", "introducir": "introduj", "obtener": "obtuv",
    "mantener": "mantuv", "contener": "contuv", "detener": "detuv", "sostener": "sostuv", "componer": "compus",
    "proponer": "propus", "suponer": "supus", "disponer": "dispus", "convenir": "convin", "prevenir": "previn",
    "deshacer": "deshic", "rehacer": "rehic", "satisfacer": "satisfic", "predecir": "predij", "contradecir": "contradij",
    "atraer": "atraj", "distraer": "distraj", "retraer": "retraj",
}  # fmt: skip

# -ir verbs whose stem vowel changes in the 3rd person preterite (pidió, durmió).
IR_STEM_CHANGE = {
    "pedir": ("ped", "pid"), "servir": ("serv", "sirv"), "repetir": ("repet", "repit"), "seguir": ("segu", "sigu"),
    "conseguir": ("consegu", "consigu"), "perseguir": ("persegu", "persigu"), "sentir": ("sent", "sint"),
    "mentir": ("ment", "mint"), "preferir": ("prefer", "prefir"), "divertir": ("divert", "divirt"),
    "convertir": ("convert", "convirt"), "vestir": ("vest", "vist"), "medir": ("med", "mid"),
    "competir": ("compet", "compit"), "elegir": ("eleg", "elig"), "corregir": ("correg", "corrig"),
    "despedir": ("desped", "despid"), "impedir": ("imped", "impid"), "advertir": ("advert", "advirt"),
    "sugerir": ("suger", "sugir"), "herir": ("her", "hir"), "hervir": ("herv", "hirv"), "invertir": ("invert", "invirt"),
    "arrepentir": ("arrepent", "arrepint"), "dormir": ("dorm", "durm"), "morir": ("mor", "mur"),
}  # fmt: skip

# Common -ir verbs with e/o in the stem that do not stem-change in the preterite.
SAFE_IR = {
    "vivir", "escribir", "describir", "recibir", "decidir", "permitir", "existir", "insistir", "resistir", "asistir",
    "consistir", "abrir", "cubrir", "descubrir", "subir", "sufrir", "cumplir", "ocurrir", "recorrer", "compartir",
    "partir", "repartir", "dividir", "discutir", "admitir", "emitir", "omitir", "prohibir", "unir", "reunir",
    "imprimir", "deprimir", "oprimir", "salir", "aburrir", "confundir", "fundir", "interrumpir", "transmitir",
    "convivir", "sobrevivir", "coincidir",
}  # fmt: skip


def _stem(lemma: str) -> str:
    return lemma[:-2]


def _class(lemma: str) -> str | None:
    if lemma.endswith("ar"):
        return "ar"
    if lemma.endswith(("er", "ér")):
        return "er"
    if lemma.endswith(("ir", "ír")):
        return "ir"
    return None


def imperfect(lemma: str, person: int, num: str) -> str | None:
    lemma = lemma.lower()
    if lemma in IMPERFECT_IRREGULAR:
        return IMPERFECT_IRREGULAR[lemma][_slot(person, num)]
    cls = _class(lemma)
    if not cls or len(lemma) < 3:
        return None
    endings = (
        ["aba", "abas", "aba", "ábamos", "abais", "aban"]
        if cls == "ar"
        else ["ía", "ías", "ía", "íamos", "íais", "ían"]
    )
    return _stem(lemma) + endings[_slot(person, num)]


def preterite(lemma: str, person: int, num: str) -> str | None:
    lemma = lemma.lower()
    i = _slot(person, num)
    if lemma in PRETERITE_IRREGULAR:
        return PRETERITE_IRREGULAR[lemma][i]
    if lemma in STRONG:
        s = STRONG[lemma]
        return s + ["e", "iste", "o", "imos", "isteis", "eron" if s.endswith("j") else "ieron"][i]
    cls = _class(lemma)
    if not cls or len(lemma) < 3:
        return None
    stem = _stem(lemma)
    if cls == "ar":
        # 1sg spelling changes keep the sound: busqué, llegué, empecé.
        if stem.endswith("c"):
            first = stem[:-1] + "qu"
        elif stem.endswith("g"):
            first = stem + "u"
        elif stem.endswith("z"):
            first = stem[:-1] + "c"
        else:
            first = stem
        return [f"{first}é", f"{stem}aste", f"{stem}ó", f"{stem}amos", f"{stem}asteis", f"{stem}aron"][i]
    # -er/-ir. Vowel stems: leer -> leyó, leíste; construir -> construyó, construiste.
    if re.search(r"[aeo]$", stem):
        return [f"{stem}í", f"{stem}íste", f"{stem}yó", f"{stem}ímos", f"{stem}ísteis", f"{stem}yeron"][i]
    if cls == "ir" and stem.endswith("u") and not stem.endswith(("gu", "qu")):
        return [f"{stem}í", f"{stem}iste", f"{stem}yó", f"{stem}imos", f"{stem}isteis", f"{stem}yeron"][i]
    third = IR_STEM_CHANGE[lemma][1] if lemma in IR_STEM_CHANGE else stem
    if cls == "ir" and lemma not in IR_STEM_CHANGE and re.search(r"[eo][^aeiou]*$", stem) and lemma not in SAFE_IR:
        # An -ir verb with e/o in its last stem syllable may stem-change (sentir -> sintió); unknown ones are skipped.
        return [f"{stem}í", f"{stem}iste", None, f"{stem}imos", f"{stem}isteis", None][i]
    return [f"{stem}í", f"{stem}iste", f"{third}ió", f"{stem}imos", f"{stem}isteis", f"{third}ieron"][i]


def other_aspect(lemma: str, tense: str, person: int, num: str) -> str | None:
    """The same verb in the other aspect: preterite <-> imperfect."""
    return imperfect(lemma, person, num) if tense == "Past" else preterite(lemma, person, num)
