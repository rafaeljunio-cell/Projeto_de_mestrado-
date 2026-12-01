"""Cruza as ORFs com uma anotação GTF/GFF enviada como material suplementar.

Muitos artigos dão só Start/End da ORF (sem cromossomo) e, em outra planilha,
a montagem de transcritos (StringTie, Cufflinks...). Aqui o código procura os
transcritos que contêm a ORF inteira, na mesma fita:
  * se todos estão no mesmo cromossomo, preenche Chr;
  * preenche transcript_id/gene_id/gene_name com o transcrito mais curto que
    contém a ORF, e all_transcripts/all_genes com todos.
Nada disso usa IA: é uma junção determinística e verificável.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from .ingest import Table

ATTR_RE = re.compile(r'(\w+)\s+"([^"]*)"')


def is_gtf(table: Table) -> bool:
    raw = table.raw
    if raw.shape[1] < 9 or len(raw) < 10:
        return False
    feat = raw.iloc[:200, 2].astype(str).str.lower()
    attrs = raw.iloc[:200, 8].astype(str)
    return feat.isin({"transcript", "exon", "mrna", "gene", "cds"}).mean() > 0.8 and \
        attrs.str.contains("transcript_id|ID=|Parent=", regex=True).mean() > 0.8


def load_transcripts(tables: list[Table]) -> pd.DataFrame | None:
    frames = []
    for t in tables:
        if not is_gtf(t):
            continue
        raw = t.raw
        tr = raw[raw.iloc[:, 2].astype(str).str.lower().isin({"transcript", "mrna"})]
        if tr.empty:
            continue
        rows = []
        for _, r in tr.iterrows():
            a = dict(ATTR_RE.findall(str(r.iloc[8])))
            if not a:  # GFF3: ID=...;Parent=...
                a = dict(kv.split("=", 1) for kv in str(r.iloc[8]).split(";") if "=" in kv)
            try:
                s, e = int(float(r.iloc[3])), int(float(r.iloc[4]))
            except ValueError:
                continue
            rows.append({
                "chr": re.sub(r"^chr(omosome)?[\s_]?", "", str(r.iloc[0]).strip(), flags=re.I),
                "start": min(s, e), "end": max(s, e), "strand": str(r.iloc[6]).strip(),
                "transcript_id": a.get("transcript_id") or a.get("ID"),
                "gene_id": a.get("ref_gene_id") or a.get("gene_id") or a.get("Parent"),
                "gene_name": a.get("gene_name") or a.get("Name"),
            })
        frames.append(pd.DataFrame(rows))
    if not frames:
        return None
    df = pd.concat(frames, ignore_index=True).dropna(subset=["transcript_id"])
    return df if len(df) else None


def annotate(records: list[dict], transcripts: pd.DataFrame) -> tuple[int, int]:
    """Preenche os campos que faltam. Devolve (ORFs com Chr atribuído, ambíguas)."""
    starts = transcripts["start"].to_numpy()
    ends = transcripts["end"].to_numpy()
    strands = transcripts["strand"].to_numpy()
    chrs = transcripts["chr"].to_numpy()
    assigned = ambiguous = 0
    for r in records:
        if r.get("Chr") or not (r.get("Start") and r.get("End")):
            continue
        try:
            a, b = sorted((int(float(r["Start"])), int(float(r["End"]))))
        except ValueError:
            continue
        mask = (starts <= a) & (ends >= b)
        if r.get("Strand") in ("+", "-"):
            mask &= strands == r["Strand"]
        idx = np.flatnonzero(mask)
        if len(idx) == 0:
            continue
        hit_chrs = set(chrs[idx])
        if len(hit_chrs) > 1:
            ambiguous += 1
            r["_annotation_note"] = f"coordenada cabe em transcritos de {len(hit_chrs)} cromossomos: {sorted(hit_chrs)[:5]}"
            continue
        hits = transcripts.iloc[idx].assign(span=lambda d: d["end"] - d["start"]).sort_values("span")
        best = hits.iloc[0]
        r["Chr"] = best["chr"]
        r.setdefault("transcript_id", best["transcript_id"])
        if best["gene_id"]:
            r.setdefault("gene_id", best["gene_id"])
        if best["gene_name"]:
            r.setdefault("gene_name", best["gene_name"])
        r.setdefault("all_transcripts", ";".join(dict.fromkeys(hits["transcript_id"])))
        r.setdefault("all_genes", ";".join(dict.fromkeys(g for g in hits["gene_id"] if g)))
        r["_annotation_note"] = "Chr/transcrito atribuídos pela anotação GTF suplementar"
        assigned += 1
    return assigned, ambiguous
