"""Testes offline (sem API): um artigo sintético com tabela suplementar em xlsx."""

from argparse import Namespace
from pathlib import Path

import pandas as pd
import pytest

from sorf_pipeline import export
from sorf_pipeline.bio import translate
from sorf_pipeline.cli import process_article
from sorf_pipeline.extract import apply_mapping, parse_coord_string
from sorf_pipeline.ingest import Table
from sorf_pipeline.llm import FakeLLM, inline_refs
from sorf_pipeline.normalize import Vocab, normalize_record
from sorf_pipeline.schema import OUTPUT_COLUMNS, TableMapping, PaperExtraction
from sorf_pipeline.validate import QuoteChecker, check_record

NT_OK = "ATGGCTTCAAAGTGA"          # M A S K *
NT_CTG = "CTGAAACCCTAG"            # near-cognate -> M K P


def test_translate():
    assert translate(NT_OK) == "MASK"
    assert translate(NT_CTG) == "MKP"


def test_genetic_code_tables():
    from sorf_pipeline import bio
    if not bio.HAS_BIOPYTHON:
        pytest.skip("Biopython não instalado neste ambiente")
    # TGA é parada no código padrão e triptofano no mitocondrial de fungos (tabela 4)
    assert bio.translate("ATGTGAAAATAA", table_id=1) == "M"
    assert bio.translate("ATGTGAAAATAA", table_id=4) == "MWK"
    assert "TGA" not in bio.stop_codons(4)
    assert bio.revcomp("ATGC") == "GCAT"


@pytest.mark.parametrize("s,exp", [
    ("Chr1:1000-1200(+)", ("1", "1000", "1200", "+")),
    ("chr5:1,000..1,200:-", ("5", "1000", "1200", "-")),
    ("3_500_700_+", ("3", "500", "700", "+")),
    ("Chr2 100-200", ("2", "100", "200", None)),
])
def test_parse_coord(s, exp):
    d = parse_coord_string(s)
    chr_ = d["Chr"].lower().removeprefix("chr")
    assert (chr_, d["Start"], d["End"], d.get("Strand")) == exp


def test_vocab():
    v = Vocab.load()
    assert v.map_orf_type("upstream ORF") == "uORF"
    assert v.map_orf_type("5'UTR") == "uORF"
    assert v.map_orf_type("pri-miR165a ORF") == "pri-miRNA-ORF"
    assert v.map_orf_type("intergenic_lncRNA") == "lncRNA-ORF"
    assert v.map_orf_type("xyz") is None
    ev, level = v.map_evidence("Ribo-seq (RiboTaper) + LC-MS/MS")
    assert ev == "Ribo-seq; MS" and level == 2


def test_validation_catches_bad_translation():
    v = Vocab.load()
    r = normalize_record({"nt_orf_sequence": NT_OK, "aa_orf_sequence": "MAXK"}, v, set())
    assert "traducao_diverge" in [f["codigo"] for f in check_record(r)]
    r = normalize_record({"nt_orf_sequence": NT_OK, "aa_orf_sequence": "MASK",
                          "Chr": "chr1", "Start": "100", "End": "114", "Strand": "+"}, v, set())
    assert check_record(r) == []
    assert r["Chr"] == "1" and r["aa_orf_length"] == "4" and r["start_codon"] == "ATG"


def test_quote_checker():
    qc = QuoteChecker("We identified 1,234 sORFs using Ribo-\nseq in Arabidopsis roots (TAIR10).")
    assert qc.found("identified 1,234 sORFs using Ribo-seq")
    assert not qc.found("we used mass spectrometry in leaves")


def test_inline_refs_has_no_refs():
    s = str(inline_refs(PaperExtraction.model_json_schema()))
    assert "$ref" not in s


def test_apply_mapping_header_offset_and_missing_column():
    raw = pd.DataFrame([
        ["Supplementary Table S1. uORFs identified", None, None],
        ["ORF ID", "Location", "Peptide"],
        ["u1", "Chr1:100-114(+)", "MASK"],
        ["u2", "Chr2:200-211(-)", "MKP"],
    ])
    mp = TableMapping(contains_orfs=True, header_row=1,
                      column_map={"original_orf_id": "orf id", "coord_string": "Location",
                                  "aa_orf_sequence": "Peptide", "gene_id": "Gene"},
                      constants={"original_orf_type": "uORF"})
    recs, warns = apply_mapping(Table("t.xlsx::S1", raw), mp)
    assert len(recs) == 2
    assert recs[0]["Chr"] == "1" and recs[1]["Strand"] == "-"
    assert recs[0]["original_orf_type"] == "uORF"
    assert any("Gene" in w for w in warns)


