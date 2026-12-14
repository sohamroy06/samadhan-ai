"""
Run hand-written cases through the predictor and compare with YOUR expected labels.

    python tests/run_cases.py                 # uses tests/cases.json
    python tests/run_cases.py path/to/file.json

Each case:
{
  "id": "...",
  "complaint": "...",
  "records": [{"department": "...", "role": "Lead", "remarks": "...",
               "expected_status": "Completed"}],      # expected_status optional
  "expected_category": "Partially Resolved"           # optional
}
Statuses: Completed, Partially Completed, In Progress, Pending, Not Done, Unclear
Categories: Fully Resolved, Partially Resolved, Action Initiated, Pending, Not Resolved, Inconclusive
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from predictor import GrievancePredictor  # noqa: E402


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "tests" / "cases.json"
    cases = json.loads(path.read_text(encoding="utf-8"))
    predictor = GrievancePredictor()

    dept_total = dept_ok = cat_total = cat_ok = 0
    wrong_dept, wrong_cat = [], []

    for case in cases:
        result = predictor.predict(case["complaint"], case["records"])
        print(f"\n[{case['id']}] -> {result['resolution_category']} | score={result['resolution_score']} "
              f"| conf={result['confidence']} | review={result['needs_review']}")

        for rec, dr in zip(case["records"], result["department_results"]):
            exp = rec.get("expected_status")
            mark = ""
            if exp:
                dept_total += 1
                if exp == dr["status"]:
                    dept_ok += 1
                    mark = "ok"
                else:
                    mark = f"WRONG (expected {exp})"
                    wrong_dept.append((case["id"], rec["remarks"], exp, dr["status"]))
            print(f"   {dr['department']}: {dr['status']} ({dr['probability']}) {mark}")
            print(f"      \"{rec['remarks'][:90]}\"")

        exp_cat = case.get("expected_category")
        if exp_cat:
            cat_total += 1
            if exp_cat == result["resolution_category"]:
                cat_ok += 1
            else:
                print(f"   CATEGORY WRONG (expected {exp_cat})")
                wrong_cat.append((case["id"], exp_cat, result["resolution_category"]))
        for w in result["warnings"]:
            print(f"   warning: {w}")

    print("\n" + "=" * 60)
    if dept_total:
        print(f"Department status accuracy: {dept_ok}/{dept_total} = {dept_ok / dept_total:.3f}")
    if cat_total:
        print(f"Overall category accuracy:  {cat_ok}/{cat_total} = {cat_ok / cat_total:.3f}")
    for cid, text, exp, got in wrong_dept:
        print(f"  dept miss [{cid}] expected {exp}, got {got}: {text[:80]}")
    for cid, exp, got in wrong_cat:
        print(f"  category miss [{cid}] expected {exp}, got {got}")


if __name__ == "__main__":
    main()
