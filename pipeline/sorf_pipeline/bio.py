"""Funções de sequência com Biopython (Cock et al., 2009, Bioinformatics 25:1422).

* tradução com qualquer tabela de código genético do NCBI (1 = padrão,
  11 = bactérias e plastídeos...), escolhida em `tabela_genetica` no config.yaml;
* códons de parada da tabela escolhida;
* complemento reverso.

Sem o Biopython instalado, cai numa implementação própria só do código padrão
(tabela 1) e avisa uma vez. O `pip install -r requirements.txt` já instala o
Biopython, então no uso normal o fallback não entra.
"""

from __future__ import annotations

import re
import warnings

try:
    from Bio.Data import CodonTable
    from Bio.Seq import Seq

    HAS_BIOPYTHON = True
except ImportError:  # pragma: no cover - depende do ambiente
    HAS_BIOPYTHON = False

NEAR_COGNATE_STARTS = {"ATG", "CTG", "GTG", "TTG", "ACG", "ATA", "ATC", "ATT", "AGG", "AAG"}
AA_CHARS = set("ACDEFGHIKLMNPQRSTVWYUOXBZJ")
NT_CHARS = set("ACGTN")

_genetic_code = 1


def set_genetic_code(table_id: int) -> None:
    """Define a tabela de código genético do NCBI usada em todo o pipeline."""
    global _genetic_code
    table_id = int(table_id)
    if HAS_BIOPYTHON:
        if table_id not in CodonTable.unambiguous_dna_by_id:
            raise ValueError(f"Tabela de código genético inexistente no NCBI: {table_id}")
    elif table_id != 1:
        raise RuntimeError("Outras tabelas de código genético precisam do Biopython (pip install biopython)")
    _genetic_code = table_id


def genetic_code() -> int:
    return _genetic_code


# ---- implementação própria, só usada sem Biopython -------------------------
_BASES = "TCAG"
_AA = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"
_STANDARD = {a + b + c: _AA[16 * i + 4 * j + k]
             for i, a in enumerate(_BASES) for j, b in enumerate(_BASES)
             for k, c in enumerate(_BASES)}
_COMP = str.maketrans("ACGTN", "TGCAN")
_warned = False


def _fallback_note() -> None:
    global _warned
    if not _warned:
        warnings.warn("Biopython não instalado: usando tradução própria (código padrão).")
        _warned = True


# ---- API usada pelo pipeline ----------------------------------------------

def stop_codons(table_id: int | None = None) -> set[str]:
    t = table_id or _genetic_code
    if HAS_BIOPYTHON:
        return set(CodonTable.unambiguous_dna_by_id[t].stop_codons)
    return {"TAA", "TAG", "TGA"}


STOPS = stop_codons(1)  # compatibilidade; o código usa stop_codons()


def clean_nt(s: str) -> str:
    return re.sub(r"[^A-Za-z]", "", str(s)).upper().replace("U", "T")


def clean_aa(s: str) -> str:
    return re.sub(r"[^A-Za-z]", "", str(s)).upper()


def revcomp(s: str) -> str:
    if HAS_BIOPYTHON:
        return str(Seq(s).reverse_complement())
    _fallback_note()
    return s.translate(_COMP)[::-1]


def translate(nt: str, start_as_m: bool = True, table_id: int | None = None) -> str:
    """Traduz até o primeiro códon de parada (exclusive). Um códon inicial
    near-cognate (CUG, GUG, ACG...) vira M, como o ribossomo faz no início."""
    nt = clean_nt(nt)
    nt = nt[: len(nt) - len(nt) % 3]
    if not nt:
        return ""
    t = table_id or _genetic_code
    if HAS_BIOPYTHON:
        aa = str(Seq(nt).translate(table=t, to_stop=True))
    else:
        _fallback_note()
        out = []
        for i in range(0, len(nt), 3):
            a = _STANDARD.get(nt[i:i + 3], "X")
            if a == "*":
                break
            out.append(a)
        aa = "".join(out)
    if aa and start_as_m and nt[:3] in NEAR_COGNATE_STARTS:
        aa = "M" + aa[1:]
    return aa
