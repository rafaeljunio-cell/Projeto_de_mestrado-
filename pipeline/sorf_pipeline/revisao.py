"""Conferente independente: um segundo modelo, de outra família, revisa cada
decisão que a IA principal tomou. Ele não extrai nada: para cada item recebe o
valor e a evidência e responde só CONFIRMA, DISCORDA ou INCERTO.

Itens conferidos (as únicas decisões da IA no pipeline):
* cada campo do artigo aceito (valor + trecho de onde saiu);
* cada coluna escolhida nas planilhas (cabeçalho + valores de exemplo);
* cada campo das ORFs descritas no texto.
As linhas das planilhas, o DOI e os acessos saem por código e não passam por aqui.

Onde o conferente discorda, o item vira aviso no relatório e vai para
conferencia.csv, para revisão à mão.
"""

from __future__ import annotations

import re

import pandas as pd

from .consulta import COLUMN_FIELDS, Choice, chunk_text, find_header_row, retrieve
from .ingest import Article
from .llm import LLM
from .validate import flag

VERDICTS = ["CONFIRMA", "DISCORDA", "INCERTO"]
SCHEMA = {"type": "object", "properties": {"escolha": {"type": "string", "enum": VERDICTS}},
          "required": ["escolha"]}

SYSTEM = """Você é um revisor independente de uma extração de dados científicos.
Você recebe um valor que outro sistema extraiu e a evidência do artigo.
Responda somente CONFIRMA (a evidência mostra claramente esse valor para esse campo),
DISCORDA (a evidência não sustenta o valor ou ele está no campo errado) ou
INCERTO (a evidência não basta para decidir). Não use conhecimento próprio."""

FIELD_DESC = {
    "paper_title": "título do artigo",
    "paper_citation": "citação do artigo",
    "species": "espécie estudada",
    "original_genome_version": "versão do genoma de referência ou da anotação usada",
    "original_evidence": "métodos usados para identificar ou validar a tradução das ORFs",
    "tissue_or_cell": "tecidos ou tipos de célula das amostras",
    "associated_mirna": "pri-miRNA/miRNA que codifica o peptídeo",
    "functional_information": "efeito ou função biológica do peptídeo",
}


def _ask(llm: LLM, task: str, text: str) -> str:
    try:
        return llm.structured(task, SYSTEM, text, Choice, schema=SCHEMA).escolha
    except Exception as exc:  # o conferente não pode derrubar a extração
        return f"ERRO: {str(exc)[:120]}"


def _evidence_text(art: Article, value: str, quote: str | None) -> str:
    if quote and quote.strip() != value.strip():
        return quote
    ctx = retrieve(chunk_text(art), re.escape(value[:60]), k=1)
    return ctx or value


def review_article(art: Article, ext, llm: LLM) -> tuple[list[dict], list[dict]]:
    """Devolve (linhas para conferencia.csv, flags do artigo)."""
    rows: list[dict] = []
    p = ext.paper.paper

    # 1) campos do artigo
    for ev in p.evidence:
        value = getattr(p, ev.field, None)
        if not value:
            continue
        evid = _evidence_text(art, str(value), ev.quote)
        v = _ask(llm, f"conferir:{art.artigo}:campo:{ev.field}",
                 f"Campo: {FIELD_DESC.get(ev.field, ev.field)}\nValor extraído: {value}\n\nEvidência do artigo:\n{evid}")
        rows.append({"artigo": art.artigo, "tipo": "campo do artigo", "item": ev.field,
                     "valor": value, "evidencia": evid[:500], "veredito": v})

    # 2) colunas escolhidas nas planilhas
    tables = {t.name: t for t in art.tables}
    for tname, mp in ext.mappings.items():
        if not mp.contains_orfs or tname not in tables:
            continue
        raw = tables[tname].raw
        h = mp.header_row if mp.header_row < len(raw) else find_header_row(raw)
        header = [str(x).strip() if pd.notna(x) else f"coluna_{i + 1}" for i, x in enumerate(raw.iloc[h].tolist())]
        body = raw.iloc[h + 1:].copy()
        body.columns = header
        body = body.loc[:, ~pd.Index(header).duplicated()]
        for fld, col in mp.column_map.items():
            if col not in body.columns:
                continue
            sample = [str(x)[:60] for x in body[col].dropna().head(8).tolist()]
            v = _ask(llm, f"conferir:{art.artigo}:{tname}:coluna:{fld}",
                     f"Campo do banco: {COLUMN_FIELDS.get(fld, fld)}\nColuna escolhida na planilha "
                     f"{tname}: '{col}'\nOutras colunas: {', '.join(c for c in body.columns if c != col)[:600]}\n"
                     f"Valores de exemplo da coluna escolhida: {sample}\n\n"
                     "Essa coluna contém mesmo o campo do banco?")
            rows.append({"artigo": art.artigo, "tipo": "coluna da planilha", "item": f"{tname} → {fld}",
                         "valor": col, "evidencia": "; ".join(sample)[:500], "veredito": v})

    # 3) campos das ORFs descritas no texto
    for o in ext.paper.text_orfs:
        for ev in o.evidence:
            value = getattr(o, ev.field, None)
            if not value:
                continue
            evid = _evidence_text(art, str(value), ev.quote)
            v = _ask(llm, f"conferir:{art.artigo}:orf:{o.original_orf_name}:{ev.field}",
                     f"Peptídeo: {o.original_orf_name}\nCampo: {FIELD_DESC.get(ev.field, ev.field)}\n"
                     f"Valor extraído: {value}\n\nEvidência do artigo:\n{evid}")
            rows.append({"artigo": art.artigo, "tipo": "ORF do texto", "item": f"{o.original_orf_name} → {ev.field}",
                         "valor": value, "evidencia": evid[:500], "veredito": v})

    flags = [flag("aviso", "conferente_discorda", f"{r['tipo']} {r['item']} = {str(r['valor'])[:80]!r}")
             for r in rows if r["veredito"] == "DISCORDA"]
    return rows, flags


def summarize(rows: list[dict]) -> str:
    if not rows:
        return "Conferente: nenhum item conferido."
    n = len(rows)
    c = {v: sum(r["veredito"] == v for r in rows) for v in VERDICTS}
    err = n - sum(c.values())
    pct = 100 * c["CONFIRMA"] / n
    return (f"Conferente: {n} decisões da IA revisadas; concordância {pct:.0f}% "
            f"({c['CONFIRMA']} confirmadas, {c['DISCORDA']} discordâncias, {c['INCERTO']} incertas"
            + (f", {err} com erro do conferente" if err else "") + ").")