# ---------------------------------------------------------------- ponta a ponta
PAPER_TEXT = """Title: A miPEP regulates root growth in Arabidopsis thaliana

We identified upstream ORFs using ribosome profiling (Ribo-seq) of roots.
Coordinates refer to the TAIR10 assembly. Data are available at GEO GSE000001.

miPEP165a (MKTLLRVAS), encoded by pri-miR165a, was detected by LC-MS/MS and synthetic peptide
treatment increased root length.
"""

NT_A = "ATGGCTTCAAAGACTCTGTAA"    # M A S K T L *
NT_B = "CTGAAACCCGAGTGGTAG"       # near-cognate -> M K P E W


@pytest.fixture
def article(tmp_path: Path) -> Path:
    a = tmp_path / "articles" / "P9"
    (a / "supplementary").mkdir(parents=True)
    (a / "paper.txt").write_text(PAPER_TEXT)
    (a / "meta.yaml").write_text("artigo: P9\nDOI: 10.1234/teste.2026\nspecies: Arabidopsis thaliana\n")
    df = pd.DataFrame([
        ["Table S1 Translated uORFs", None, None, None],
        ["ID", "Position", "nt", "aa"],
        ["u1", "Chr1:100-120(+)", NT_A, "MASKTL"],
        ["u2", "Chr3:500-517(-)", NT_B, "MKPEW"],
        ["u3", "Chr4:900-920(+)", NT_A, "MAAKTL"],       # erro proposital
    ])
    with pd.ExcelWriter(a / "supplementary" / "S1.xlsx") as w:
        df.to_excel(w, sheet_name="uORFs", header=False, index=False)
        pd.DataFrame([["GO term", "p"], ["GO:1", "0.01"]]).to_excel(w, sheet_name="GO", header=False, index=False)
    return a


def lit(resposta, trecho=None):
    return {"resposta": resposta, "trecho": trecho}


def fake_llm(tmp_path):
    t = "tabela:P9:S1.xlsx::uORFs"
    responses = {
        "campo:P9:paper_title": lit("A miPEP regulates root growth in Arabidopsis thaliana"),
        "campo:P9:paper_citation": lit(None),
        "campo:P9:original_genome_version": lit("TAIR10", "Coordinates refer to the TAIR10 assembly."),
        "campo:P9:original_evidence": lit("ribosome profiling (Ribo-seq)",
                                          "We identified upstream ORFs using ribosome profiling (Ribo-seq) of roots."),
        "campo:P9:tissue_or_cell": lit("leaves and flowers"),             # inventado: tem de ser descartado
        "orfs:P9:nomes": {"respostas": ["miPEP165a", "miPEP999"]},       # o segundo não existe no texto
        "orf:P9:miPEP165a:associated_mirna": lit("pri-miR165a"),
        "orf:P9:miPEP165a:original_evidence": lit("LC-MS/MS and synthetic peptide"),
        "orf:P9:miPEP165a:functional_information": lit("increased root length"),
        "orf:P9:miPEP165a:tissue_or_cell": lit(None),
        f"{t}:tem_orfs": {"escolha": "SIM"},
        "tabela:P9:S1.xlsx::GO:tem_orfs": {"escolha": "NAO"},
        f"{t}:coluna:original_orf_id": {"escolha": "ID"},
        f"{t}:coluna:coord_string": {"escolha": "Position"},
        f"{t}:coluna:nt_orf_sequence": {"escolha": "nt"},
        f"{t}:coluna:aa_orf_sequence": {"escolha": "aa"},
        f"{t}:coluna:aa_orf_length": {"escolha": "nt"},                  # errado: o conteúdo não é número
        f"{t}:coluna:": {"escolha": "NENHUMA"},
    }
    return FakeLLM(responses, cache_dir=tmp_path / "cache")


