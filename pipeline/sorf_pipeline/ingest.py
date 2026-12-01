"""Leitura da pasta de um artigo: PDF principal, material suplementar e meta.yaml.

Estrutura esperada (veja articles/README.md):

    articles/P5/
        meta.yaml              # artigo, DOI, espécie... (opcional, mas recomendado)
        paper.pdf              # ou qualquer .pdf na raiz; .txt/.md também servem
        supplementary/         # xlsx, xls, csv, tsv, txt, pdf, docx
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import yaml

TABLE_EXT = {".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".tab"}
TEXT_EXT = {".txt", ".md"}
DOC_EXT = {".pdf", ".docx"}


@dataclass
class Table:
    name: str            # "arquivo.xlsx::Planilha1"
    raw: pd.DataFrame    # lida sem cabeçalho (header=None), tudo como texto


@dataclass
class Article:
    artigo: str
    folder: Path
    meta: dict
    pages: list[str]                       # texto do artigo, uma string por página
    supp_text: dict[str, str] = field(default_factory=dict)
    tables: list[Table] = field(default_factory=list)
    main_file: str = ""
    skipped: list[str] = field(default_factory=list)  # arquivos sem texto (imagens)

    @property
    def full_text(self) -> str:
        return "\n\n".join(f"[página {i + 1}]\n{p}" for i, p in enumerate(self.pages))


def pdf_pages(path: Path) -> list[str]:
    """Texto do PDF por página. Usa pdftotext (poppler) se existir, senão pdfplumber."""
    if shutil.which("pdftotext"):
        out = subprocess.run(
            # sem -layout: em PDFs de duas colunas o -layout intercala as colunas
            # linha a linha e quebra as frases (os trechos citados não eram achados)
            ["pdftotext", "-enc", "UTF-8", str(path), "-"],
            capture_output=True, text=True, timeout=300,
        )
        if out.returncode == 0 and out.stdout.strip():
            pages = out.stdout.split("\f")
            while pages and not pages[-1].strip():
                pages.pop()
            return pages
    # Sem pdftotext (comum no Windows): pypdf segue a ordem de leitura e respeita
    # as duas colunas; o pdfplumber fica só como último recurso.
    try:
        import pypdf

        return [(pg.extract_text() or "") for pg in pypdf.PdfReader(str(path)).pages]
    except Exception:
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            return [(pg.extract_text() or "") for pg in pdf.pages]


def docx_text(path: Path) -> str:
    import docx

    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        for r in t.rows:
            parts.append("\t".join(c.text for c in r.cells))
    return "\n".join(parts)


def read_tables(path: Path) -> list[Table]:
    ext = path.suffix.lower()
    tables: list[Table] = []
    if ext in {".xlsx", ".xlsm", ".xls"}:
        sheets = pd.read_excel(path, sheet_name=None, header=None, dtype=str)
        for sheet, df in sheets.items():
            df = df.dropna(how="all").dropna(axis=1, how="all")
            if not df.empty:
                tables.append(Table(f"{path.name}::{sheet}", df.reset_index(drop=True)))
    else:
        sep = "," if ext == ".csv" else "\t"
        df = pd.read_csv(path, sep=sep, header=None, dtype=str, engine="python",
                         on_bad_lines="skip", comment=None)
        df = df.dropna(how="all").dropna(axis=1, how="all")
        if not df.empty:
            tables.append(Table(path.name, df.reset_index(drop=True)))
    return tables


SKIP_NAMES = {"meta.yaml", "meta.yml", "readme.md", ".gitkeep"}


def _main_document(folder: Path) -> Path | None:
    """O artigo principal: paper.pdf se existir; senão o MAIOR PDF da pasta
    (a tabela suplementar em .docx ou um PDF pequeno de suplementar não podem
    ser confundidos com o artigo); só então .docx/.md/.txt."""
    for name in ("paper.pdf", "paper.md", "paper.txt"):
        if (folder / name).exists():
            return folder / name
    files = [p for p in folder.iterdir() if p.is_file() and p.name.lower() not in SKIP_NAMES]
    pdfs = [p for p in files if p.suffix.lower() == ".pdf"]
    if pdfs:
        return max(pdfs, key=lambda p: p.stat().st_size)
    others = [p for p in files if p.suffix.lower() in {".docx"} | TEXT_EXT]
    return max(others, key=lambda p: p.stat().st_size) if others else None


def _read_supplementary(art: "Article", p: Path) -> None:
    ext = p.suffix.lower()
    try:
        if ext in TABLE_EXT:
            art.tables.extend(read_tables(p))
        elif ext == ".pdf":
            art.supp_text[p.name] = "\n".join(pdf_pages(p))
        elif ext == ".docx":
            art.supp_text[p.name] = docx_text(p)
        elif ext in TEXT_EXT:
            art.supp_text[p.name] = p.read_text(encoding="utf-8", errors="replace")
        else:
            art.skipped.append(p.name)  # imagens etc.: não dá para extrair texto
    except Exception as exc:  # um arquivo ruim não derruba o artigo
        art.supp_text[f"{p.name} (ERRO)"] = f"Falha ao ler: {exc}"


def load_article(folder: Path) -> Article:
    folder = Path(folder)
    meta_path = folder / "meta.yaml"
    meta = yaml.safe_load(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta = meta or {}
    artigo = str(meta.get("artigo") or folder.name)

    main = _main_document(folder)
    if main is None:
        raise FileNotFoundError(f"Nenhum PDF/texto principal em {folder}")
    if main.suffix.lower() == ".pdf":
        pages = pdf_pages(main)
    elif main.suffix.lower() == ".docx":
        pages = [docx_text(main)]
    else:
        pages = main.read_text(encoding="utf-8", errors="replace").split("\f")

    art = Article(artigo=artigo, folder=folder, meta=meta, pages=pages, main_file=main.name)

    # Material suplementar: a pasta supplementary/ E qualquer outro arquivo
    # solto na pasta do artigo (planilhas, docx, PDFs menores).
    supp_files = [p for p in sorted(folder.iterdir())
                  if p.is_file() and p != main and p.name.lower() not in SKIP_NAMES]
    supp = folder / "supplementary"
    if supp.is_dir():
        supp_files += [p for p in sorted(supp.rglob("*"))
                       if p.is_file() and p.name.lower() not in SKIP_NAMES]
    for p in supp_files:
        _read_supplementary(art, p)
    return art


def list_articles(root: Path) -> list[Path]:
    root = Path(root)
    return sorted(p for p in root.iterdir()
                  if p.is_dir() and not p.name.startswith(("_", ".")))
