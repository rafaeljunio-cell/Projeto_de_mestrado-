"""Extração: perguntas literais campo a campo no texto, escolha de coluna por coluna
nas planilhas (sem IA nas linhas) e pandas para copiar todas as linhas."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from . import consulta
from .ingest import Article, Table
from .llm import LLM
from .schema import COORD_STRING, ORF_FIELDS, SUPPORT_FIELDS, PaperExtraction, TableMapping

COORD_RE = re.compile(
    r"^\s*(?:chr(?:omosome)?)?\s*(?P<chr>[\w.]+?)\s*[:_\s]\s*(?P<start>[\d,]+)\s*(?:-|\.\.|_|:)\s*"
    r"(?P<end>[\d,]+)\s*(?:[:\s(\[_]\s*(?P<strand>[+-]|plus|minus|forward|reverse)\s*[)\]]?)?\s*$",
    re.IGNORECASE,
)


def parse_coord_string(s: str) -> dict:
    """'Chr1:1000-1200(+)', '1:1000..1200:-', 'chr5_100_200_+' -> Chr/Start/End/Strand."""
    if s is None:
        return {}
    m = COORD_RE.match(str(s))
    if not m:
        return {}
    strand = (m.group("strand") or "").lower()
    strand = {"plus": "+", "forward": "+", "minus": "-", "reverse": "-"}.get(strand, strand)
    out = {"Chr": m.group("chr"), "Start": m.group("start").replace(",", ""),
           "End": m.group("end").replace(",", "")}
    if strand in ("+", "-"):
        out["Strand"] = strand
    return out


MS_COLUMN_RE = re.compile(r"unique pep|ibaq|\bpsms?\b|spectral count|peptide count|lfq|ms/ms count", re.I)

NEGATIVE = {"0", "0.0", "no", "n", "false", "-", "na", "n/a", "none", "não", "nao", ""}


@dataclass
class ArticleExtraction:
    paper: PaperExtraction
    mappings: dict[str, TableMapping] = field(default_factory=dict)
    records: list[dict] = field(default_factory=list)     # ORFs brutas (campos original)
    warnings: list[str] = field(default_factory=list)


def extract_paper(art: Article, llm: LLM, max_chars: int = 0) -> PaperExtraction:
    """Metadados do artigo e ORFs citadas no texto, uma pergunta literal por campo."""
    px, _ = _extract_paper_with_notes(art, llm)
    return px


def _extract_paper_with_notes(art: Article, llm: LLM) -> tuple[PaperExtraction, list[str]]:
    px, notes = consulta.extract_paper_fields(art, llm)
    orfs, notes2 = consulta.extract_text_orfs(art, llm)
    px.text_orfs = orfs
    return px, notes + notes2


def paper_summary(px: PaperExtraction, art: Article) -> str:
    p = px.paper
    return f"título={p.paper_title!r}; espécie={p.species or art.meta.get('species')!r}"


def map_table(table: Table, summary: str, llm: LLM, artigo: str) -> TableMapping:
    """Mapeia a tabela coluna por coluna (a IA só escolhe entre os cabeçalhos)."""
    mp, _ = consulta.map_table_by_columns(table, llm, artigo)
    return mp


def _norm_col(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().lower()


def apply_mapping(table: Table, mapping: TableMapping) -> tuple[list[dict], list[str]]:
    """Aplica o mapeamento a TODAS as linhas da tabela, sem IA."""
    warnings: list[str] = []
    if not mapping.contains_orfs:
        return [], warnings
    raw = table.raw
    if mapping.header_row >= len(raw):
        return [], [f"{table.name}: header_row {mapping.header_row} fora da tabela"]
    header = [str(h).strip() if pd.notna(h) else f"coluna_{i + 1}"
              for i, h in enumerate(raw.iloc[mapping.header_row].tolist())]
    body = raw.iloc[mapping.header_row + 1:].copy()
    body.columns = header
    body = body.loc[:, ~pd.Index(header).duplicated()]
    lookup = {_norm_col(c): c for c in body.columns}

    colmap: dict[str, str] = {}
    for fld, col in mapping.column_map.items():
        if fld not in ORF_FIELDS and fld != COORD_STRING and fld not in SUPPORT_FIELDS:
            warnings.append(f"{table.name}: campo desconhecido '{fld}' ignorado")
            continue
        real = col if col in body.columns else lookup.get(_norm_col(col))
        if real is None:
            warnings.append(f"{table.name}: coluna '{col}' (para {fld}) não existe; ignorada")
            continue
        colmap[fld] = real

    if mapping.row_filter:
        for col, val in mapping.row_filter.items():
            real = col if col in body.columns else lookup.get(_norm_col(col))
            if real is not None:
                body = body[body[real].astype(str).str.strip() == str(val).strip()]

    # Tabelas que escrevem a fita na ordem das coordenadas (start > end = fita -):
    # se nenhuma coluna de fita foi mapeada e alguma linha tem start > end,
    # a convenção é direcional e a fita pode ser deduzida linha a linha.
    directional = False
    if "Strand" not in colmap and "Start" in colmap and "End" in colmap:
        s_num = pd.to_numeric(body[colmap["Start"]], errors="coerce")
        e_num = pd.to_numeric(body[colmap["End"]], errors="coerce")
        directional = bool((s_num > e_num).any())
        if directional:
            warnings.append(f"{table.name}: fita deduzida da ordem das coordenadas (start > end = '-')")

    # Tabela de identificações por MS (colunas "Unique peptides", "iBAQ"...) em que
    # a IA não mapeou ms_support: cada linha listada com valor > 0 conta como MS.
    # Também quando a IA escolheu UMA coluna de MS: tabelas com uma coluna de
    # peptídeos por tecido precisam de todas (no P1 eram 24).
    ms_cols = []
    if "MS" not in str(mapping.constants.get("original_evidence", "")):
        ms_cols = [c for c in body.columns if MS_COLUMN_RE.search(str(c)) and c != colmap.get("ms_support")]
        if ms_cols:
            warnings.append(f"{table.name}: colunas de MS detectadas ({len(ms_cols)}); "
                            "linhas com valor > 0 recebem evidência MS")

    records = []
    for _, row in body.iterrows():
        rec: dict = {}
        for fld, col in colmap.items():
            v = row[col]
            if pd.isna(v) or str(v).strip() == "":
                continue
            if fld in SUPPORT_FIELDS:
                if str(v).strip().lower() not in NEGATIVE:
                    rec.setdefault("_row_evidence", []).append(SUPPORT_FIELDS[fld])
                continue
            if fld == COORD_STRING:
                for k, cv in parse_coord_string(v).items():
                    rec.setdefault(k, cv)
            else:
                rec[fld] = str(v).strip()
        if not rec:
            continue
        if ms_cols:
            vals = pd.to_numeric(row[ms_cols], errors="coerce")
            if (vals > 0).any():
                rec.setdefault("_row_evidence", []).append("MS")
        if directional and rec.get("Start") and rec.get("End"):
            try:
                rec["Strand"] = "-" if float(rec["Start"]) > float(rec["End"]) else "+"
            except ValueError:
                pass
        for fld, val in mapping.constants.items():
            if fld in ORF_FIELDS:
                rec.setdefault(fld, val)
        rec["_source"] = table.name
        records.append(rec)
    return records, warnings


def text_orf_records(px: PaperExtraction) -> list[dict]:
    out = []
    for o in px.text_orfs:
        d = {k: v for k, v in o.model_dump().items()
             if k in ORF_FIELDS and v not in (None, "")}
        if o.associated_mirna and "original_orf_name" not in d:
            d["original_orf_name"] = f"{o.associated_mirna}-encoded peptide"
        if o.associated_mirna:
            d["_associated_mirna"] = o.associated_mirna
        d["_source"] = "texto"
        d["_evidence"] = [e.model_dump() for e in o.evidence]
        out.append({k: (str(v) if not isinstance(v, (list, dict)) else v) for k, v in d.items()})
    return out


def extract_article(art: Article, llm: LLM, max_chars: int = 0) -> ArticleExtraction:
    px, notes = _extract_paper_with_notes(art, llm)
    res = ArticleExtraction(paper=px, warnings=list(notes))
    from .annotation import is_gtf
    for table in art.tables:
        if is_gtf(table):
            res.warnings.append(f"{table.name}: anotação GTF/GFF; usada para atribuir Chr/transcrito (sem IA)")
            continue
        try:
            mp, tnotes = consulta.map_table_by_columns(table, llm, art.artigo)
        except Exception as exc:
            res.warnings.append(f"{table.name}: falha no mapeamento ({exc})")
            continue
        res.warnings.extend(tnotes)
        res.mappings[table.name] = mp
        recs, warns = apply_mapping(table, mp)
        res.records.extend(recs)
        res.warnings.extend(warns)
    res.records.extend(text_orf_records(px))
    return res
