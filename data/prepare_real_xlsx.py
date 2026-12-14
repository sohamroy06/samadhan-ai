"""
prepare_real_xlsx.py - run LOCALLY on the real LokSamadhan export (xlsx or csv).

Columns expected (the file may or may not have a header row):
    [row_id], grievance no., GrDesc, ProblemArea, Actiontaken
ProblemArea is a street address, so it is NOT carried into any output.

Writes to --outdir:
  real_rows_clean.csv        every row: cleaned + redacted text and a remark_key (no address)
  real_annotation_sheet.csv  ONE ROW PER DISTINCT REMARK, most frequent first, then a random sample
                             of the rest. Fill human_status once; it applies to every row that
                             shares the remark_key.

Usage (from samadhan-ai/):
    python data/prepare_real_xlsx.py --input "D:\\nic-private\\lok_samadhan_original_csv.xlsx" --outdir data/real_prepared

Notes
- Redaction is pattern-based (phones, e-mails, long ID numbers). Names can remain in free text.
  Review before sharing; keep outputs out of git.
- suggested_status is a RULE-BASED hint for a few boilerplate patterns. Read the remark and
  decide yourself; do not copy suggestions blindly.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from attachments import redact, references_attachment      # noqa: E402
from combine import STATUSES, is_bare_claim                 # noqa: E402
from evidence_models import is_non_english                  # noqa: E402

TOKENS = {"[dot]": ".", "[colon]": ":", "[slash]": "/", "[at]": "@", "[comma]": ",",
          "[hyphen]": "-", "[semicolon]": ";", "[question]": "?"}
REFERRAL_RE = re.compile(r"\b(marked to|forwarded|referred to|transferred to|sent to)\b", re.I)


def clean(value) -> str:
    if pd.isna(value):
        return ""
    s = str(value).replace("\u200b", "")
    for tok, repl in TOKENS.items():
        s = s.replace(tok, repl)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([.,;:])", r"\1", s)
    return redact(s)


def remark_key(text: str) -> str:
    norm = re.sub(r"[^a-z0-9\u0900-\u097f]+", " ", text.lower()).strip()
    return hashlib.md5(norm.encode("utf-8")).hexdigest()[:10]


def suggest(remark: str) -> str:
    """Rule-based hint for a few boilerplate patterns; blank when unsure."""
    words = len(remark.split())
    if is_bare_claim(remark):
        return "Completed"
    if references_attachment(remark) and words <= 12:
        return "Unclear"
    if REFERRAL_RE.search(remark) and words <= 15:
        return "Referred"
    return ""


def load(path: str) -> pd.DataFrame:
    if path.lower().endswith((".xlsx", ".xls")):
        df = pd.read_excel(path, header=None, dtype=str)
    else:
        df = pd.read_csv(path, header=None, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    if df.shape[1] == 4:
        df.insert(0, "row_id", range(1, len(df) + 1))
    if df.shape[1] != 5:
        sys.exit(f"Expected 4 or 5 columns, found {df.shape[1]}.")
    df.columns = ["row_id", "grievance_no", "grievance_text", "problem_area", "action_remarks"]
    if not str(df.iloc[0]["grievance_no"]).strip().isdigit():     # first row is a header
        df = df.iloc[1:].reset_index(drop=True)
    return df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--outdir", default="data/real_prepared")
    ap.add_argument("--top", type=int, default=200, help="most frequent distinct remarks to include first")
    ap.add_argument("--random", type=int, default=400, help="random distinct remarks from the rest")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)

    raw = load(args.input)
    n_raw = len(raw)
    df = raw.drop(columns=["problem_area"]).copy()          # address never leaves this step
    df["grievance_text"] = df["grievance_text"].map(clean)
    df["action_remarks"] = df["action_remarks"].map(clean)
    df = df.drop_duplicates(["grievance_no", "grievance_text", "action_remarks"]).reset_index(drop=True)
    df["remark_key"] = df["action_remarks"].map(remark_key)
    df["complaint_non_english"] = df["grievance_text"].map(is_non_english)
    df.to_csv(out / "real_rows_clean.csv", index=False, encoding="utf-8-sig")

    has_remark = df[df["action_remarks"] != ""]
    groups = (has_remark.groupby("remark_key")
              .agg(rows_covered=("remark_key", "size"),
                   action_remarks=("action_remarks", lambda s: s.value_counts().index[0]),
                   grievance_example=("grievance_text", lambda s: next((t for t in s if t), "")))
              .reset_index()
              .sort_values("rows_covered", ascending=False))
    groups["grievance_example"] = groups["grievance_example"].str.slice(0, 500)
    top = groups.head(args.top).assign(batch="frequent")
    rest = groups.iloc[args.top:]
    rand = rest.sample(n=min(args.random, len(rest)), random_state=args.seed).assign(batch="random")
    sheet = pd.concat([top, rand], ignore_index=True)

    sheet["refers_attachment"] = sheet["action_remarks"].map(lambda t: int(references_attachment(t)))
    sheet["no_detail"] = sheet["action_remarks"].map(lambda t: int(is_bare_claim(t)))
    sheet["suggested_status"] = sheet["action_remarks"].map(suggest)
    for col in ("human_status", "annotator_id", "notes"):
        sheet[col] = ""
    sheet[["remark_key", "batch", "rows_covered", "action_remarks", "grievance_example",
           "refers_attachment", "no_detail", "suggested_status", "human_status", "annotator_id", "notes"]
          ].to_csv(out / "real_annotation_sheet.csv", index=False, encoding="utf-8-sig")

    covered = sheet["rows_covered"].sum()
    print(f"Rows read: {n_raw} -> after removing exact duplicates: {len(df)}")
    print(f"Rows with an empty remark (not labelled): {int((df['action_remarks'] == '').sum())}")
    print(f"Distinct remarks: {len(groups)}")
    print(f"Annotation sheet: {len(sheet)} distinct remarks covering {covered} rows "
          f"({covered / len(has_remark):.0%} of rows with a remark); top {args.top} alone cover "
          f"{top['rows_covered'].sum() / len(has_remark):.0%}")
    print(f"Rule suggestions: {sheet['suggested_status'].replace('', 'none').value_counts().to_dict()}")
    print(f"Flags in sheet: refers_attachment={int(sheet['refers_attachment'].sum())}, no_detail={int(sheet['no_detail'].sum())}")
    print(f"Complaints not in English script/Hinglish-like: {df['complaint_non_english'].mean():.1%}")
    print(f"Allowed labels: {STATUSES}")
    print(f"Written to: {out.resolve()}")
    print("\nReminder: address column dropped; redaction is pattern-based; keep outputs out of git.")


if __name__ == "__main__":
    main()