"""Consulta campo a campo, sem geração livre.

Cada campo do banco vira UMA pergunta específica, feita separadamente:

* No texto do artigo, a IA só pode COPIAR um trecho. A resposta e a frase de
  onde ela saiu são conferidas pelo código contra o PDF; se não estiverem lá
  palavra por palavra, a resposta é descartada (fica NA) e o motivo vai para o
  relatório. Cada pergunta recebe só os parágrafos relevantes para ela.
* Nas planilhas, a pergunta é "qual coluna tem X?" e a IA só pode escolher um
  dos cabeçalhos que existem (ou NENHUMA). Depois o código confere se o
  conteúdo da coluna tem a cara certa (proteína, DNA, número, fita...).
* DOI e códigos de acesso (GEO, SRA, PRIDE...) saem por expressão regular,
  sem IA nenhuma.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

import pandas as pd
from pydantic import BaseModel

from .ingest import Article, Table
from .llm import LLM
from .schema import COORD_STRING, SUPPORT_FIELDS, Evidence, PaperExtraction, PaperMetadata, TableMapping, TextOrf
from .validate import _squash

SYSTEM = """Você é um extrator de dados de artigos científicos sobre small ORFs, micropeptídeos
e miPEPs de plantas. Você NÃO escreve nem resume nada: só copia.
Regras:
1. Responda apenas o que foi perguntado, copiando o trecho EXATAMENTE como está no texto,
   com as mesmas palavras, números e grafia.
