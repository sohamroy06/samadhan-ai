"""Build final dataset: merge AI silver + gold + your decisions -> 4-class status.
Usage: python prepare_labels.py --data <folder with 3 csvs> --out final_dataset_4class.csv
"""
import argparse, os, pandas as pd

MAP4 = {  # fine -> compact
    "Completed": "Completed", "Not Done": "Completed",          # rejection kept as completed_kind=explained_not_granted
    "In Progress": "In Progress", "Pending": "In Progress",
    "Partially Completed": "In Progress",                        # not fully resolved = still open
    "Referred": "Referred", "Unclear": "Unclear"}

ap = argparse.ArgumentParser(); ap.add_argument("--data", default="."); ap.add_argument("--out", default="final_dataset_4class.csv")
a = ap.parse_args(); P = lambda f: os.path.join(a.data, f)
norm = lambda s: s.astype(str).str.strip().str.title()

ai = pd.read_csv(P("real_annotation_sheet_annotated_final_csv.csv"))
gold = pd.read_csv(P("real_gold_labelled.csv"))
dis = pd.read_csv(P("1_gold_disagreements.csv"))
assert ai.remark_key.is_unique and gold.remark_key.is_unique, "duplicate remark_key"

ai["status_fine"] = norm(ai.human_status)
gold["status_fine"] = norm(gold.human_status)
dec = dict(zip(dis.action_remarks.str.strip(), norm(dis.your_decision)))
gold["status_fine"] = gold.action_remarks.str.strip().map(dec).fillna(gold.status_fine)   # your rulings win

cols = ["remark_key", "action_remarks", "status_fine", "completed_kind", "uncertainty", "refers_attachment", "no_detail"]
silver = ai[~ai.remark_key.isin(gold.remark_key)][cols].assign(is_gold=False, rows_covered=1)
g = gold.merge(ai[["remark_key", "completed_kind", "uncertainty", "refers_attachment", "no_detail"]], on="remark_key", how="left")
g = g[cols[:3] + cols[3:]].assign(is_gold=True, rows_covered=gold.rows_covered.values)
df = pd.concat([silver, g], ignore_index=True)

df["action_remarks"] = df.action_remarks.str.replace(r"\s+", " ", regex=True).str.strip()
df["status"] = df.status_fine.map(MAP4)
assert df.status.notna().all(), df[df.status.isna()].status_fine.unique()
df["split"] = df.is_gold.map({True: "test", False: "train"})
df.to_csv(a.out, index=False)
print(df.groupby(["split", "status"]).size().unstack(0).fillna(0).astype(int))
print("saved", a.out, len(df))
