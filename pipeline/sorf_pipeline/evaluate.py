"""Mede a taxa de acerto da IA contra um padrão-ouro curado à mão.

Pareia os registros pela `chave` (mesma regra do site) e, para os que sobrarem,
pela sequência de aminoácidos dentro do mesmo artigo. A normalização dos valores
é a mesma do comparator.ts (trim, minúsculas, NA == vazio)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from .schema import OUTPUT_COLUMNS

SKIP = {"chave", "artigo", "orf_id", "orf_name"}


def _n(v) -> str:
    s = "" if v is None else str(v).strip()
    return "" if s.upper() in {"", "NA", "N/A", "NULL", "NAN"} else s.lower()


def align(pred: pd.DataFrame, gold: pd.DataFrame) -> list[tuple[int, int]]:
    pairs, used_p = [], set()
    p_by_key = {k: i for i, k in enumerate(pred["chave"])}
    rest_gold = []
    for gi, k in enumerate(gold["chave"]):
        pi = p_by_key.get(k)
        if pi is not None and pi not in used_p:
            pairs.append((gi, pi)); used_p.add(pi)
        else:
            rest_gold.append(gi)
    p_by_seq = {}
    for pi, (a, s) in enumerate(zip(pred["artigo"], pred["aa_orf_sequence"])):
        if pi not in used_p and _n(s):
            p_by_seq.setdefault((a, _n(s)), pi)
    for gi in rest_gold:
        key = (gold.at[gi, "artigo"], _n(gold.at[gi, "aa_orf_sequence"]))
        pi = p_by_seq.pop(key, None) if key[1] else None
        if pi is not None:
            pairs.append((gi, pi)); used_p.add(pi)
    return pairs


def evaluate(pred_csv: Path, gold_csv: Path, out_dir: Path) -> dict:
    pred = pd.read_csv(pred_csv, dtype=str, keep_default_na=False)
    gold = pd.read_csv(gold_csv, dtype=str, keep_default_na=False)
    arts = sorted(set(gold["artigo"]))
    pred = pred[pred["artigo"].isin(arts)].reset_index(drop=True)
    pairs = align(pred, gold)

    art_rows = []
    for a in arts:
        g = int((gold["artigo"] == a).sum()); p = int((pred["artigo"] == a).sum())
        m = sum(1 for gi, _ in pairs if gold.at[gi, "artigo"] == a)
        art_rows.append({"artigo": a, "orfs_padrao_ouro": g, "orfs_ia": p, "pareadas": m,
                         "recall": round(m / g, 3) if g else None,
                         "precisao": round(m / p, 3) if p else None})

    field_rows = []
    for c in OUTPUT_COLUMNS:
        if c in SKIP:
            continue
        n = hit = filled_gold = 0
        for gi, pi in pairs:
            gv, pv = _n(gold.at[gi, c]), _n(pred.at[pi, c])
            n += 1
            filled_gold += bool(gv)
            hit += gv == pv
        field_rows.append({"campo": c, "comparados": n, "preenchidos_no_ouro": filled_gold,
                           "concordancia": round(hit / n, 3) if n else None})

    out_dir.mkdir(parents=True, exist_ok=True)
    fa = pd.DataFrame(art_rows); ff = pd.DataFrame(field_rows).sort_values("concordancia")
    fa.to_csv(out_dir / "avaliacao_artigos.csv", index=False)
    ff.to_csv(out_dir / "avaliacao_campos.csv", index=False)
    return {"artigos": fa, "campos": ff, "pares": len(pairs)}
