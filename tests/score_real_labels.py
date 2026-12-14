"""
Score the department classifier on YOUR human labels of real remarks.

    # 1) after filling human_status in the annotation sheet:
    python tests/score_real_labels.py --sheet data/real_prepared/real_annotation_sheet.csv

    # 2) make a blind sheet for a second labeller (random rows you already labelled, labels hidden):
    python tests/score_real_labels.py --sheet data/real_prepared/real_annotation_sheet.csv --make-second-sheet 50

    # 3) after the second person fills it in, check agreement and score:
    python tests/score_real_labels.py --sheet data/real_prepared/real_annotation_sheet.csv \
        --second data/real_prepared/real_annotation_second.csv

No scikit-learn needed. Real remarks are printed to your terminal only; nothing is written
except the second sheet.
"""

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from combine import STATUSES  # noqa: E402

LOOKUP = {s.lower(): s for s in STATUSES}


def normalise(v) -> str | None:
    return LOOKUP.get(str(v).strip().lower())


def load_labelled(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
    df["human_status_norm"] = df["human_status"].map(normalise)
    bad = df[(df["human_status"].str.strip() != "") & df["human_status_norm"].isna()]
    if len(bad):
        print(
            f"WARNING: {len(bad)} rows have a label that is not one of {STATUSES}; ignored. "
            f"Examples: {bad['human_status'].unique()[:5].tolist()}"
        )
    return df[df["human_status_norm"].notna()].copy()


def kappa(a: pd.Series, b: pd.Series) -> float:
    po = (a == b).mean()
    pe = sum((a == c).mean() * (b == c).mean() for c in STATUSES)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def per_class(y, p) -> pd.DataFrame:
    rows = []
    for c in STATUSES:
        tp = ((y == c) & (p == c)).sum()
        fp = ((y != c) & (p == c)).sum()
        fn = ((y == c) & (p != c)).sum()
        prec = tp / (tp + fp) if tp + fp else float("nan")
        rec = tp / (tp + fn) if tp + fn else float("nan")
        f1 = (
            2 * prec * rec / (prec + rec)
            if prec == prec and rec == rec and prec + rec
            else float("nan")
        )
        rows.append(
            {
                "status": c,
                "precision": round(prec, 3),
                "recall": round(rec, 3),
                "f1": round(f1, 3),
                "support": int((y == c).sum()),
            }
        )
    return pd.DataFrame(rows).set_index("status")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sheet", required=True)
    ap.add_argument("--second")
    ap.add_argument("--make-second-sheet", type=int, metavar="N")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    lab = load_labelled(args.sheet)
    print(f"Labelled rows: {len(lab)}")
    if lab.empty:
        sys.exit("No labelled rows yet. Fill the human_status column first.")

    if args.make_second_sheet:
        n = min(args.make_second_sheet, len(lab))
        out = lab.sample(n=n, random_state=args.seed).copy()
        out["human_status"] = ""
        out["human_overall"] = ""
        out["annotator_id"] = ""
        path = Path(args.sheet).with_name("real_annotation_second.csv")
        out[
            [
                "action_row_id",
                "grievance_record_id",
                "grievance_text_short",
                "action_remarks",
                "human_status",
                "annotator_id",
                "notes",
            ]
        ].to_csv(path, index=False, encoding="utf-8-sig")
        print(f"Wrote blind sheet with {n} rows: {path}")
        return

    if args.second:
        sec = load_labelled(args.second)[["action_row_id", "human_status_norm"]].rename(
            columns={"human_status_norm": "second"}
        )
        m = lab.merge(sec, on="action_row_id")
        print(f"\nAgreement on {len(m)} rows labelled by both people")
        if len(m):
            print(f"  raw agreement: {(m.human_status_norm == m.second).mean():.3f}")
            print(
                f"  Cohen's kappa: {kappa(m.human_status_norm, m.second):.3f}   "
                "(<0.4 weak, 0.4-0.6 moderate, 0.6-0.8 good, >0.8 strong)"
            )
            dis = m[m.human_status_norm != m.second]
            print(f"  disagreements: {len(dis)}")
            print(
                pd.crosstab(dis.human_status_norm, dis.second).to_string()
                if len(dis)
                else "  none"
            )
            print(
                "  -> disagreement pairs show which category definitions need tightening."
            )

    from predictor import GrievancePredictor

    predictor = GrievancePredictor()
    preds = predictor.classify(lab["action_remarks"].tolist())
    lab["pred"] = [s for s, _ in preds]
    lab["prob"] = [p for _, p in preds]
    y, p = lab["human_status_norm"], lab["pred"]

    print(f"\n=== Model vs your labels ({len(lab)} rows) ===")
    print(f"Accuracy: {(y == p).mean():.3f}")
    uniq = lab.drop_duplicates("action_remarks")
    print(
        f"Accuracy on distinct remarks only ({len(uniq)} rows, removes repeated boilerplate): "
        f"{(uniq.human_status_norm == uniq.pred).mean():.3f}"
    )
    print("\nPer status:")
    print(per_class(y, p).to_string())
    print("\nConfusion matrix (rows = your label, columns = model):")
    print(
        pd.crosstab(y, p)
        .reindex(index=STATUSES, columns=STATUSES, fill_value=0)
        .to_string()
    )

    print("\nDoes confidence mean anything? Accuracy by model probability:")
    bins = pd.cut(lab["prob"], [0, 0.6, 0.8, 0.95, 1.0], include_lowest=True)
    print(
        lab.groupby(bins, observed=True)
        .apply(
            lambda d: pd.Series(
                {
                    "rows": len(d),
                    "accuracy": round((d.human_status_norm == d.pred).mean(), 3),
                }
            )
        )
        .to_string()
    )

    wrong = lab[y != p].sort_values("prob", ascending=False).head(12)
    print("\nMost confident WRONG predictions (read these first):")
    for _, r in wrong.iterrows():
        print(
            f"  you: {r.human_status_norm:<19} model: {r.pred:<19} ({r.prob:.2f}) | {r.action_remarks[:110]}"
        )


if __name__ == "__main__":
    main()
