"""Monta as linhas finais no formato exato de public/data/sorfs.csv (57 colunas)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from .schema import NA, OUTPUT_COLUMNS, PaperMetadata


def _identity(r: dict) -> tuple:
    if r.get("original_orf_id"):
        return ("id", str(r["original_orf_id"]).strip())
    if r.get("Chr") and r.get("Start") and r.get("End"):
        return ("coord", r["Chr"], r["Start"], r["End"], r.get("Strand"))
    if r.get("aa_orf_sequence"):
        return ("aa", r["aa_orf_sequence"])
    if r.get("nt_orf_sequence"):
        return ("nt", r["nt_orf_sequence"])
    return ("row", id(r))


def merge_records(records: list[dict]) -> list[dict]:
    """Junta a mesma ORF vinda de tabelas diferentes (ex.: coordenadas numa aba e
    sequência em outra) preenchendo só os campos que faltam."""
    merged: dict[tuple, dict] = {}
    for r in records:
        k = _identity(r)
        if k in merged and merged[k].get("_source") == r.get("_source"):
            # mesmo ID repetido na MESMA tabela = ORFs diferentes; mantém as duas
            k = k + (id(r),)
        if k not in merged:
            merged[k] = dict(r)
            continue
        base = merged[k]
        for fld, v in r.items():
            if fld == "_row_evidence":
                base[fld] = sorted(set(base.get(fld, [])) | set(v))
            elif v not in (None, "") and base.get(fld) in (None, ""):
                base[fld] = v
        if r.get("_source") and r["_source"] not in str(base.get("_source")):
            base["_source"] = f"{base.get('_source')} + {r['_source']}"
    return list(merged.values())


def apply_paper_defaults(r: dict, paper: PaperMetadata, artigo: str, meta: dict) -> dict:
    r = dict(r)
    doi = meta.get("DOI") or paper.DOI
    defaults = {
        "DOI": doi,
        "paper_link": f"https://doi.org/{doi}" if doi else None,
        "paper_title": meta.get("paper_title") or paper.paper_title,
        "paper_citation": paper.paper_citation,
        "original_genome_version": meta.get("genome_version") or paper.original_genome_version,
        "data_source": paper.data_source,
        "original_evidence": paper.original_evidence,
        "tissue_or_cell": paper.tissue_or_cell,
    }
    own_evidence = bool(r.get("original_evidence") or r.get("_row_evidence"))
    if not r.get("original_evidence") and defaults.get("original_evidence"):
        r["_evidence_from_paper"] = True
    for k, v in defaults.items():
        if r.get(k) in (None, "") and v:
            r[k] = v
    if not own_evidence or r.get("_source") != "texto":
        # herda os métodos do artigo; os de proteína são filtrados em normalize
        r["_paper_evidence_methods"] = "; ".join(paper.evidence_methods)
    r["artigo"] = artigo
    r["source"] = meta.get("source") or artigo
    return r


def build_key(r: dict) -> str:
    a = r["artigo"]
    if r.get("Chr") and r.get("Start") and r.get("End") and r.get("Strand"):
        return f"{a}_{r['Chr']}_{r['Start']}_{r['End']}_{r['Strand']}"
    if r.get("original_orf_id"):
        return f"{a}_{r['original_orf_id']}"
    return f"{a}_{r['orf_id']}"


def finalize(records: list[dict], artigo: str) -> list[dict]:
    seen: dict[str, int] = {}
    for i, r in enumerate(records, 1):
        r["orf_id"] = f"{artigo}_{i:05d}"
        coord = (f"{r['Chr']}:{r['Start']}-{r['End']}({r.get('Strand') or '?'})"
                 if r.get("Chr") and r.get("Start") else NA)
        r["orf_name"] = f"{r.get('original_orf_name') or NA}|{r.get('transcript_id') or NA}|{coord}"
        r.setdefault("all_transcripts", r.get("transcript_id"))
        r.setdefault("all_genes", r.get("gene_id"))
        r.setdefault("all_gene_names", r.get("gene_name") or r.get("gene_id"))
        if r.get("gene_name") in (None, "") and r.get("gene_id"):
            r["gene_name"] = r["gene_id"]
        key = build_key(r)
        if key in seen:  # mesma coordenada com IDs diferentes: mantém as duas, sem colidir
            seen[key] += 1
            key = f"{key}_dup{seen[key]}"
        else:
            seen[key] = 0
        r["chave"] = key
    return records


def to_frame(records: list[dict]) -> pd.DataFrame:
    rows = [{c: (NA if r.get(c) in (None, "") else str(r[c])) for c in OUTPUT_COLUMNS} for r in records]
    return pd.DataFrame(rows, columns=OUTPUT_COLUMNS)


ARTICLE_COLUMNS = ["artigo", "paper_title", "paper_citation", "DOI", "species", "genome_version", "n_orfs",
                   "pmid", "taxid", "reino", "linhagem"]


def publish(new: pd.DataFrame, target: Path, columns: list[str] | None = None) -> pd.DataFrame:
    """Atualiza um CSV do site (sorfs.csv, qc.csv, artigos.csv) trocando só as
    linhas dos artigos processados agora; os demais artigos ficam como estão."""
    columns = columns or OUTPUT_COLUMNS
    if target.exists():
        old = pd.read_csv(target, dtype=str, keep_default_na=False)
        old = old[~old["artigo"].isin(set(new["artigo"]))]
        out = pd.concat([old, new.astype(str)], ignore_index=True)
    else:
        out = new.astype(str)
    out = out.reindex(columns=columns).fillna("NA")
    target.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(target, index=False, encoding="utf-8")
    return out
