"""Conferências no NCBI com Biopython (Bio.Entrez e Bio.SeqIO).

Nada aqui é gerado por IA: são consultas às bases do NCBI.

1. Taxonomia: a espécie extraída vira TaxID, nome científico oficial, linhagem e
   reino (Viridiplantae = planta, Fungi = fungo). Se a espécie não existe no
   NCBI Taxonomy, vira aviso.
2. PubMed: pelo DOI acha o PMID, confere o título extraído e, se o artigo não
   tinha citação impressa, monta a citação com os campos do PubMed.
3. Acessos de dados citados no artigo (GEO, SRA, BioProject): confere se existem.
   PRIDE/MassIVE (PXD, MSV) não são do NCBI e ficam de fora.
4. Genoma: com `assembly_ncbi` no meta.yaml (ex.: GCF_000005005.2), busca a
   sequência nas coordenadas de cada ORF sem íntron e compara com a extraída.
   O NCBI guarda as versões antigas dos genomas, então dá para conferir na mesma
   versão usada pelo artigo.

O NCBI pede um e-mail de contato (`ncbi_email` no config.yaml). Sem chave, o
limite é de 3 consultas por segundo; com `ncbi_api_key` (gratuita, na conta do
NCBI), 10 por segundo. O Biopython respeita esses limites sozinho.
"""

from __future__ import annotations

import difflib
import re
from functools import lru_cache
from io import StringIO

import requests

from .bio import clean_nt, revcomp
from .validate import flag

_configured = False


def configure(email: str | None, api_key: str | None = None, tool: str = "sorf_pipeline") -> None:
    global _configured
    from Bio import Entrez

    if not email:
        raise RuntimeError("Para usar o NCBI, preencha 'ncbi_email' no config.yaml (o NCBI exige um contato).")
    Entrez.email = email
    Entrez.tool = tool
    if api_key:
        Entrez.api_key = api_key
    _configured = True


# ---- chamadas ao NCBI (finas, para poder simular nos testes) ----------------

def _esearch(db: str, term: str, retmax: int = 5) -> dict:
    from Bio import Entrez

    with Entrez.esearch(db=db, term=term, retmax=retmax) as h:
        return Entrez.read(h)


def _esummary(db: str, uid: str) -> list:
    from Bio import Entrez

    with Entrez.esummary(db=db, id=uid) as h:
        return Entrez.read(h)


def _efetch_taxonomy(taxid: str) -> list:
    from Bio import Entrez

    with Entrez.efetch(db="taxonomy", id=taxid, retmode="xml") as h:
        return Entrez.read(h)


def _efetch_fasta(acc: str, start: int, end: int, strand: int) -> str:
    from Bio import Entrez, SeqIO

    with Entrez.efetch(db="nuccore", id=acc, rettype="fasta", retmode="text",
                       seq_start=start, seq_stop=end, strand=strand) as h:
        rec = SeqIO.read(StringIO(h.read()), "fasta")
    return str(rec.seq).upper()


def _assembly_reports(assembly: str) -> list[dict]:
    url = f"https://api.ncbi.nlm.nih.gov/datasets/v2/genome/accession/{assembly}/sequence_reports"
    reports, token = [], None
    for _ in range(50):
        params = {"page_size": 1000}
        if token:
            params["page_token"] = token
        r = requests.get(url, params=params, timeout=60)
        r.raise_for_status()
        data = r.json()
        reports += data.get("reports", [])
        token = data.get("next_page_token")
        if not token:
            break
    return reports


# ---- 1. Taxonomia -----------------------------------------------------------

@lru_cache(maxsize=256)
def taxonomy(species: str) -> dict | None:
    name = re.sub(r"\s+", " ", species).strip()
    res = _esearch("taxonomy", f'"{name}"[Scientific Name]')
    ids = res.get("IdList", [])
    if not ids:
        res = _esearch("taxonomy", name)
        ids = res.get("IdList", [])
    if not ids:
        return None
    rec = _efetch_taxonomy(ids[0])[0]
    lineage = rec.get("Lineage", "")
    if "Viridiplantae" in lineage:
        reino = "Plantae"
    elif "Fungi" in lineage:
        reino = "Fungi"
    else:
        reino = "outro"
    return {"taxid": str(rec.get("TaxId", ids[0])), "species_ncbi": rec.get("ScientificName", name),
            "linhagem": lineage, "reino": reino}


# ---- 2. PubMed --------------------------------------------------------------

def pubmed_by_doi(doi: str) -> dict | None:
    res = _esearch("pubmed", f"{doi}[DOI]")
    ids = res.get("IdList", [])
    if not ids:
        return None
    s = _esummary("pubmed", ids[0])[0]
    authors = list(s.get("AuthorList", []))
    year = str(s.get("PubDate", ""))[:4]
    first = authors[0] if authors else ""
    who = f"{first} et al." if len(authors) > 1 else first
    journal = s.get("Source") or s.get("FullJournalName", "")
    vol, pages = s.get("Volume", ""), s.get("Pages", "") or s.get("ELocationID", "")
    citation = f"{who} ({year}). {s.get('Title', '').rstrip('.')}. {journal}" + \
        (f" {vol}" if vol else "") + (f":{pages}" if pages else "") + "."
    return {"pmid": str(ids[0]), "title": str(s.get("Title", "")), "citation": citation}


