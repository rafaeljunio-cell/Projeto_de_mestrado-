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
def crosscheck(art, ext, llm2) -> list[dict]:
    """Roda um segundo modelo e aponta onde os dois discordam."""
    flags = []
    px2 = extract_paper(art, llm2)
    a, b = ext.paper.paper, px2.paper
    for fld in ("DOI", "paper_title", "original_genome_version", "species", "data_source"):
        va, vb = (getattr(a, fld) or "").strip().lower(), (getattr(b, fld) or "").strip().lower()
        if va != vb:
            flags.append(validate.flag("aviso", "modelos_divergem",
                                       f"{fld}: '{getattr(a, fld)}' vs '{getattr(b, fld)}'"))
    if sorted(a.evidence_methods) != sorted(b.evidence_methods):
        flags.append(validate.flag("aviso", "modelos_divergem",
                                   f"evidence_methods: {a.evidence_methods} vs {b.evidence_methods}"))
    summary = paper_summary(ext.paper, art)
    for t in art.tables:
        m1 = ext.mappings.get(t.name)
        if m1 is None:
            continue
        m2 = map_table(t, summary, llm2, art.artigo)
        if m1.contains_orfs != m2.contains_orfs or (m1.contains_orfs and m1.column_map != m2.column_map):
            diff = {k: (m1.column_map.get(k), m2.column_map.get(k))
                    for k in set(m1.column_map) | set(m2.column_map)
                    if m1.column_map.get(k) != m2.column_map.get(k)}
            flags.append(validate.flag("aviso", "mapeamento_diverge",
                                       f"{t.name}: contains_orfs {m1.contains_orfs}/{m2.contains_orfs}; {diff}"))
    return flags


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
    if llm2 is not None:
        pflags += crosscheck(art, ext, llm2)

    online = None
    if args.online:
        from .online import EnsemblChecker, check_doi
        if paper_dict["DOI"]:
            pflags += check_doi(paper_dict["DOI"], art.meta.get("paper_title") or paper.paper_title)
        if art.meta.get("ensembl_species"):
            online = EnsemblChecker(art.meta["ensembl_species"], max_checks=args.max_genome_checks)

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
    }
    return {"artigo": art.artigo, "article": article_row, "records": recs, "qc": qc_rows, "paper_flags": pflags,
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
    llm2 = make_llm(args.crosscheck_provider or llm.provider, args.crosscheck_model, cache) \
        if (args.crosscheck_model or args.crosscheck_provider) else None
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
    write_report(results, out, llm.usage, f"{llm.provider} / {llm.model}")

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
    r.add_argument("--crosscheck-model", default=os.environ.get("LLM_CROSSCHECK_MODEL") or None,
                   help="segundo modelo para conferir o primeiro")
    r.add_argument("--crosscheck-provider", default=os.environ.get("LLM_CROSSCHECK_PROVIDER") or None)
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