2. `trecho` é a frase completa do texto de onde a resposta foi copiada, também literal.
3. Se a informação não estiver escrita no texto fornecido, responda null nos dois campos.
   Nunca use conhecimento próprio, nunca deduza, nunca complete."""


class Literal_(BaseModel):
    resposta: Optional[str] = None
    trecho: Optional[str] = None


class LiteralList(BaseModel):
    respostas: list[str] = []


class Choice(BaseModel):
    escolha: str


# --------------------------------------------------------------------------
# Recorte do texto: cada pergunta recebe só os parágrafos que interessam
# --------------------------------------------------------------------------

@dataclass
class Chunk:
    page: int
    text: str


def chunk_text(art: Article, size: int = 1400) -> list[Chunk]:
    chunks: list[Chunk] = []
    for i, page in enumerate(art.pages, 1):
        paras = [p.strip() for p in re.split(r"\n\s*\n", page) if p.strip()]
        buf = ""
        for p in paras:
            if len(buf) + len(p) > size and buf:
                chunks.append(Chunk(i, buf))
                buf = ""
            buf = f"{buf}\n{p}" if buf else p
        if buf:
            chunks.append(Chunk(i, buf))
    return chunks


def retrieve(chunks: list[Chunk], keywords: str, k: int = 4, pages: tuple[int, ...] = ()) -> str:
    pat = re.compile(keywords, re.I)
    scored = []
    for idx, c in enumerate(chunks):
        hits = len(pat.findall(c.text)) if keywords else 0
        if pages and c.page in pages:
            hits += 3
        if hits:
            scored.append((hits, -idx, c))
    best = [c for _, _, c in sorted(scored, key=lambda t: (t[0], t[1]), reverse=True)[:k]]
    best.sort(key=lambda c: chunks.index(c))
    return "\n\n".join(f"[página {c.page}]\n{c.text}" for c in best)


# --------------------------------------------------------------------------
# Campos do artigo
# --------------------------------------------------------------------------

PAPER_FIELDS: dict[str, tuple[str, str, tuple[int, ...]]] = {
    # campo: (pergunta, palavras-chave para achar os parágrafos, páginas favorecidas)
    "paper_title": (
        "Qual é o título do artigo?", r"", (1,)),
    "paper_citation": (
        "Qual é a citação do artigo como impressa no próprio artigo (linha que começa com 'Citation' "
        "ou equivalente, com autores, ano, título e revista)?", r"citation|cite this", (1,)),
    "species": (
        "Qual é o nome científico da espécie de planta ou fungo estudada?",
        r"\b(Zea|Oryza|Arabidopsis|Solanum|Glycine|Triticum|Hordeum|Medicago|Nicotiana|Brassica|"
        r"Sorghum|Vitis|Populus|Physcomitrium|Physcomitrella|Marchantia|Lotus|Setaria|Capsicum|Cucumis|"
        r"Gossypium|Phaseolus|Pisum|Saccharomyces|Neurospora|Aspergillus|Fusarium|Magnaporthe|Ustilago|"
        r"Botrytis) [a-z]{3,}|species|cultivar|ecotype|inbred line", (1,)),
    "original_genome_version": (
        "Qual versão do genoma de referência ou da anotação foi usada para mapear as leituras ou "
        "anotar as ORFs (ex.: TAIR10, IRGSP-1.0, B73 AGPv4, SL4.0)?",
        r"genome|assembly|reference|annotation|version|v\d|TAIR|IRGSP|AGP|SL\d|Araport|mapped", ()),
    "original_evidence": (
        "Quais métodos experimentais o artigo usou para identificar ou validar a tradução das ORFs/"
        "peptídeos (ex.: Ribo-seq, espectrometria de massas, ensaio funcional)? Copie a frase.",
        r"ribo-?seq|ribosome profiling|mass spectrometr|LC-?MS|MS/MS|peptidom|proteom|translat|"
        r"synthetic peptide|western|knock|overexpress", ()),
    "tissue_or_cell": (
        "De quais tecidos, órgãos ou tipos de célula vieram as amostras?",
        r"tissue|root|leaf|leaves|seedling|flower|stem|ear|tassel|fruit|seed|cell|collected|sample", ()),
}

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
ACCESSION_RE = re.compile(
    r"\b(GSE\d{3,}|GSM\d{3,}|SR[APRX]\d{5,}|ERR\d{5,}|DRR\d{5,}|PRJ(?:NA|EB|DB)\d{3,}|PXD\d{6}|"
    r"MSV\d{9}|E-MTAB-\d+|CRA\d{6}|CNP\d{7})\b")


def check_literal(ans: Literal_, corpus_sq: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Devolve (resposta, trecho, motivo_da_rejeição)."""
    if not ans.resposta:
        return None, None, None
    r_sq, t_sq = _squash(ans.resposta), _squash(ans.trecho or "")
    if len(r_sq) < 2:
        return None, None, "resposta vazia"
    if r_sq not in corpus_sq:
        return None, None, f"resposta não está no texto: {ans.resposta[:80]!r}"
    if t_sq and t_sq not in corpus_sq:
        k = min(40, len(t_sq) // 2)
        if not (t_sq[:k] in corpus_sq and t_sq[-k:] in corpus_sq):
            return ans.resposta.strip(), None, None  # a resposta é literal; o trecho não
    return ans.resposta.strip(), (ans.trecho or "").strip() or None, None


def ask_literal(llm: LLM, task: str, question: str, context: str, corpus_sq: str):
    user = f"Pergunta: {question}\n\nTexto (copie daqui):\n{context}"
    ans = llm.structured(task, SYSTEM, user, Literal_)
    return check_literal(ans, corpus_sq)


def extract_paper_fields(art: Article, llm: LLM) -> tuple[PaperExtraction, list[str]]:
    chunks = chunk_text(art)
    corpus = art.full_text + "\n" + "\n".join(art.supp_text.values())
    corpus_sq = _squash(corpus)
    notes: list[str] = []
    values: dict[str, Optional[str]] = {}
    evidence: list[Evidence] = []

    for fld, (question, kw, pages) in PAPER_FIELDS.items():
        if art.meta.get(fld) or (fld == "original_genome_version" and art.meta.get("genome_version")):
            continue  # o meta.yaml já diz; não pergunta
        ctx = retrieve(chunks, kw, pages=pages) or "\n".join(c.text for c in chunks[:3])
        val, quote, why = ask_literal(llm, f"campo:{art.artigo}:{fld}", question, ctx, corpus_sq)
        values[fld] = val
        if why:
            notes.append(f"{fld}: resposta descartada ({why})")
        if val:
            evidence.append(Evidence(field=fld, quote=quote or val))

    first_pages = "\n".join(art.pages[:2])
    doi = art.meta.get("DOI") or next(iter(DOI_RE.findall(first_pages) or DOI_RE.findall(corpus)), None)
    accessions = sorted(set(ACCESSION_RE.findall(corpus)))

    paper = PaperMetadata(
        DOI=doi.rstrip(".,;)") if doi else None,
        paper_title=values.get("paper_title"),
        paper_citation=values.get("paper_citation"),
        species=values.get("species"),
        original_genome_version=values.get("original_genome_version"),
        original_evidence=values.get("original_evidence"),
        tissue_or_cell=values.get("tissue_or_cell"),
        data_source="; ".join(accessions) or None,
        evidence=evidence,
    )
    return PaperExtraction(paper=paper, text_orfs=[]), notes


# --------------------------------------------------------------------------
# ORFs descritas no texto (artigos de miPEP)
# --------------------------------------------------------------------------

ORF_NAME_KW = r"miPEP\w*|micropeptide|small peptide|sORF\w*|uORF\w*|smORF|encoded peptide|PEP\d"
AA_SEQ_RE = re.compile(r"\b(M[ACDEFGHIKLMNPQRSTVWY]{4,150})\b")


def extract_text_orfs(art: Article, llm: LLM, max_orfs: int = 20) -> tuple[list[TextOrf], list[str]]:
    chunks = chunk_text(art)
    corpus_sq = _squash(art.full_text)
    notes: list[str] = []
    ctx = retrieve(chunks, ORF_NAME_KW, k=5)
    if not ctx:
        return [], notes
    user = ("Pergunta: Liste os NOMES dos peptídeos ou ORFs que o texto descreve INDIVIDUALMENTE "
            "(ex.: miPEP165a, miPEP171b). Copie cada nome exatamente. Não liste categorias "
            "genéricas como 'sORFs' ou 'small peptides'. Se não houver, devolva lista vazia.\n\n"
            f"Texto:\n{ctx}")
    names = llm.structured(f"orfs:{art.artigo}:nomes", SYSTEM, user, LiteralList).respostas
    names = [n.strip() for n in names if n and _squash(n) in corpus_sq and len(n.strip()) >= 3]
    names = list(dict.fromkeys(names))[:max_orfs]

    orfs = []
    for name in names:
        kw = re.escape(name)
        ctx = retrieve(chunks, kw, k=4)
        o = TextOrf(original_orf_name=name)
        # sequência: só se aparecer literalmente no texto, perto do nome
        seqs = [s for s in AA_SEQ_RE.findall(retrieve(chunks, kw, k=2)) if not set(s) <= set("ACGTMN")]
        if seqs:
            o.aa_orf_sequence = seqs[0]
        for fld, q in [
            ("associated_mirna", f"Qual pri-miRNA ou miRNA codifica o {name}?"),
            ("original_evidence", f"Como a tradução ou a atividade do {name} foi comprovada (método)?"),
            ("functional_information", f"Qual efeito ou função biológica o artigo atribui ao {name}?"),
            ("tissue_or_cell", f"Em qual tecido ou tipo de célula o {name} foi estudado?"),
        ]:
            val, quote, why = ask_literal(llm, f"orf:{art.artigo}:{name}:{fld}", q, ctx, corpus_sq)
            if why:
                notes.append(f"{name}/{fld}: resposta descartada ({why})")
            if val:
                setattr(o, fld, val)
                o.evidence.append(Evidence(field=fld, quote=quote or val))
        orfs.append(o)
    return orfs, notes


# --------------------------------------------------------------------------
# Tabelas: coluna por coluna, escolhendo entre os cabeçalhos que existem
# --------------------------------------------------------------------------

NONE = "NENHUMA"

COLUMN_FIELDS: dict[str, str] = {
    "original_orf_id": "o identificador de cada ORF/sORF/peptídeo",
    "original_orf_name": "o nome da ORF ou do peptídeo (ex.: miPEP165a), se for diferente do identificador",
    "original_orf_type": "o tipo ou classe da ORF (uORF, dORF, lncRNA, intergênica...)",
    COORD_STRING: "a coordenada completa numa única coluna (ex.: Chr1:1000-1200(+))",
    "Chr": "o cromossomo",
    "Start": "a posição inicial (start) da ORF no genoma",
    "End": "a posição final (end) da ORF no genoma",
    "Strand": "a fita (+ ou -)",
    "aa_orf_sequence": "a sequência de AMINOÁCIDOS do peptídeo",
    "nt_orf_sequence": "a sequência de NUCLEOTÍDEOS da ORF",
    "aa_orf_length": "o tamanho do peptídeo em aminoácidos",
    "transcript_id": "o identificador do transcrito",
    "gene_id": "o identificador do gene",
    "gene_name": "o nome do gene",
    "tissue_or_cell": "o tecido ou tipo de célula",
    "ms_support": "se a ORF foi detectada por espectrometria de massas (nº de peptídeos, PSMs, sim/não)",
    "ribo_support": "se a ORF tem suporte de Ribo-seq (leituras, sim/não)",
}

AA_RE = re.compile(r"^[ACDEFGHIKLMNPQRSTVWYXUO*]+$")
NT_RE = re.compile(r"^[ACGTUN]+$")


def _values(body: pd.DataFrame, col: str, n: int = 60) -> list[str]:
    v = body[col].dropna().astype(str).str.strip()
    return [x for x in v[v != ""].head(n)]


def column_looks_like(fld: str, vals: list[str]) -> bool:
    """Confere pelo conteúdo se a coluna escolhida faz sentido para o campo."""
    if not vals:
        return False

    def share(pred) -> float:
        return sum(1 for x in vals if pred(x)) / len(vals)

    def num(x):
        try:
            float(x.replace(",", ""))
            return True
        except ValueError:
            return False

    if fld == "aa_orf_sequence":
        return share(lambda x: AA_RE.match(x.upper()) and not NT_RE.match(x.upper()) and len(x) >= 5) >= 0.8
    if fld == "nt_orf_sequence":
        return share(lambda x: NT_RE.match(x.upper()) and len(x) >= 9) >= 0.8
    if fld in ("Start", "End", "aa_orf_length"):
        return share(num) >= 0.8
    if fld == "Strand":
        return share(lambda x: x.strip().lower() in {"+", "-", "1", "-1", "plus", "minus", "forward", "reverse"}) >= 0.8
    if fld == COORD_STRING:
        from .extract import parse_coord_string
        return share(lambda x: bool(parse_coord_string(x))) >= 0.8
    if fld in SUPPORT_FIELDS:
        return share(lambda x: num(x) or x.strip().lower() in {"yes", "no", "y", "n", "true", "false", "+", "-"}) >= 0.8
    return True


def find_header_row(raw: pd.DataFrame, max_rows: int = 15) -> int:
    """Linha do cabeçalho: a primeira em que a maioria das células é texto e a
    linha seguinte ocupa as mesmas colunas (títulos acima dela ficam de fora)."""
    n = min(max_rows, len(raw) - 1)
    for i in range(max(n, 0)):
        row, nxt = raw.iloc[i], raw.iloc[i + 1]
        filled = row.notna()
        if filled.sum() < 2:
            continue
        texty = sum(1 for v in row[filled] if not re.fullmatch(r"[-+\d.,eE]+", str(v).strip()))
        if texty / filled.sum() >= 0.6 and (nxt.notna() & filled).sum() >= 0.6 * filled.sum():
            return i
    return 0


def _preview(header: list[str], body: pd.DataFrame, rows: int = 5) -> str:
    lines = [" ¦ ".join(header)]
    for _, r in body.head(rows).iterrows():
        lines.append(" ¦ ".join("" if pd.isna(v) else str(v)[:40] for v in r.tolist()))
    return "\n".join(lines)


def map_table_by_columns(table: Table, llm: LLM, artigo: str) -> tuple[TableMapping, list[str]]:
    notes: list[str] = []
    raw = table.raw
    h = find_header_row(raw)
    header = [str(x).strip() if pd.notna(x) else f"coluna_{i + 1}" for i, x in enumerate(raw.iloc[h].tolist())]
    body = raw.iloc[h + 1:].copy()
    body.columns = header
    body = body.loc[:, ~pd.Index(header).duplicated()]
    header = list(body.columns)
    title = " ".join(str(v) for v in raw.iloc[:h].stack().tolist())[:300] if h else ""
    preview = _preview(header, body)

    yn = llm.structured(
        f"tabela:{artigo}:{table.name}:tem_orfs", SYSTEM,
        "Pergunta: Nesta tabela, cada linha (abaixo do cabeçalho) é uma ORF, sORF ou peptídeo? "
        "Responda SIM ou NAO.\n\n"
        f"Planilha: {table.name}\nTítulo: {title or '(sem título)'}\n{preview}",
        Choice, schema={"type": "object", "properties": {"escolha": {"type": "string", "enum": ["SIM", "NAO"]}},
                        "required": ["escolha"]})
    if yn.escolha != "SIM":
        return TableMapping(contains_orfs=False, header_row=h), notes

    colmap: dict[str, str] = {}
    choice_schema = {"type": "object", "properties": {"escolha": {"type": "string", "enum": header + [NONE]}},
                     "required": ["escolha"]}
    for fld, desc in COLUMN_FIELDS.items():
        ans = llm.structured(
            f"tabela:{artigo}:{table.name}:coluna:{fld}", SYSTEM,
            f"Pergunta: Qual coluna desta tabela contém {desc}? Responda com o nome exato de UMA "
            f"coluna, ou {NONE} se nenhuma contém isso.\n\nPlanilha: {table.name}\n{preview}",
            Choice, schema=choice_schema)
        col = ans.escolha
        if col == NONE or col not in header:
            continue
        if not column_looks_like(fld, _values(body, col)):
            notes.append(f"{table.name}: coluna '{col}' recusada para {fld} (o conteúdo não confere)")
            continue
        colmap[fld] = col

    constants: dict[str, str] = {}
    if title and "original_orf_type" not in colmap:
        m = re.search(r"\b(u-?ORFs?|d-?ORFs?|uoORFs?|lncRNA[- ]?\w*|miPEPs?|intergenic \w+|circRNA\w*)\b", title, re.I)
        if m:
            constants["original_orf_type"] = m.group(1)

    return TableMapping(contains_orfs=True, header_row=h, column_map=colmap, constants=constants), notes
