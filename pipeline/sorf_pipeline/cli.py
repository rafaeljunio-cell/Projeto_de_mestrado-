"""Linha de comando do pipeline.

    python -m sorf_pipeline run       --articles articles --out output [--publish]
    python -m sorf_pipeline qc        --csv public/data/sorfs.csv --out output/qc_banco
    python -m sorf_pipeline evaluate  --pred output/sorfs.csv --gold gold/curadoria_manual.csv --out output/avaliacao
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

from . import export, validate
from .extract import extract_article, extract_paper, map_table, paper_summary
from .ingest import list_articles, load_article
from .llm import make_llm, pick_provider
from .normalize import Vocab, normalize_record
from .schema import NA, OUTPUT_COLUMNS
from .validate import QuoteChecker, check_paper, check_quotes, check_record, status

REPO = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------
def process_article(folder: Path, llm, llm2, vocab: Vocab, args, unmapped: set) -> dict:
    art = load_article(folder)
    print(f"[{art.artigo}] {len(art.pages)} páginas, {len(art.tables)} tabelas, "
          f"{len(art.supp_text)} textos suplementares | principal: {art.main_file}"
          + (f" | ignorados (sem texto): {', '.join(art.skipped)}" if art.skipped else ""), flush=True)
    ext = extract_article(art, llm, max_chars=args.max_chars)
    paper = ext.paper.paper

    corpus = art.full_text + "\n" + "\n".join(art.supp_text.values())
    qc_check = QuoteChecker(corpus)
    paper_dict = {"DOI": art.meta.get("DOI") or paper.DOI,
                  "original_genome_version": art.meta.get("genome_version") or paper.original_genome_version}
    pflags = check_paper(paper_dict) + check_quotes([e.model_dump() for e in paper.evidence], qc_check)
    conferencia: list[dict] = []
    if llm2 is not None:
        from .revisao import review_article
        print(f"  conferente ({llm2.provider} / {llm2.model}) revisando as decisões da IA...", flush=True)
        conferencia, rflags = review_article(art, ext, llm2)
        pflags += rflags

    online = None
    if args.online:
        from .online import EnsemblChecker, check_doi
        if paper_dict["DOI"]:
            pflags += check_doi(paper_dict["DOI"], art.meta.get("paper_title") or paper.paper_title)
        if art.meta.get("ensembl_species"):
            online = EnsemblChecker(art.meta["ensembl_species"], max_checks=args.max_genome_checks)

    ncbi_info: dict = {}
    ncbi_genome = None
    if getattr(args, "ncbi", False):
        from . import ncbi
        print("  conferindo no NCBI (Taxonomy, PubMed, acessos)...", flush=True)
        species = art.meta.get("species") or paper.species
        accs = [a.strip() for a in (paper.data_source or "").split(";") if a.strip()]
        ncbi_info, nflags = ncbi.check_article(
            {"DOI": paper_dict["DOI"], "paper_title": art.meta.get("paper_title") or paper.paper_title},
            species, accs)
        pflags += nflags
        if not paper.paper_citation and ncbi_info.get("citacao_pubmed"):
            paper.paper_citation = ncbi_info["citacao_pubmed"]  # campos do PubMed, sem IA
        if art.meta.get("assembly_ncbi"):
            try:
                ncbi_genome = ncbi.NcbiGenomeChecker(art.meta["assembly_ncbi"], max_checks=args.ncbi_max_seqs or 50)
            except Exception as exc:
                pflags.append(validate.flag("aviso", "ncbi_indisponivel", f"Montagem: {str(exc)[:120]}"))

    recs = export.merge_records(ext.records)
    from .annotation import annotate, load_transcripts
    tx = load_transcripts(art.tables)
    if tx is not None:
        n_ok, n_amb = annotate(recs, tx)
        ext.warnings.append(f"anotação GTF: Chr atribuído a {n_ok} ORFs; {n_amb} ambíguas (vários cromossomos)")
    recs = [export.apply_paper_defaults(r, paper, art.artigo, art.meta) for r in recs]
    recs = [normalize_record(r, vocab, unmapped) for r in recs]
    if art.meta.get("orf_type"):  # tipo fixo declarado no meta.yaml (ex.: artigo só de miPEPs)
        for r in recs:
            r["orf_type"] = r.get("orf_type") or art.meta["orf_type"]
    recs = export.finalize(recs, art.artigo)

    qc_rows = []
    for r in recs:
        fl = check_record(r, max_aa=args.max_aa)
        fl += check_quotes(r.get("_evidence", []), qc_check)
        if online is not None:
            fl += online.check(r)
        if ncbi_genome is not None:
            fl += ncbi_genome.check(r)
        qc_rows.append({
            "chave": r["chave"], "artigo": art.artigo, "status": status(fl),
            "nivel_evidencia": r.get("_nivel_evidencia") or NA,
            "fonte": r.get("_source", NA),
            "flags": ";".join(f["codigo"] for f in fl) or NA,
            "mensagens": " | ".join(f["mensagem"] for f in fl) or NA,
        })

    out_dir = Path(args.out) / art.artigo
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "extracao.json").write_text(json.dumps({
        "artigo": art.artigo, "meta": art.meta, "paper": ext.paper.model_dump(mode="json"),
        "mapeamentos": {k: v.model_dump(mode="json") for k, v in ext.mappings.items()},
        "avisos_extracao": ext.warnings, "flags_artigo": pflags,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    article_row = {
        "artigo": art.artigo,
        "paper_title": art.meta.get("paper_title") or paper.paper_title or NA,
        "paper_citation": paper.paper_citation or NA,
        "DOI": paper_dict["DOI"] or NA,
        "species": art.meta.get("species") or paper.species or NA,
        "genome_version": paper_dict["original_genome_version"] or NA,
        "n_orfs": len(recs),
        "pmid": ncbi_info.get("pmid", NA),
        "taxid": ncbi_info.get("taxid", NA),
        "reino": ncbi_info.get("reino", NA),
        "linhagem": ncbi_info.get("linhagem", NA),
    }
    return {"artigo": art.artigo, "article": article_row, "records": recs, "qc": qc_rows, "paper_flags": pflags,
            "conferencia": conferencia,
            "warnings": ext.warnings, "n_tables": len(art.tables),
            "n_orf_tables": sum(m.contains_orfs for m in ext.mappings.values())}


def write_report(results, out: Path, usage: dict, model: str):
    lines = ["# Relatório da extração", "", f"Modelo: `{model}`  ",
             f"Chamadas à API: {usage['calls']} (cache: {usage['cached']}), "
             f"tokens de entrada: {usage['input_tokens']:,}, saída: {usage['output_tokens']:,}", ""]
    lines += ["| artigo | ORFs | ok | aviso | erro | tabelas com ORFs |", "|---|---|---|---|---|---|"]
    for res in results:
        c = Counter(q["status"] for q in res["qc"])
        lines.append(f"| {res['artigo']} | {len(res['records'])} | {c['ok']} | {c['aviso']} | "
                     f"{c['erro']} | {res['n_orf_tables']}/{res['n_tables']} |")
    for res in results:
        lines += ["", f"## {res['artigo']}"]
        if res.get("conferencia"):
            from .revisao import summarize
            lines.append(summarize(res["conferencia"]) + " Detalhes em conferencia.csv.")
        if res["paper_flags"]:
            lines.append("**Alertas do artigo:**")
            lines += [f"- [{f['gravidade']}] {f['codigo']}: {f['mensagem']}" for f in res["paper_flags"]]
        codes = Counter(c for q in res["qc"] for c in q["flags"].split(";") if c != NA)
        if codes:
            lines.append("**Flags mais comuns nas ORFs:** " +
                         ", ".join(f"{k} ({v})" for k, v in codes.most_common(8)))
        if res["warnings"]:
            lines.append("**Avisos da extração:**")
            lines += [f"- {w}" for w in res["warnings"][:20]]
    (out / "relatorio.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


CONFIG_KEYS = {  # chave do config.yaml -> argumento
    "pasta_artigos": "articles", "pasta_resultados": "out", "provedor": "provider", "modelo": "model",
    "contexto": "num_ctx", "publicar_no_site": "publish", "conferir_online": "online", "artigos": "only",
    "tabela_genetica": "genetic_code", "conferente_provedor": "crosscheck_provider",
    "conferente_modelo": "crosscheck_model",
    "conferir_ncbi": "ncbi", "ncbi_email": "ncbi_email", "ncbi_api_key": "ncbi_api_key",
    "ncbi_max_sequencias": "ncbi_max_seqs",
}


def apply_config(args) -> None:
    """Valores do config.yaml entram onde a linha de comando não disse nada."""
    path = Path(args.config) if args.config else Path(__file__).resolve().parents[1] / "config.yaml"
    if not path.exists():
        if args.config:
            sys.exit(f"Arquivo de configuração não encontrado: {path}")
        return
    import yaml
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    print(f"Configuração: {path}")
    for key, attr in CONFIG_KEYS.items():
        val = cfg.get(key)
        if val in (None, "") or getattr(args, attr) not in (None, False):
            continue
        setattr(args, attr, val)


def cmd_run(args):
    apply_config(args)
    args.articles = args.articles or str(REPO / "articles")
    if not Path(args.articles).is_dir():
        sys.exit(f"Pasta de artigos não encontrada: {args.articles}\n"
                 "Confira 'pasta_artigos' no config.yaml e se o Google Drive para computador está aberto.")
    args.out = args.out or str(Path(args.articles) / "_resultados")
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    if args.ncbi and not args.ncbi_email:
        print("AVISO: conferências no NCBI desligadas porque 'ncbi_email' está vazio no config.yaml.")
        args.ncbi = False
    if args.ncbi:
        from . import ncbi
        try:
            ncbi.configure(args.ncbi_email, args.ncbi_api_key)
        except Exception as exc:
            sys.exit(f"\nNCBI: {exc}")
    from .bio import HAS_BIOPYTHON, set_genetic_code
    set_genetic_code(args.genetic_code or 1)
    print(f"Código genético: tabela {args.genetic_code or 1} do NCBI"
          + ("" if HAS_BIOPYTHON else " (Biopython ausente: rode pip install -r requirements.txt)"))
    folders = list_articles(Path(args.articles))
    if args.only:
        wanted = set(args.only.split(","))
        folders = [f for f in folders if f.name in wanted]
    if not folders:
        print(f"Nenhum artigo em {args.articles}; nada a fazer.")
        return
    cache = Path(args.cache or out / ".cache")
    kw = {"num_ctx": int(args.num_ctx)} if args.num_ctx else {}
    llm = make_llm(args.provider, args.model, cache, **(kw if pick_provider(args.provider) == "ollama" else {}))
    if hasattr(llm, "check_ready"):
        try:
            llm.check_ready()
        except RuntimeError as exc:
            sys.exit(f"\n{exc}")
    llm2 = None
    if args.crosscheck_provider and str(args.crosscheck_provider).lower() not in ("nenhum", "none", "nao", "não"):
        kw2 = {"num_ctx": int(args.num_ctx)} if args.num_ctx and args.crosscheck_provider == "ollama" else {}
        llm2 = make_llm(args.crosscheck_provider, args.crosscheck_model, cache, **kw2)
        if hasattr(llm2, "check_ready"):
            try:
                llm2.check_ready()
            except RuntimeError as exc:
                sys.exit(f"\nConferente: {exc}")
    print(f"IA: {llm.provider} / {llm.model}" + (f" | conferência: {llm2.provider} / {llm2.model}" if llm2 else ""))
    vocab = Vocab.load()

    unmapped: set[str] = set()
    results = []
    for f in folders:
        try:
            results.append(process_article(f, llm, llm2, vocab, args, unmapped))
        except Exception as exc:
            print(f"[{f.name}] FALHOU: {exc}", file=sys.stderr)
            if args.strict:
                raise

    recs = [r for res in results for r in res["records"]]
    df = export.to_frame(recs)
    qc = pd.DataFrame([q for res in results for q in res["qc"]],
                      columns=["chave", "artigo", "status", "nivel_evidencia", "fonte", "flags", "mensagens"])
    arts = pd.DataFrame([res["article"] for res in results], columns=export.ARTICLE_COLUMNS)
    df.to_csv(out / "sorfs.csv", index=False, encoding="utf-8")
    arts.to_csv(out / "artigos.csv", index=False, encoding="utf-8")
    qc.to_csv(out / "qc.csv", index=False, encoding="utf-8")
    review = df.merge(qc[["chave", "status", "flags", "mensagens"]], on="chave")
    review[review["status"] == "erro"].to_csv(out / "revisao.csv", index=False, encoding="utf-8")
    pd.DataFrame(sorted(x.split("\t", 1) for x in unmapped), columns=["campo", "termo_original"]) \
        .to_csv(out / "termos_nao_mapeados.csv", index=False, encoding="utf-8")
    conf = [r for res in results for r in res.get("conferencia", [])]
    if conf:
        pd.DataFrame(conf).to_csv(out / "conferencia.csv", index=False, encoding="utf-8")
    write_report(results, out, llm.usage, f"{llm.provider} / {llm.model}"
                 + (f" | conferente: {llm2.provider} / {llm2.model}" if llm2 else ""))

    if args.publish and len(df):
        site = REPO / "public" / "data"
        merged = export.publish(df, site / "sorfs.csv")
        export.publish(qc, site / "qc.csv", list(qc.columns))
        export.publish(arts, site / "artigos.csv", export.ARTICLE_COLUMNS)
        print(f"Site atualizado: public/data/sorfs.csv com {len(merged)} sORFs no total")
    print(f"Pronto: {len(df)} ORFs em {out}/sorfs.csv | revisão: {(qc['status'] == 'erro').sum()} | "
          f"tokens {llm.usage['input_tokens']:,}+{llm.usage['output_tokens']:,}")
    if len(results) < len(folders):
        sys.exit(1)


def cmd_qc(args):
    """Valida um CSV já existente (sem IA)."""
    df = pd.read_csv(args.csv, dtype=str, keep_default_na=False)
    rows = []
    for rec in df.to_dict("records"):
        r = {k: (None if str(v).strip().upper() in {"", "NA", "NAN"} else str(v).strip())
             for k, v in rec.items()}
        fl = check_record(r, max_aa=args.max_aa)
        rows.append({"chave": rec.get("chave"), "artigo": rec.get("artigo"), "status": status(fl),
                     "flags": ";".join(f["codigo"] for f in fl) or NA,
                     "mensagens": " | ".join(f["mensagem"] for f in fl) or NA})
    qc = pd.DataFrame(rows)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    qc.to_csv(out / "qc.csv", index=False, encoding="utf-8")
    summ = qc.groupby(["artigo", "status"]).size().unstack(fill_value=0)
    codes = Counter(c for f in qc["flags"] for c in f.split(";") if c != NA)
    try:
        table = summ.to_markdown()
    except ImportError:
        table = "```\n" + summ.to_string() + "\n```"
    text = ["# QC de " + str(args.csv), "", table,
            "", "Flags:", *[f"- {k}: {v}" for k, v in codes.most_common()]]
    (out / "relatorio.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    print(summ.to_string()); print(dict(codes.most_common()))


def cmd_evaluate(args):
    from .evaluate import evaluate
    res = evaluate(Path(args.pred), Path(args.gold), Path(args.out))
    print(res["artigos"].to_string(index=False))
    print(res["campos"].head(25).to_string(index=False))


def main(argv=None):
    p = argparse.ArgumentParser(prog="sorf_pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="extrai os artigos da pasta articles/")
    r.add_argument("--config", help="arquivo de configuração (padrão: pipeline/config.yaml)")
    r.add_argument("--articles", help="pasta com uma subpasta por artigo (ex.: a pasta do Google Drive)")
    r.add_argument("--out", help="pasta dos resultados (padrão: _resultados dentro da pasta dos artigos)")
    r.add_argument("--num-ctx", type=int, help="contexto do modelo local (Ollama), em tokens")
    r.add_argument("--only", help="lista de pastas separadas por vírgula (ex.: P5,P6)")
    r.add_argument("--provider", default=os.environ.get("LLM_PROVIDER") or None,
                   help="auto (usa a chave cadastrada), anthropic, gemini ou openai")
    r.add_argument("--model", default=os.environ.get("LLM_MODEL") or None,
                   help="vazio = modelo padrão do provedor")
    r.add_argument("--crosscheck-provider", "--conferente", default=os.environ.get("LLM_CROSSCHECK_PROVIDER") or None,
                   help="conferente independente: ollama, gemini-cli, gemini, anthropic ou nenhum")
    r.add_argument("--crosscheck-model", "--conferente-modelo", default=os.environ.get("LLM_CROSSCHECK_MODEL") or None,
                   help="modelo do conferente (ex.: qwen2.5:7b)")
    r.add_argument("--genetic-code", type=int, help="tabela de código genético do NCBI (padrão 1)")
    r.add_argument("--ncbi", action="store_true", help="conferir espécie, PubMed, acessos e genoma no NCBI")
    r.add_argument("--ncbi-email", help="e-mail de contato exigido pelo NCBI")
    r.add_argument("--ncbi-api-key", help="chave gratuita do NCBI (10 consultas/s em vez de 3)")
    r.add_argument("--ncbi-max-seqs", type=int, default=None, help="máximo de ORFs conferidas no genoma por artigo")
    r.add_argument("--cache")
    r.add_argument("--online", action="store_true", help="confere DOI no Crossref e sequência no Ensembl")
    r.add_argument("--max-genome-checks", type=int, default=200)
    r.add_argument("--max-aa", type=int, default=100)
    r.add_argument("--max-chars", type=int, default=400_000)
    r.add_argument("--publish", action="store_true", help="atualiza os dados do site em public/data (só os artigos rodados)")
    r.add_argument("--strict", action="store_true")
    r.set_defaults(func=cmd_run)

    q = sub.add_parser("qc", help="valida um CSV existente sem usar IA")
    q.add_argument("--csv", required=True)
    q.add_argument("--out", required=True)
    q.add_argument("--max-aa", type=int, default=100)
    q.set_defaults(func=cmd_qc)

    e = sub.add_parser("evaluate", help="compara a saída da IA com um padrão-ouro")
    e.add_argument("--pred", required=True)
    e.add_argument("--gold", required=True)
    e.add_argument("--out", required=True)
    e.set_defaults(func=cmd_evaluate)

    args = p.parse_args(argv)
    args.func(args)