def test_end_to_end(article, tmp_path):
    args = Namespace(max_chars=100000, online=False, max_aa=100, max_genome_checks=0, out=str(tmp_path / "out"))
    llm = fake_llm(tmp_path)
    res = process_article(article, llm, None, Vocab.load(), args, set())
    df = export.to_frame(res["records"])
    assert list(df.columns) == OUTPUT_COLUMNS
    assert len(df) == 4                                   # 3 da tabela + 1 do texto
    u1 = df[df["original_orf_id"] == "u1"].iloc[0]
    assert u1["chave"] == "P9_1_100_120_+"
    assert u1["orf_type"] == "uORF" and u1["evidence"] == "Ribo-seq"
    assert u1["DOI"] == "10.1234/teste.2026" and u1["original_genome_version"] == "TAIR10"
    assert u1["data_source"] == "GSE000001"              # por expressão regular, sem IA
    assert u1["tissue_or_cell"] == "NA"                  # resposta inventada foi descartada
    assert any("tissue_or_cell: resposta descartada" in w for w in res["warnings"])
    assert any("recusada para aa_orf_length" in w for w in res["warnings"])
    mip = df[df["original_orf_name"] == "miPEP165a"].iloc[0]
    assert mip["aa_orf_sequence"] == "MKTLLRVAS"
    assert mip["orf_type"] == "pri-miRNA-ORF"
    assert mip["evidence"] == "MS; Functional assay"     # evidência própria, não a do artigo
    assert "miPEP999" not in set(df["original_orf_name"])

    qc = {q["chave"]: q for q in res["qc"]}
    assert qc["P9_4_900_920_+"]["status"] == "erro"
    assert "traducao_diverge" in qc["P9_4_900_920_+"]["flags"]
    assert qc["P9_1_100_120_+"]["status"] == "ok"
    assert (Path(args.out) / "P9" / "extracao.json").exists()

    # segunda rodada sai do cache, sem chamar a "API"
    n = len(llm.calls)
    process_article(article, llm, None, Vocab.load(), args, set())
    assert len(llm.calls) == n


def test_column_questions_are_restricted_to_existing_headers():
    from sorf_pipeline.consulta import find_header_row
    raw = pd.DataFrame([["Table S2. sORFs", None, None], [None, None, None],
                        ["sORF", "start", "Peptide"], ["a", "10", "MASKTL"]])
    assert find_header_row(raw.dropna(how="all").reset_index(drop=True)) == 1
    seen = {}

    class Spy(FakeLLM):
        def _call(self, task, system, user, schema):
            seen[task] = schema
            return super()._call(task, system, user, schema)

    from sorf_pipeline.consulta import map_table_by_columns
    llm = Spy({"tabela:X:t:tem_orfs": {"escolha": "SIM"}, "tabela:X:t:coluna:": {"escolha": "NENHUMA"}})
    map_table_by_columns(Table("t", raw.dropna(how="all").reset_index(drop=True)), llm, "X")
    enum = seen["tabela:X:t:coluna:Start"]["properties"]["escolha"]["enum"]
    assert enum == ["sORF", "start", "Peptide", "NENHUMA"]


def test_ollama_payload(monkeypatch, tmp_path):
    from sorf_pipeline import llm as L
    sent = {}

    class Resp:
        status_code = 200
        def json(self):
            return {"message": {"content": '{"escolha": "SIM"}'}, "prompt_eval_count": 50, "eval_count": 3}

    def fake_post(url, json, timeout):
        sent.update(url=url, payload=json)
        return Resp()

    monkeypatch.setattr(L.requests, "post", fake_post)
    m = L.OllamaLLM("llama3.1:8b", cache_dir=tmp_path, num_ctx=16384)
    schema = {"type": "object", "properties": {"escolha": {"type": "string", "enum": ["SIM", "NAO"]}}}
    from sorf_pipeline.consulta import Choice
    assert m.structured("t", "s", "u", Choice, schema=schema).escolha == "SIM"
    assert sent["url"] == "http://localhost:11434/api/chat"
    assert sent["payload"]["format"] == schema and sent["payload"]["options"]["num_ctx"] == 16384
    assert sent["payload"]["stream"] is False


