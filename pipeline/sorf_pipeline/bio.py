"""Funções de sequência sem dependências externas (código genético padrão)."""

from __future__ import annotations

import re

_BASES = "TCAG"
_AA = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"
CODON_TABLE = {a + b + c: _AA[16 * i + 4 * j + k]
               for i, a in enumerate(_BASES) for j, b in enumerate(_BASES)
               for k, c in enumerate(_BASES)}
STOPS = {"TAA", "TAG", "TGA"}
NEAR_COGNATE_STARTS = {"ATG", "CTG", "GTG", "TTG", "ACG", "ATA", "ATC", "ATT", "AGG", "AAG"}
AA_CHARS = set("ACDEFGHIKLMNPQRSTVWYUOXBZJ")
NT_CHARS = set("ACGTN")

_COMP = str.maketrans("ACGTN", "TGCAN")


def clean_nt(s: str) -> str:
    return re.sub(r"[^A-Za-z]", "", str(s)).upper().replace("U", "T")


def clean_aa(s: str) -> str:
    return re.sub(r"[^A-Za-z]", "", str(s)).upper()


def revcomp(s: str) -> str:
    return s.translate(_COMP)[::-1]


def translate(nt: str, start_as_m: bool = True) -> str:
    """Traduz até o primeiro stop (exclusive). Códon inicial não-AUG vira M."""
    nt = clean_nt(nt)
    aa = []
    for i in range(0, len(nt) - 2, 3):
        cod = nt[i:i + 3]
        if cod in STOPS:
            break
        a = CODON_TABLE.get(cod, "X")
        if i == 0 and start_as_m and cod in NEAR_COGNATE_STARTS:
            a = "M"
        aa.append(a)
    return "".join(aa)