# ---- 3. Acessos de dados -----------------------------------------------------

ACCESSION_DB = [
    (re.compile(r"^GS[EM]\d+$"), "gds", "{}[ACCN]"),
    (re.compile(r"^(SR|ER|DR)[APRX]\d+$"), "sra", "{}[Accession]"),
    (re.compile(r"^PRJ(NA|EB|DB)\d+$"), "bioproject", "{}[Project Accession]"),
]


def check_accession(acc: str) -> dict | None:
    """None = não é base do NCBI; senão {'acesso', 'base', 'existe'}."""
    for pat, db, fmt in ACCESSION_DB:
        if pat.match(acc):
            n = int(_esearch(db, fmt.format(acc), retmax=1).get("Count", 0))
            return {"acesso": acc, "base": db, "existe": n > 0}
    return None


# ---- 4. Genoma ---------------------------------------------------------------

class NcbiGenomeChecker:
    def __init__(self, assembly: str, max_checks: int = 50):
        self.assembly = assembly
        self.max_checks = max_checks
        self.done = 0
        self.chr_to_acc: dict[str, str] = {}
        for rep in _assembly_reports(assembly):
            acc = rep.get("refseq_accession") or rep.get("genbank_accession")
            if not acc:
                continue
            for name in {rep.get("chr_name"), rep.get("sequence_name"), rep.get("ucsc_style_name"),
                         rep.get("genbank_accession"), rep.get("refseq_accession")}:
                if name and name != "na":
                    key = re.sub(r"^chr(omosome)?[\s_]?", "", str(name), flags=re.I)
                    self.chr_to_acc.setdefault(key, acc)
        if not self.chr_to_acc:
            raise RuntimeError(f"Montagem {assembly} não encontrada no NCBI Datasets")

    def check(self, r: dict) -> list[dict]:
        nt = r.get("nt_orf_sequence")
        s, e, strand, chrom = r.get("Start"), r.get("End"), r.get("Strand"), r.get("Chr")
        if not (nt and s and e and strand and chrom) or int(e) - int(s) + 1 != len(nt):
            return []
        if self.done >= self.max_checks:
            return []
        acc = self.chr_to_acc.get(re.sub(r"^chr(omosome)?[\s_]?", "", str(chrom), flags=re.I))
        if not acc:
            return [flag("aviso", "cromossomo_fora_da_montagem",
                          f"Cromossomo '{chrom}' não existe na montagem {self.assembly}")]
        self.done += 1
        try:
            ref = _efetch_fasta(acc, int(s), int(e), 1 if strand == "+" else 2)
        except Exception as exc:
            return [flag("aviso", "genoma_nao_verificado", f"NCBI: {str(exc)[:100]}")]
        nt = clean_nt(nt)
        if ref == nt:
            return []
        if revcomp(ref) == nt:
            return [flag("erro", "fita_trocada", "Sequência bate com a fita oposta no NCBI; Strand provavelmente errado")]
        return [flag("erro", "genoma_diverge",
                     f"Sequência nas coordenadas ({self.assembly}, {acc}) difere do nt extraído; "
                     "confira se as coordenadas são 0- ou 1-based")]


# ---- tudo junto, por artigo --------------------------------------------------

def check_article(paper: dict, species: str | None, accessions: list[str]) -> tuple[dict, list[dict]]:
    """Devolve (campos novos para artigos.csv, flags do artigo)."""
    info: dict = {}
    flags: list[dict] = []

    if species:
        try:
            tx = taxonomy(species)
        except Exception as exc:
            tx = None
            flags.append(flag("aviso", "ncbi_indisponivel", f"Taxonomy: {str(exc)[:100]}"))
        if tx:
            info.update(tx)
            if tx["reino"] == "outro":
                flags.append(flag("aviso", "fora_do_escopo", f"{tx['species_ncbi']} não é planta nem fungo"))
        elif not any(f["codigo"] == "ncbi_indisponivel" for f in flags):
            flags.append(flag("aviso", "especie_nao_encontrada", f"'{species}' não existe no NCBI Taxonomy"))

    doi = paper.get("DOI")
    if doi:
        try:
            pm = pubmed_by_doi(doi)
        except Exception as exc:
            pm = None
            flags.append(flag("aviso", "ncbi_indisponivel", f"PubMed: {str(exc)[:100]}"))
        if pm:
            info["pmid"] = pm["pmid"]
            info["citacao_pubmed"] = pm["citation"]
            title = paper.get("paper_title")
            if title and pm["title"]:
                ratio = difflib.SequenceMatcher(None, title.lower().rstrip("."), pm["title"].lower().rstrip(".")).ratio()
                if ratio < 0.8:
                    flags.append(flag("erro", "titulo_diverge_pubmed",
                                      f"Título extraído difere do PubMed ({ratio:.0%}): {pm['title']}"))

    for acc in accessions:
        try:
            res = check_accession(acc)
        except Exception as exc:
            flags.append(flag("aviso", "ncbi_indisponivel", f"{acc}: {str(exc)[:80]}"))
            continue
        if res and not res["existe"]:
            flags.append(flag("erro", "acesso_inexistente", f"{acc} não existe no NCBI ({res['base']})"))
    return info, flags
