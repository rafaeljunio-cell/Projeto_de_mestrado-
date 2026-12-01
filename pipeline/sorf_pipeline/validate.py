"""Validação automática: é aqui que se descobre se a extração está certa.

Cada registro recebe uma lista de flags (código, gravidade, mensagem).
  erro  -> o dado está inconsistente; o registro vai para a fila de revisão.
  aviso -> vale olhar, mas pode estar certo (ex.: ORF com splicing).
"""

from __future__ import annotations

import re
import unicodedata

from .bio import AA_CHARS, NEAR_COGNATE_STARTS, NT_CHARS, stop_codons, translate

DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")


def flag(sev: str, code: str, msg: str) -> dict:
    return {"gravidade": sev, "codigo": code, "mensagem": msg}


def check_record(r: dict, max_aa: int = 100) -> list[dict]:
    f: list[dict] = []
    aa = r.get("aa_orf_sequence") or ""
    nt = r.get("nt_orf_sequence") or ""

    if not (aa or nt or (r.get("Start") and r.get("End"))):
        f.append(flag("erro", "sem_identificacao", "Registro sem sequência e sem coordenadas"))

    if aa and not set(aa) <= AA_CHARS:
        f.append(flag("erro", "aa_invalido", f"Caracteres inválidos na proteína: {sorted(set(aa) - AA_CHARS)}"))
    if nt and not set(nt) <= NT_CHARS:
        f.append(flag("erro", "nt_invalido", f"Caracteres inválidos no DNA: {sorted(set(nt) - NT_CHARS)}"))

    if nt and set(nt) <= NT_CHARS:
        STOPS = stop_codons()
        tr = translate(nt)
        if aa and tr != aa:
            f.append(flag("erro", "traducao_diverge",
                          f"Tradução do nt ({tr[:25]}…, {len(tr)} aa) não bate com aa ({aa[:25]}…, {len(aa)} aa)"))
        body = nt[:-3] if nt[-3:] in STOPS else nt
        if len(body) % 3:
            f.append(flag("aviso", "nt_nao_multiplo_de_3", f"Tamanho do nt ({len(nt)}) não é múltiplo de 3"))
        if nt[-3:] not in STOPS:
            f.append(flag("aviso", "nt_sem_stop", "Sequência nt não termina em códon de parada"))
        if nt[:3] not in NEAR_COGNATE_STARTS:
            f.append(flag("aviso", "inicio_atipico", f"Códon inicial {nt[:3]} não é AUG nem near-cognate"))
        sc = r.get("start_codon")
        if sc and sc != nt[:3]:
            f.append(flag("erro", "start_codon_diverge", f"start_codon={sc} mas a sequência começa com {nt[:3]}"))

    L = r.get("aa_orf_length")
    if L and aa and int(L) != len(aa):
        f.append(flag("erro", "tamanho_aa_diverge", f"aa_orf_length={L} mas a sequência tem {len(aa)} aa"))
    n_aa = len(aa) if aa else (int(L) if L else None)
    if n_aa and n_aa > max_aa:
        f.append(flag("aviso", "acima_de_small_orf", f"{n_aa} aa (> {max_aa}); confira se é sORF"))
    if aa and not nt and not aa.startswith("M"):
        f.append(flag("aviso", "aa_sem_met", "Proteína não começa com M (pode ser início near-cognate)"))

    s, e = r.get("Start"), r.get("End")
    if (s or e) and not (s and e):
        f.append(flag("erro", "coordenada_incompleta", "Start ou End faltando"))
    if s and e:
        if not r.get("Chr"):
            f.append(flag("aviso", "sem_cromossomo", "Coordenadas sem cromossomo no material do artigo"))
        if not r.get("Strand"):
            f.append(flag("aviso", "sem_fita", "Coordenadas sem fita (+/-)"))
        span = int(e) - int(s) + 1
        if nt and span != len(nt):
            f.append(flag("aviso", "span_diverge",
                          f"End-Start+1={span} ≠ {len(nt)} nt (normal se a ORF tem íntron)"))
        elif not nt and n_aa and span < 3 * n_aa:
            f.append(flag("erro", "span_curto", f"Intervalo de {span} nt é curto demais para {n_aa} aa"))
    return f


def check_paper(p: dict) -> list[dict]:
    f = []
    doi = p.get("DOI")
    if not doi:
        f.append(flag("aviso", "sem_doi", "Artigo sem DOI"))
    elif not DOI_RE.match(doi):
        f.append(flag("erro", "doi_invalido", f"DOI com formato inválido: {doi}"))
    if not p.get("original_genome_version"):
        f.append(flag("aviso", "sem_versao_genoma", "Versão do genoma não encontrada; coordenadas ficam ambíguas"))
    return f


# --------------------------------------------------------------------------
# Checagem dos trechos de evidência: o trecho citado existe mesmo no artigo?
# --------------------------------------------------------------------------

def _squash(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("-\n", "")
    return re.sub(r"[^a-z0-9]", "", s.lower())


class QuoteChecker:
    def __init__(self, corpus: str):
        self.corpus = _squash(corpus)

    def found(self, quote: str) -> bool:
        q = _squash(quote or "")
        if len(q) < 4:
            return False
        if q in self.corpus:
            return True
        # trecho cortado por quebra de página/tabela: aceita se começo e fim existem
        k = min(40, len(q) // 2)
        return q[:k] in self.corpus and q[-k:] in self.corpus


def check_quotes(evidence: list[dict], checker: QuoteChecker) -> list[dict]:
    f = []
    for ev in evidence:
        if not checker.found(ev.get("quote", "")):
            f.append(flag("aviso", "trecho_nao_encontrado",
                          f"Trecho citado para '{ev.get('field')}' não foi achado no artigo: "
                          f"\"{str(ev.get('quote', ''))[:120]}\""))
    return f


def status(flags: list[dict]) -> str:
    if any(x["gravidade"] == "erro" for x in flags):
        return "erro"
    if any(x["gravidade"] == "aviso" for x in flags):
        return "aviso"
    return "ok"