def test_config_fills_only_missing_args(tmp_path):
    from sorf_pipeline.cli import apply_config
    cfg = tmp_path / "c.yaml"
    cfg.write_text('pasta_artigos: "/drive/artigos"\nmodelo: llama3.1:8b\ncontexto: 8192\npublicar_no_site: true\n')
    args = Namespace(config=str(cfg), articles=None, out=None, provider=None, model="outro",
                     num_ctx=None, publish=False, online=False, only=None)
    apply_config(args)
    assert args.articles == "/drive/artigos" and args.model == "outro"
    assert args.num_ctx == 8192 and args.publish is True


def test_ms_support_column_is_per_row():
    raw = pd.DataFrame([["ID", "aa", "# unique peptides"], ["a", "MASK", "2"], ["b", "MKP", "0"]])
    mp = TableMapping(contains_orfs=True, column_map={"original_orf_id": "ID", "aa_orf_sequence": "aa",
                                                      "ms_support": "# unique peptides"},
                      constants={"original_evidence": "Ribo-seq"})
    recs, _ = apply_mapping(Table("t", raw), mp)
    v = Vocab.load()
    evs = [normalize_record(r, v, set())["evidence"] for r in recs]
    assert evs == ["Ribo-seq; MS", "Ribo-seq"]


def test_publish_articles_table(tmp_path):
    target = tmp_path / "artigos.csv"
    a = pd.DataFrame([{"artigo": "P1", "species": "Zea mays", "n_orfs": 3}])
    out = export.publish(a, target, export.ARTICLE_COLUMNS)
    assert list(out.columns) == export.ARTICLE_COLUMNS and out.iloc[0]["DOI"] == "NA"


def test_publish_replaces_only_processed_articles(tmp_path):
    target = tmp_path / "ia.csv"
    old = pd.DataFrame([{c: "NA" for c in OUTPUT_COLUMNS} | {"artigo": a, "chave": a} for a in ("P1", "P9")])
    old.to_csv(target, index=False)
    new = pd.DataFrame([{c: "NA" for c in OUTPUT_COLUMNS} | {"artigo": "P9", "chave": "novo"}])
    out = export.publish(new, target)
    assert sorted(out["chave"]) == ["P1", "novo"]


def test_anthropic_payload_and_parse(monkeypatch, tmp_path):
    from sorf_pipeline import llm as L

    sent = {}

    class Resp:
        status_code = 200
        headers = {}
        def json(self):
            return {"content": [{"type": "tool_use", "name": "salvar_resultado",
                                 "input": {"contains_orfs": False}}],
                    "usage": {"input_tokens": 10, "output_tokens": 5}}

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, payload=json)
        return Resp()

    monkeypatch.setattr(L.requests, "post", fake_post)
    m = L.AnthropicLLM("claude-sonnet-5-5", api_key="k", cache_dir=tmp_path)
    out = m.structured("table:x", "sys", "user", TableMapping)
    assert out.contains_orfs is False
    assert sent["payload"]["tool_choice"] == {"type": "tool", "name": "salvar_resultado"}
    assert "$ref" not in str(sent["payload"]["tools"][0]["input_schema"])
    assert m.usage["input_tokens"] == 10


def test_auto_provider_prefers_anthropic_then_gemini(monkeypatch):
    from sorf_pipeline.llm import pick_provider, make_llm
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "LLM_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert pick_provider("auto") == "ollama"            # sem chave: modelo local
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert pick_provider("auto") == "gemini"
    assert make_llm("auto", None, None).model == "gemini-3.8-flash"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    assert pick_provider(None) == "anthropic"
    assert pick_provider("gemini") == "gemini"


def test_gemini_payload_and_parse(monkeypatch, tmp_path):
    from sorf_pipeline import llm as L
    sent = {}

    class Resp:
        status_code = 200
        headers = {}
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '```json\n{"contains_orfs": true, "header_row": 2}\n```'}]}}],
                    "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3}}

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, payload=json)
        return Resp()

    monkeypatch.setattr(L.requests, "post", fake_post)
    m = L.GeminiLLM("gemini-2.5-flash", api_key="k", cache_dir=tmp_path)
    out = m.structured("table:x", "sys", "user", TableMapping)
    assert out.contains_orfs and out.header_row == 2
    assert sent["url"].endswith("models/gemini-2.5-flash:generateContent")
    assert sent["headers"]["x-goog-api-key"] == "k"
    assert sent["payload"]["generationConfig"]["responseMimeType"] == "application/json"
    assert m.usage["input_tokens"] == 7


