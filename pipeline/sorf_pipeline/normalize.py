"""Padronização por código: termos originais -> vocabulário controlado,
limpeza de sequências, coordenadas e campos derivados."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .bio import clean_aa, clean_nt

VOCAB_DIR = Path(__file__).resolve().parent.parent / "vocab"


@dataclass
class Vocab:
    orf_type: list[tuple[str, list[re.Pattern]]]
    evidence: list[tuple[str, int, list[re.Pattern]]]

    @classmethod
    def load(cls, vocab_dir: Path = VOCAB_DIR) -> "Vocab":
        ot = yaml.safe_load((vocab_dir / "orf_type.yaml").read_text(encoding="utf-8"))
        ev = yaml.safe_load((vocab_dir / "evidence.yaml").read_text(encoding="utf-8"))
        return cls(
            orf_type=[(k, [re.compile(p, re.I) for p in v]) for k, v in ot.items()],
            evidence=[(k, int(v["level"]), [re.compile(p, re.I) for p in v["patterns"]])
                      for k, v in ev.items()],
        )

    def map_orf_type(self, original: str | None) -> str | None:
        if not original:
            return None
        for term, pats in self.orf_type:
            if any(p.search(original) for p in pats):
                return term
        return None

    def evidence_terms(self, *texts: str | None) -> list[tuple[str, int]]:
        joined = " | ".join(t for t in texts if t)
        if not joined:
            return []
        return [(term, level) for term, level, pats in self.evidence
                if any(p.search(joined) for p in pats)]

    def map_evidence(self, *texts: str | None) -> tuple[str | None, int | None]:
        found = self.evidence_terms(*texts)
        if not found:
            return None, None
        return "; ".join(t for t, _ in found), min(l for _, l in found)


def _int(v) -> str | None:
    if v is None:
        return None
    s = str(v).replace(",", "").strip()
    try:
        f = float(s)
        return str(int(f)) if f.is_integer() else None
    except ValueError:
        return None


def norm_strand(v) -> str | None:
    if v is None:
        return None
    s = str(v).strip().lower()
    return {"+": "+", "1": "+", "+1": "+", "plus": "+", "forward": "+", "f": "+",
            "-": "-", "-1": "-", "minus": "-", "reverse": "-", "r": "-"}.get(s)


def norm_chr(v) -> str | None:
    if v is None or str(v).strip() == "":
        return None
    s = re.sub(r"^(chr(omosome)?)[\s_]?", "", str(v).strip(), flags=re.I)
    return s or None


def normalize_record(rec: dict, vocab: Vocab, unmapped: set[str]) -> dict:
    """Devolve uma cópia padronizada. Os campos original_* ficam intactos."""
    r = dict(rec)

    # sequências: o modelo/tabela pode trazer só "original_sequence" sem dizer se é nt ou aa
    if r.get("original_sequence") and not (r.get("aa_orf_sequence") or r.get("nt_orf_sequence")):
        s = re.sub(r"[\s*]", "", str(r["original_sequence"])).upper()
        if s and set(s) <= set("ACGTUN"):
            r["nt_orf_sequence"] = s
        else:
            r["aa_orf_sequence"] = s
    if r.get("nt_orf_sequence"):
        r["nt_orf_sequence"] = clean_nt(r["nt_orf_sequence"])
    if r.get("aa_orf_sequence"):
        r["aa_orf_sequence"] = clean_aa(r["aa_orf_sequence"])
    if not r.get("original_sequence"):
        r["original_sequence"] = r.get("aa_orf_sequence") or r.get("nt_orf_sequence")

    # coordenadas
    r["Chr"] = norm_chr(r.get("Chr"))
    r["Start"], r["End"] = _int(r.get("Start")), _int(r.get("End"))
    if r["Start"] and r["End"] and int(r["Start"]) > int(r["End"]):
        r["Start"], r["End"] = r["End"], r["Start"]
    r["Strand"] = norm_strand(r.get("Strand"))

    # derivados (calculados, não inventados)
    if r.get("aa_orf_sequence") and not _int(r.get("aa_orf_length")):
        r["aa_orf_length"] = str(len(r["aa_orf_sequence"]))
    else:
        r["aa_orf_length"] = _int(r.get("aa_orf_length"))
    if r.get("nt_orf_sequence") and not r.get("start_codon"):
        r["start_codon"] = r["nt_orf_sequence"][:3]
    if r.get("start_codon"):
        r["start_codon"] = str(r["start_codon"]).upper().replace("U", "T")
    r["nt_transcript_length"] = _int(r.get("nt_transcript_length"))

    # vocabulário controlado
    ot = vocab.map_orf_type(r.get("original_orf_type"))
    if ot is None and r.get("_associated_mirna"):
        ot = "pri-miRNA-ORF"
    if ot is None and r.get("original_orf_type"):
        unmapped.add(f"orf_type\t{r['original_orf_type']}")
    r["orf_type"] = ot

    # Evidência própria da ORF (coluna da tabela, MS por linha, texto sobre ela)
    own_text = None if r.get("_evidence_from_paper") else r.get("original_evidence")
    own = vocab.evidence_terms(own_text, " ".join(r.get("_row_evidence", [])))
    # Evidência herdada do artigo. Para ORFs vindas de tabelas, evidência de proteína
    # (MS, detecção de proteína, ensaio funcional; níveis 1-2) nunca é herdada:
    # num artigo com 10 mil sORFs, o MS confirma só algumas, e elas são marcadas
    # linha a linha pela tabela de peptídeos.
    inherited = vocab.evidence_terms(r.get("original_evidence") if r.get("_evidence_from_paper") else None,
                                     r.get("_paper_evidence_methods"))
    if r.get("_source") != "texto":
        inherited = [(t, l) for t, l in inherited if l > 2]
    # RNA-seq/predição só complementam quando não há nada mais forte herdado
    if any(l <= 3 for _, l in inherited):
        inherited = [(t, l) for t, l in inherited if l <= 3]
    terms = {t: l for t, l in own + inherited}
    ordered = [(t, l) for t, l, _ in vocab.evidence if t in terms]
    ev = "; ".join(t for t, _ in ordered) or None
    level = min((l for _, l in ordered), default=None)
    if ev is None and own_text:
        unmapped.add(f"evidence\t{str(r['original_evidence'])[:200]}")
    r["evidence"] = ev
    r["_nivel_evidencia"] = level
    return r
