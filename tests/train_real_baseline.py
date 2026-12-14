"""
train_real_baseline.py - first real accuracy numbers from YOUR labels. Runs locally; prints to your terminal.

    pip install scikit-learn joblib
    python tests/train_real_baseline.py                     # finds data/*/*annotated*.csv automatically
    python tests/train_real_baseline.py --annotated "data/real_prepared_original/<your file>.csv"
    python tests/train_real_baseline.py --score-current-model   # also scores the synthetic-trained DistilBERT
    python tests/train_real_baseline.py --save                  # saves the TF-IDF model to models/real_tfidf_lr.joblib
    python tests/train_real_baseline.py --next-batch 150        # writes the next remarks worth labelling
    python tests/train_real_baseline.py --make-gold-sheet 100   # blank sheet for YOU to label blind (your reference answers)
    python tests/train_real_baseline.py --annotated <labels.csv> --gold <your labelled gold sheet>   # score a label version on the gold set

What it does
- Reads your labelled sheet and rebuilds each remark's key from the remark TEXT (Excel can corrupt
  hex ids such as 123456e789 into numbers, so the key column is not trusted).
- Trains on DISTINCT remarks (one row each), so repeated boilerplate does not dominate.
- Cross-validation is grouped by near-duplicate remarks (same first words, numbers ignored), so
  almost-identical remarks never sit in both train and test.
- Reports two views: per distinct remark, and weighted by how many real rows each remark covers
  (what the portal would actually see).
- Compares against: always-majority, the rule suggestions alone, and TF-IDF + logistic regression.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from attachments import references_attachment  # noqa: E402
from combine import STATUSES, is_bare_claim  # noqa: E402

LOOKUP = {s.lower(): s for s in STATUSES}


def remark_key(text: str) -> str:            # must match data/prepare_real_xlsx.py
    norm = re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", str(text).lower()).strip()
    return hashlib.md5(norm.encode("utf-8")).hexdigest()[:10]


def coarse_key(text: str) -> str:
    t = re.sub(r"\d+", "0", str(text).lower())
    t = re.sub(r"[^a-z0\u0900-\u097f]+", " ", t).strip()
    return " ".join(t.split()[:8])


def read_any(path) -> pd.DataFrame:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return pd.read_csv(path, dtype=str, keep_default_na=False, encoding=enc)
        except UnicodeDecodeError:
            continue
    sys.exit(f"Could not read {path}")


def find_annotated() -> list[Path]:
    found = sorted((p for p in ROOT.glob("data/*/*annotated*.csv") if "second" not in p.name.lower()),
                   key=lambda p: p.stat().st_mtime)
    if not found:
        sys.exit("No labelled file found. Pass --annotated <path to your labelled csv>.")
    return found


def make_tfidf():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, make_pipeline
    return make_pipeline(
        FeatureUnion([("word", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True)),
                      ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), min_df=2, sublinear_tf=True))]),
        LogisticRegression(C=10, max_iter=3000, class_weight="balanced"))


def summarise(y, pred, w, labels):
    from sklearn.metrics import accuracy_score, f1_score
    return {
        "acc": accuracy_score(y, pred),
        "macroF1": f1_score(y, pred, labels=labels, average="macro", zero_division=0),
        "acc_rows": accuracy_score(y, pred, sample_weight=w),
        "macroF1_rows": f1_score(y, pred, labels=labels, average="macro", sample_weight=w, zero_division=0),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--annotated", nargs="+", help="one or more labelled csv files")
    ap.add_argument("--rows", help="real_rows_clean.csv (default: same folder as the labelled file)")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--score-current-model", action="store_true")
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--next-batch", type=int, metavar="N", help="write N unlabelled remarks worth labelling next")
    ap.add_argument("--make-gold-sheet", type=int, metavar="N", help="write a blank sheet of N remarks to label blind")
    ap.add_argument("--gold", help="your labelled gold sheet; trains on everything else, tests on these remarks")
    args = ap.parse_args()

    from sklearn.dummy import DummyClassifier
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import classification_report, confusion_matrix
    from sklearn.model_selection import StratifiedGroupKFold, cross_val_predict
    from sklearn.pipeline import FeatureUnion, make_pipeline

    ann_paths = [Path(p) for p in args.annotated] if args.annotated else find_annotated()
    ann_path = ann_paths[-1]
    rows_path = Path(args.rows) if args.rows else ann_path.parent / "real_rows_clean.csv"
    print("Labelled files: " + ", ".join(p.name for p in ann_paths) + f"\nRows file:      {rows_path.name}")
    sheet = pd.concat([read_any(p) for p in ann_paths], ignore_index=True)
    rows = read_any(rows_path)
    if "batch" not in sheet:
        sheet["batch"] = ""

    sheet["key"] = sheet["action_remarks"].map(remark_key)
    sheet["label"] = sheet["human_status"].str.strip().str.lower().map(LOOKUP)
    bad = sheet[(sheet["human_status"].str.strip() != "") & sheet["label"].isna()]
    if len(bad):
        print(f"\nWARNING: {len(bad)} rows have an unrecognised label and are ignored: "
              f"{bad['human_status'].str.strip().value_counts().head(8).to_dict()}")
    lab = sheet[sheet["label"].notna()].copy()
    dup = lab.duplicated("key", keep=False)
    if dup.any():
        conflict = lab[dup].groupby("key")["label"].nunique().gt(1).sum()
        print(f"NOTE: {int(dup.sum())} sheet rows share a remark; {int(conflict)} remarks have conflicting labels. Keeping the first.")
        lab = lab.drop_duplicates("key")
    counts = rows.groupby("remark_key").size()
    lab["w"] = lab["key"].map(counts).fillna(1).astype(int)
    lab = lab.reset_index(drop=True)
    # The sheet = ALL top-frequency remarks + a RANDOM sample of the rest. To estimate accuracy over every real
    # row, random-batch remarks stand for many unseen remarks, so they get a higher weight.
    has_remark = rows[rows["action_remarks"] != ""]
    n_rest = has_remark["remark_key"].nunique() - int((sheet["batch"] == "frequent").sum())
    n_rand = int((lab["batch"] == "random").sum())
    scale = n_rest / n_rand if n_rand and n_rest > 0 else 1.0
    lab["w_pop"] = np.where(lab["batch"] == "random", lab["w"] * scale, lab["w"])
    print(f"\nLabelled distinct remarks: {len(lab)} of {len(sheet)} in the sheet; they cover {int(lab['w'].sum())} real rows")

    dist = pd.DataFrame({"distinct": lab["label"].value_counts(), "rows": lab.groupby("label")["w"].sum()}).reindex(STATUSES).fillna(0).astype(int)
    print("\nLabel counts:\n" + dist.to_string())
    thin = dist.index[(dist["distinct"] < 25)].tolist()
    if thin:
        print(f"\nCAUTION: fewer than 25 labelled remarks for {thin}. Their scores below are unreliable.")

    if "suggested_status" in lab:
        s = lab[lab["suggested_status"].str.strip() != ""]
        if len(s):
            agree = (s["suggested_status"].str.strip().str.lower().map(LOOKUP) == s["label"]).mean()
            print(f"\nYou agreed with the rule suggestion on {agree:.0%} of {len(s)} suggested remarks "
                  f"({'you changed a fair share, good' if agree < 0.97 else 'very high: make sure you read each one'}).")

    if args.make_gold_sheet:
        rng = np.random.RandomState(args.seed)
        picked: list[int] = []
        for c in STATUSES:                                     # make sure the rarer statuses are represented
            idx = lab.index[lab["label"] == c].tolist()
            if idx and c not in ("Completed", "Unclear"):
                picked += list(rng.choice(idx, size=min(len(idx), max(1, args.make_gold_sheet // 10)), replace=False))
        rest = [i for i in lab.index if i not in set(picked)]
        picked += list(rng.choice(rest, size=min(args.make_gold_sheet - len(picked), len(rest)), replace=False))
        gold = lab.loc[picked].sample(frac=1, random_state=args.seed)
        out_g = ann_path.parent / "real_gold_blank.csv"
        pd.DataFrame({"remark_key": gold["key"], "rows_covered": gold["w"],
                      "action_remarks": gold["action_remarks"],
                      "grievance_example": gold.get("grievance_example", pd.Series("", index=gold.index)).str.slice(0, 500),
                      "human_status": "", "notes": ""}).to_csv(out_g, index=False, encoding="utf-8-sig")
        print(f"\nWrote {len(gold)} remarks to {out_g.name}. Label human_status yourself WITHOUT looking at the old labels, "
              f"then save as real_gold_labelled.csv. These are your reference answers; never train on them.")
        return

    if args.gold:
        g = read_any(args.gold)
        g["key"] = g["action_remarks"].map(remark_key)
        g["label"] = g["human_status"].str.strip().str.lower().map(LOOKUP)
        g = g[g["label"].notna()].drop_duplicates("key")
        train = lab[~lab["key"].isin(g["key"])]
        print(f"\nGold set: {len(g)} remarks labelled by you. Training on the other {len(train)} labelled remarks "
              f"({int(g['key'].isin(lab['key']).sum())} of the gold remarks were in this label file and have been held out).")
        model = make_tfidf()
        model.fit(train["action_remarks"], train["label"])
        pred = model.predict(g["action_remarks"])
        gl = [c for c in STATUSES if c in set(g["label"])]
        from sklearn.metrics import accuracy_score, f1_score
        print(f"\n=== Score on YOUR gold labels (train labels from: {', '.join(p.name for p in ann_paths)}) ===")
        print(f"accuracy {accuracy_score(g['label'], pred):.3f} | macro-F1 {f1_score(g['label'], pred, labels=gl, average='macro', zero_division=0):.3f}")
        print(classification_report(g["label"], pred, labels=gl, digits=3, zero_division=0))
        print(pd.DataFrame(confusion_matrix(g["label"], pred, labels=gl), index=gl, columns=gl).to_string())
        return

    X, y, w = lab["action_remarks"], lab["label"].values, lab["w_pop"].values
    groups = lab["action_remarks"].map(coarse_key).values
    labels = [c for c in STATUSES if c in set(y)]
    cv = list(StratifiedGroupKFold(n_splits=args.folds, shuffle=True, random_state=args.seed).split(X, y, groups))

    tfidf = make_tfidf()
    results, preds = {}, {}
    preds["always majority"] = cross_val_predict(DummyClassifier(strategy="most_frequent"), X, y, cv=cv)
    sug = lab.get("suggested_status", pd.Series([""] * len(lab))).str.strip().str.lower().map(LOOKUP)
    preds["rule suggestions only (blank -> Unclear)"] = sug.fillna("Unclear").values
    preds["TF-IDF + logistic regression"] = cross_val_predict(tfidf, X, y, cv=cv)

    if args.score_current_model:
        try:
            from predictor import GrievancePredictor
            p = GrievancePredictor()
            preds["current synthetic-trained model"] = np.array([s for s, _ in p.classify(X.tolist())])
        except Exception as exc:
            print(f"\n(Could not score the current model: {type(exc).__name__}: {exc})")

    for name, pr in preds.items():
        results[name] = summarise(y, pr, w, labels)
    table = pd.DataFrame(results).T.rename(columns={"acc": "acc (distinct)", "macroF1": "macro-F1 (distinct)",
                                                    "acc_rows": "acc (all rows, est.)", "macroF1_rows": "macro-F1 (all rows, est.)"}).round(3)
    print(f"\n=== {args.folds}-fold grouped cross-validation on your labels ===\n" + table.to_string())

    best = "TF-IDF + logistic regression"
    print(f"\nPer-class report for: {best} (distinct remarks)")
    print(classification_report(y, preds[best], labels=labels, digits=3, zero_division=0))
    cm = pd.DataFrame(confusion_matrix(y, preds[best], labels=labels), index=labels, columns=labels)
    print("Confusion matrix (rows = your label, columns = model):\n" + cm.to_string())

    err = lab[preds[best] != y].assign(pred=preds[best][preds[best] != y]).sort_values("w", ascending=False).head(10)
    print("\nBiggest mistakes by rows covered (check whether the label or the model is wrong):")
    for _, r in err.iterrows():
        print(f"  rows={r.w:4d} | you: {r.label:<19} model: {r.pred:<19} | {r.action_remarks[:100]}")

    labelled_rows = rows.merge(lab[["key", "label"]], left_on="remark_key", right_on="key", how="inner").drop(columns=["key"])
    out = ann_path.parent / "real_labelled_rows.csv"
    labelled_rows.rename(columns={"label": "human_status"}).to_csv(out, index=False, encoding="utf-8-sig")
    print(f"\nWrote {len(labelled_rows)} labelled real rows to {out.name} (for later training; keep out of git).")

    if args.next_batch:
        tfidf.fit(X, y)
        cand = (has_remark.groupby("remark_key")
                .agg(rows_covered=("remark_key", "size"),
                     action_remarks=("action_remarks", lambda t: t.value_counts().index[0]),
                     grievance_example=("grievance_text", lambda t: next((v for v in t if v), "")))
                .reset_index())
        cand = cand[~cand["remark_key"].isin(lab["key"])].reset_index(drop=True)
        if cand.empty:
            print("\nNo unlabelled remarks left.")
        else:
            proba, classes = tfidf.predict_proba(cand["action_remarks"]), list(tfidf.classes_)
            rare = [classes.index(c) for c in ("In Progress", "Not Done", "Partially Completed", "Pending") if c in classes]
            rare_score, uncertainty = proba[:, rare].max(axis=1), 1 - proba.max(axis=1)
            half = args.next_batch // 2
            pick_rare = list(np.argsort(-rare_score)[:half])
            taken = set(pick_rare)
            pick_unc = [i for i in np.argsort(-uncertainty) if i not in taken][: args.next_batch - len(pick_rare)]
            nb = pd.concat([cand.iloc[pick_rare].assign(batch="next_rare_class"),
                            cand.iloc[pick_unc].assign(batch="next_uncertain")], ignore_index=True)
            nb["grievance_example"] = nb["grievance_example"].str.slice(0, 500)
            nb["refers_attachment"] = nb["action_remarks"].map(lambda t: int(references_attachment(t)))
            nb["no_detail"] = nb["action_remarks"].map(lambda t: int(is_bare_claim(t)))
            nb["suggested_status"] = ""
            for col in ("human_status", "annotator_id", "notes"):
                nb[col] = ""
            nb_path = ann_path.parent / "real_annotation_next_batch.csv"
            nb[["remark_key", "batch", "rows_covered", "action_remarks", "grievance_example", "refers_attachment",
                "no_detail", "suggested_status", "human_status", "annotator_id", "notes"]].to_csv(
                nb_path, index=False, encoding="utf-8-sig")
            print(f"\nWrote {len(nb)} remarks to label next: {nb_path.name}. Half are ones the model thinks may be "
                  f"In Progress / Not Done / Partially Completed / Pending, half are the ones it is least sure about.\n"
                  f"Label it, save it as ...annotated_batch2.csv in the same folder, and rerun this script (it reads every annotated file).")

    if args.save:
        import joblib
        tfidf.fit(X, y)
        (ROOT / "models").mkdir(exist_ok=True)
        joblib.dump({"pipeline": tfidf, "labels": labels}, ROOT / "models" / "real_tfidf_lr.joblib")
        print("Saved models/real_tfidf_lr.joblib")


if __name__ == "__main__":
    main()