def test_strand_from_directional_coordinates():
    raw = pd.DataFrame([["sORF", "start", "end", "sequence"],
                        ["100_50_10", "100", "50", "MASK"], ["10_60_9", "10", "60", "MKP"]])
    mp = TableMapping(contains_orfs=True, column_map={"original_orf_id": "sORF", "Start": "start",
                                                      "End": "end", "aa_orf_sequence": "sequence"})
    recs, warns = apply_mapping(Table("t", raw), mp)
    assert [r["Strand"] for r in recs] == ["-", "+"]
    r = normalize_record(recs[0], Vocab.load(), set())
    assert (r["Start"], r["End"], r["Strand"]) == ("50", "100", "-")


def test_main_document_is_largest_pdf_and_loose_files_are_supplementary(tmp_path):
    from sorf_pipeline.ingest import load_article
    a = tmp_path / "P7"; a.mkdir()
    (a / "Table 1.txt").write_text("tabela pequena")
    (a / "zz_artigo.md").write_text("texto do artigo " * 50)
    pd.DataFrame([["ID", "aa"], ["x", "MASK"]]).to_csv(a / "Data_Sheet_1.csv", index=False, header=False)
    (a / "Image 1.JPEG").write_bytes(b"\xff\xd8")
    art = load_article(a)
    assert art.main_file == "zz_artigo.md"
    assert [t.name for t in art.tables] == ["Data_Sheet_1.csv"]
    assert "Table 1.txt" in art.supp_text and art.skipped == ["Image 1.JPEG"]


def test_gtf_assigns_chromosome_only_when_unambiguous():
    from sorf_pipeline.annotation import annotate, is_gtf, load_transcripts
    rows = []
    for chr_, s, e, st, tid in [("1", 100, 500, "+", "T1"), ("1", 50, 900, "+", "T2"),
                                ("2", 1000, 2000, "-", "T3"), ("3", 1000, 2000, "-", "T4")]:
        rows.append([chr_, "StringTie", "transcript", s, e, 1000, st, ".",
                     f'gene_id "G{tid}"; transcript_id "{tid}"; ref_gene_id "Zm{tid}";'])
    rows += [rows[0][:2] + ["exon"] + rows[0][3:]] * 8
    t = Table("gtf", pd.DataFrame(rows).astype(str))
    assert is_gtf(t)
    recs = [{"Start": "200", "End": "300", "Strand": "+"}, {"Start": "1200", "End": "1300", "Strand": "-"}]
    ok, amb = annotate(recs, load_transcripts([t]))
    assert (ok, amb) == (1, 1)
    assert recs[0]["Chr"] == "1" and recs[0]["transcript_id"] == "T1" and recs[0]["all_transcripts"] == "T1;T2"
    assert recs[0]["gene_id"] == "ZmT1" and "Chr" not in recs[1]


