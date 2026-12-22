"""Baseline: remark text -> status. Train on AI silver labels, test on resolved gold.
Usage: python baseline.py --data <folder with 3 csvs> [--embed <path to sentence-transformers model>]
"""
import argparse, os, numpy as np, pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_union
from sklearn.metrics import accuracy_score, f1_score, classification_report, confusion_matrix

ap = argparse.ArgumentParser()
ap.add_argument("--data", default=".")
ap.add_argument("--embed", default=None, help="local sentence-transformers model dir")
args = ap.parse_args()
P = lambda f: os.path.join(args.data, f)

norm = lambda s: s.astype(str).str.strip().str.title()
ai = pd.read_csv(P("real_annotation_sheet_annotated_final_csv.csv"))
gold = pd.read_csv(P("real_gold_labelled.csv"))
dis = pd.read_csv(P("1_gold_disagreements.csv"))
ai["y"] = norm(ai.human_status)
gold["y"] = norm(gold.human_status)

# apply your resolved decisions to gold (match on remark text)
dec = dict(zip(dis.action_remarks.str.strip(), norm(dis.your_decision)))
hit = gold.action_remarks.str.strip().map(dec)
print(f"disagreement decisions matched: {hit.notna().sum()}/{len(dis)}")
gold["y"] = hit.fillna(gold.y)

# train = silver minus gold keys (no leakage)
train = ai[~ai.remark_key.isin(gold.remark_key)].reset_index(drop=True)
test = gold.reset_index(drop=True)
print("train", len(train), "test", len(test))
print("train dist:\n", train.y.value_counts().to_string())
print("test dist:\n", test.y.value_counts().to_string())

def report(name, pred, w=None):
    y = test.y.values
    acc, f1 = accuracy_score(y, pred), f1_score(y, pred, average="macro")
    wacc = accuracy_score(y, pred, sample_weight=test.rows_covered)
    rng = np.random.default_rng(0); bs = []
    for _ in range(1000):
        i = rng.integers(0, len(y), len(y)); bs.append(accuracy_score(y[i], pred[i]))
    print(f"\n=== {name} ===\nacc {acc:.3f} (95% CI {np.percentile(bs,2.5):.2f}-{np.percentile(bs,97.5):.2f})"
          f" | macro-F1 {f1:.3f} | row-weighted acc {wacc:.3f}")
    print(classification_report(y, pred, zero_division=0))
    labs = sorted(set(y) | set(pred))
    print(pd.DataFrame(confusion_matrix(y, pred, labels=labs), index=labs, columns=labs).to_string())

# A: TF-IDF word+char + LR
tf = make_union(TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=2),
                TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, min_df=2))
Xtr = tf.fit_transform(train.action_remarks); Xte = tf.transform(test.action_remarks)
lr = LogisticRegression(C=5, class_weight="balanced", max_iter=3000).fit(Xtr, train.y)
report("TF-IDF + LR", lr.predict(Xte))

# B: multilingual embeddings + LR (optional)
if args.embed:
    from sentence_transformers import SentenceTransformer
    m = SentenceTransformer(args.embed, device="cpu")
    enc = lambda t: m.encode(list(t), batch_size=32, normalize_embeddings=True, show_progress_bar=True)
    Etr, Ete = enc(train.action_remarks), enc(test.action_remarks)
    lr2 = LogisticRegression(C=10, class_weight="balanced", max_iter=3000).fit(Etr, train.y)
    report("Embeddings + LR", lr2.predict(Ete))
