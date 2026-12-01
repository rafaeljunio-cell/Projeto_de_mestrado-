"""Checagens que precisam de internet (rodam no GitHub Actions com --online).

* DOI: confere no Crossref se existe e se o título bate.
* Genoma: busca a sequência das coordenadas no Ensembl (inclui Ensembl Plants e
  Fungi) e compara com a sequência nt extraída. Só para ORFs sem íntron
  (End-Start+1 == tamanho do nt) e com a espécie definida em meta.yaml
  (ensembl_species: arabidopsis_thaliana, zea_mays, oryza_sativa...).
  Atenção: o Ensembl usa a versão de genoma atual dele; se o artigo usou outra,
  divergências são esperadas e o relatório deixa isso claro.

O Crossref pede um e-mail de contato: defina a variável de ambiente CONTACT_EMAIL.
"""

from __future__ import annotations

import difflib
import os
import time

import requests

from .bio import revcomp
from .validate import flag


def _headers() -> dict:
    contact = os.environ.get("CONTACT_EMAIL", "")
    return {"User-Agent": f"sorf-pipeline/1.0 ({'mailto:' + contact if contact else 'no-contact'})"}


def check_doi(doi: str, title: str | None) -> list[dict]:
    try:
        r = requests.get(f"https://api.crossref.org/works/{doi}", headers=_headers(), timeout=30)
    except requests.RequestException as exc:
        return [flag("aviso", "doi_nao_verificado", f"Crossref indisponível: {exc}")]
    if r.status_code == 404:
        return [flag("erro", "doi_inexistente", f"DOI {doi} não existe no Crossref")]
    if r.status_code != 200:
        return [flag("aviso", "doi_nao_verificado", f"Crossref respondeu {r.status_code}")]
    real = " ".join(r.json().get("message", {}).get("title", []) or [])
    if title and real:
        ratio = difflib.SequenceMatcher(None, title.lower(), real.lower()).ratio()
        if ratio < 0.8:
            return [flag("erro", "doi_titulo_diverge",
                         f"Título extraído difere do Crossref ({ratio:.0%}): {real}")]
    return []


class EnsemblChecker:
    def __init__(self, species: str, max_checks: int = 200):
        self.species = species
        self.max_checks = max_checks
        self.done = 0

    def check(self, r: dict) -> list[dict]:
        nt, s, e, strand, chrom = (r.get(k) for k in ("nt_orf_sequence", "Start", "End", "Strand", "Chr"))
        if not (nt and s and e and strand and chrom) or int(e) - int(s) + 1 != len(nt):
            return []
        if self.done >= self.max_checks:
            return []
        self.done += 1
        url = (f"https://rest.ensembl.org/sequence/region/{self.species}/"
               f"{chrom}:{s}..{e}:{1 if strand == '+' else -1}")
        try:
            resp = requests.get(url, headers={**_headers(), "Content-Type": "text/plain"}, timeout=30)
        except requests.RequestException:
            return []
        time.sleep(0.07)  # limite de 15 req/s do Ensembl
        if resp.status_code != 200:
            return [flag("aviso", "genoma_nao_verificado", f"Ensembl {resp.status_code}: {resp.text[:100]}")]
        ref = resp.text.strip().upper()
        if ref == nt:
            return []
        if revcomp(ref) == nt:
            return [flag("erro", "fita_trocada", "Sequência bate com a fita oposta; Strand provavelmente errado")]
        return [flag("erro", "genoma_diverge",
                     "Sequência nas coordenadas (Ensembl, assembly atual) difere do nt extraído; "
                     "confira a versão do genoma e se as coordenadas são 0- ou 1-based")]