def test_retry_on_timeout(monkeypatch):
    from sorf_pipeline import llm as L
    calls = {"n": 0}

    class Resp:
        status_code = 200
        headers = {}
        def json(self):
            return {"ok": True}

    def flaky(url, headers, json, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            raise L.requests.exceptions.ReadTimeout("lento")
        return Resp()

    monkeypatch.setattr(L.requests, "post", flaky)
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    assert L._post_with_retry("u", {}, {}) == {"ok": True} and calls["n"] == 2


def test_reviewer_flags_disagreement(article, tmp_path):
    args = Namespace(max_chars=100000, online=False, max_aa=100, max_genome_checks=0, out=str(tmp_path / "out"))
    reviewer = FakeLLM({"conferir:P9:campo:original_genome_version": {"escolha": "DISCORDA"},
                        "conferir:": {"escolha": "CONFIRMA"}})
    res = process_article(article, fake_llm(tmp_path), reviewer, Vocab.load(), args, set())
    conf = res["conferencia"]
    tipos = {r["tipo"] for r in conf}
    assert tipos == {"campo do artigo", "coluna da planilha", "ORF do texto"}
    assert sum(r["veredito"] == "DISCORDA" for r in conf) == 1
    assert any(f["codigo"] == "conferente_discorda" and "original_genome_version" in f["mensagem"]
               for f in res["paper_flags"])
    # o conferente nunca vê as linhas: só decisões da IA
    assert all(not t.startswith("tabela:") and not t.startswith("campo:") for t in reviewer.calls)
    from sorf_pipeline.revisao import summarize
    assert "1 discordâncias" in summarize(conf)


def test_gemini_cli_provider(monkeypatch, tmp_path):
    from sorf_pipeline import llm as L
    import shutil, subprocess
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gemini")
    seen = {}

    class Out:
        returncode = 0
        stdout = '{"response": "Resultado: {\\"escolha\\": \\"CONFIRMA\\"}", "stats": {}}'
        stderr = ""

    def fake_run(cmd, input, capture_output, text, encoding, timeout):
        seen.update(cmd=cmd, input=input)
        return Out()

    monkeypatch.setattr(subprocess, "run", fake_run)
    m = L.GeminiCliLLM("padrao", cache_dir=tmp_path)
    from sorf_pipeline.consulta import Choice
    assert m.structured("t", "s", "evidência aqui", Choice).escolha == "CONFIRMA"
    assert seen["cmd"][:2] == ["/usr/bin/gemini", "-p"] and "--output-format" in seen["cmd"]
    assert "-m" not in seen["cmd"] and seen["input"] == "evidência aqui"


def test_ncbi_checks(monkeypatch):
    from sorf_pipeline import ncbi
    ncbi.taxonomy.cache_clear()

    def esearch(db, term, retmax=5):
        table = {
            ("taxonomy", '"Zea mays"[Scientific Name]'): {"IdList": ["4577"], "Count": "1"},
            ("pubmed", "10.3389/fpls.2021.695439[DOI]"): {"IdList": ["34262583"], "Count": "1"},
            ("gds", "GSE000001[ACCN]"): {"IdList": [], "Count": "0"},
            ("sra", "SRP123456[Accession]"): {"IdList": ["1"], "Count": "1"},
        }
        return table.get((db, term), {"IdList": [], "Count": "0"})

    monkeypatch.setattr(ncbi, "_esearch", esearch)
    monkeypatch.setattr(ncbi, "_efetch_taxonomy", lambda taxid: [{
        "TaxId": "4577", "ScientificName": "Zea mays",
        "Lineage": "cellular organisms; Eukaryota; Viridiplantae; Streptophyta; Poaceae; Zea"}])
    monkeypatch.setattr(ncbi, "_esummary", lambda db, uid: [{
        "Title": "Genome-Wide Identification and Characterization of Small Peptides in Maize.",
        "AuthorList": ["Liang Y", "Zhu W"], "PubDate": "2021 Jun 28", "Source": "Front Plant Sci",
        "Volume": "12", "Pages": "695439"}])

    info, flags = ncbi.check_article(
        {"DOI": "10.3389/fpls.2021.695439",
         "paper_title": "Genome-Wide Identification and Characterization of Small Peptides in Maize"},
        "Zea mays", ["GSE000001", "SRP123456", "PXD025997"])
    assert info["taxid"] == "4577" and info["reino"] == "Plantae" and info["pmid"] == "34262583"
    assert info["citacao_pubmed"].startswith("Liang Y et al. (2021). Genome-Wide")
    codes = [f["codigo"] for f in flags]
    assert codes == ["acesso_inexistente"] and "GSE000001" in flags[0]["mensagem"]   # PXD não é do NCBI


def test_ncbi_genome_checker(monkeypatch):
    from sorf_pipeline import ncbi
    monkeypatch.setattr(ncbi, "_assembly_reports", lambda acc: [
        {"chr_name": "1", "refseq_accession": "NC_050096.1", "genbank_accession": "CM000777.5"}])
    monkeypatch.setattr(ncbi, "_efetch_fasta", lambda acc, s, e, strand: "ATGGCTTCAAAGACTCTGTAA")
    g = ncbi.NcbiGenomeChecker("GCF_000005005.2", max_checks=5)
    ok = {"nt_orf_sequence": "ATGGCTTCAAAGACTCTGTAA", "Start": "100", "End": "120", "Strand": "+", "Chr": "1"}
    assert g.check(ok) == []
    bad = dict(ok, nt_orf_sequence="ATGGCTTCAAAGACTCTGTAG")
    assert g.check(bad)[0]["codigo"] == "genoma_diverge"
    assert g.check(dict(ok, Chr="Pt"))[0]["codigo"] == "cromossomo_fora_da_montagem"
