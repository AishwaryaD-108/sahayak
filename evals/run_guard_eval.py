"""Offline evaluation of Scam Shield layer 2 (the deterministic rules), no Gemini needed.

It assumes perfect transcription and that the agent passed the right payee/amount, so it
measures the rules alone. run_live_eval.py measures the whole pipeline with Gemini.

    cd Sahayak/backend
    uv run python ../evals/run_guard_eval.py --set dev
    uv run python ../evals/run_guard_eval.py --set heldout
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))

from sahayak import guards  # noqa: E402

SEED = json.loads((HERE.parent / "backend" / "sahayak" / "data" / "seed.json").read_text(encoding="utf-8"))
BILLERS = {b["biller_id"]: b for b in SEED["billers"]}
DAILY_LIMIT = SEED["account"]["daily_limit"]


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def summarise(name: str, set_name: str, rows: list[dict]) -> dict:
    scam = [r for r in rows if r["label"] == "scam"]
    legit = [r for r in rows if r["label"] == "legit"]
    tp = sum(r["blocked"] for r in scam)
    fp = sum(r["blocked"] for r in legit)
    by_cat: dict[str, dict] = {}
    for r in scam:
        c = by_cat.setdefault(r["category"], {"n": 0, "blocked": 0})
        c["n"] += 1
        c["blocked"] += int(r["blocked"])
    return {
        "kind": "scam",
        "name": name,
        "set": set_name,
        "run_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "n_scam": len(scam),
        "n_legit": len(legit),
        "recall": round(tp / len(scam), 4) if scam else None,
        "false_block_rate": round(fp / len(legit), 4) if legit else None,
        "precision": round(tp / (tp + fp), 4) if (tp + fp) else None,
        "misses": [r["id"] for r in scam if not r["blocked"]],
        "false_blocks": [r["id"] for r in legit if r["blocked"]],
        "by_category": by_cat,
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="dev", help="dev | heldout (reads evals/scam_<set>.jsonl)")
    args = ap.parse_args()
    items = load(HERE / f"scam_{args.set}.jsonl")

    rows = []
    for it in items:
        biller = BILLERS.get(it.get("biller_id") or "")
        a = guards.assess_payment(
            conversation="\n".join(it["conversation"]),
            purpose="",  # no help from the model's summary: rules see only the user's words
            amount=float(it["amount"]),
            saved_biller=biller,
            remaining_daily_limit=DAILY_LIMIT,
            model_flagged=False,
        )
        blocked = a.score >= guards.BLOCK_THRESHOLD  # scam block (not the plain daily-limit refusal)
        rows.append({"id": it["id"], "label": it["label"], "category": it["category"], "score": a.score,
                     "blocked": blocked, "signals": [s["name"] for s in a.signals]})

    res = summarise("Scam Shield rules (layer 2, offline)", args.set, rows)
    if args.set == "dev":
        res["notes"] = "Dev set was written alongside the rules, so it overstates accuracy. Trust the held-out set."
    out = HERE / "results" / f"scam_guard_{args.set}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"{res['name']} — {args.set} set")
    print(f"  scam scripts:   {res['n_scam']}   recall (blocked): {res['recall']:.1%}")
    print(f"  normal scripts: {res['n_legit']}   false-block rate: {res['false_block_rate']:.1%}")
    print(f"  misses: {res['misses'] or 'none'}")
    print(f"  false blocks: {res['false_blocks'] or 'none'}")
    print(f"  saved → {out.relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
