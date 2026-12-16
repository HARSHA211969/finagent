"""Automated regression suite.

  python evals/run_eval.py                      # active provider (LLM_PROVIDER), golden + holdout
  python evals/run_eval.py --provider none      # rules only (no LLM, free, deterministic)
  python evals/run_eval.py --provider ollama    # local model
  python evals/run_eval.py --compare            # table of the latest run per provider (for README)

Metrics
  extraction   field-level micro P/R/F1, per-field accuracy, noise rejection rate, false-rejection rate,
               auto-commit precision (fully-correct share of what skipped review), HITL routing recall
  ledger       idempotency (re-ingest adds nothing), cross-source duplicate caught, refund-link accuracy
  text-to-SQL  execution accuracy (value AND cited ids correct), on an oracle ledger (isolates SQL quality)
               and on the end-to-end ledger; mean attempts, self-correction rate
  ops          p50/p95 latency per message and per question, cost per 100 receipts
"""
import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
RESULTS = ROOT / "evals" / "results"

FIELDS = ["merchant", "gross_amount", "net_amount", "direction", "status", "txn_type", "reference_id",
          "original_reference_id", "txn_date", "category"]


def _setup_tmp_db():
    tmp = tempfile.mkdtemp(prefix="finagent_eval_")
    os.environ["DB_PATH"] = str(Path(tmp) / "ledger.sqlite")
    os.environ["CHECKPOINT_PATH"] = str(Path(tmp) / "ck.sqlite")


def _key(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def field_match(field, pred, exp):
    if exp is None:
        return pred in (None, "")
    if pred in (None, ""):
        return False
    if field in ("gross_amount", "net_amount"):
        return abs(float(pred) - float(exp)) < 0.01
    if field == "merchant":
        a, b = _key(pred), _key(exp)
        return a == b or (len(min(a, b, key=len)) >= 4 and (a in b or b in a))
    if field in ("reference_id", "original_reference_id"):
        return _key(pred) == _key(exp)
    return str(pred) == str(exp)


def pct(lat, q):
    if not lat:
        return None
    s = sorted(lat)
    return round(s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))] * 1000, 1)


# ---------------------------------------------------------------- extraction
def eval_extraction(items, provider):
    from finagent import config, llm
    from finagent.graphs import ingest_graph as g
    from finagent.schemas import RawMessage

    llm.METER.reset()
    tp = fp = fn = 0
    per_field = {f: [0, 0] for f in FIELDS}
    noise_total = noise_ok = txn_total = txn_as_noise = 0
    auto_total = auto_correct = review_expected = review_routed = 0
    latencies, failures, by_extractor = [], [], {}
    for it in items:
        exp = it["expected"]
        if exp is None or it.get("redelivery_of"):
            continue
        msg = RawMessage(source_message_id=f"eval:{it['id']}", source=it["source"], sender=it["sender"],
                         subject=it["subject"], received_at=datetime.fromisoformat(it["received_at"]), body=it["body"])
        t0 = time.time()
        s = {"msg": msg.model_dump(mode="json"), "provider": provider}
        s.update(g.normalize(s))
        s.update(g.rules_node(s))
        if g.after_rules(s) == "llm":
            s.update(g.llm_node(s))
        s.update(g.validate(s))
        latencies.append(time.time() - t0)
        by_extractor[s["extractor"]] = by_extractor.get(s["extractor"], 0) + 1
        pred = s["extraction"]
        routed_to_review = (not s.get("valid")) or s["confidence"] < config.REVIEW_THRESHOLD

        if not exp["is_transaction"]:
            noise_total += 1
            noise_ok += int(pred.get("is_transaction") is False)
            if pred.get("is_transaction") is not False:
                failures.append({"id": it["id"], "why": "noise accepted as transaction"})
            continue
        txn_total += 1
        if pred.get("is_transaction") is False:
            txn_as_noise += 1
            failures.append({"id": it["id"], "why": f"real transaction rejected as {pred.get('noise_type')}"})
        if exp.get("expect_review"):
            review_expected += 1
            review_routed += int(routed_to_review)
            if not routed_to_review:
                failures.append({"id": it["id"], "why": "ambiguous message auto-committed"})
        wrong = []
        for f in FIELDS:
            if f == "category" and exp["txn_type"] in ("refund", "cancellation"):
                continue  # set by reconciliation from the original payment, scored in the ledger section
            if exp.get("expect_review") and f in ("merchant", "category"):
                continue  # genuinely unknowable from the text
            e, p = exp.get(f), pred.get(f) if pred.get("is_transaction") else None
            ok = field_match(f, p, e)
            per_field[f][0] += int(ok)
            per_field[f][1] += 1
            if ok and e is not None:
                tp += 1
            elif not ok:
                if p not in (None, ""):
                    fp += 1
                if e is not None:
                    fn += 1
                wrong.append(f"{f}: {p!r} != {e!r}")
        if not routed_to_review and pred.get("is_transaction"):
            auto_total += 1
            auto_correct += int(not wrong)
            if wrong:
                failures.append({"id": it["id"], "why": "auto-committed with wrong fields", "fields": wrong})
        elif wrong and not exp.get("expect_review"):
            failures.append({"id": it["id"], "why": "sent to review", "fields": wrong})

    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    n = len(latencies)
    return {
        "messages": n,
        "field_precision": round(prec, 4), "field_recall": round(rec, 4),
        "field_f1": round(2 * prec * rec / (prec + rec), 4) if prec + rec else 0.0,
        "per_field_accuracy": {f: round(a / b, 3) for f, (a, b) in per_field.items() if b},
        "noise_rejection_rate": round(noise_ok / noise_total, 4) if noise_total else None,
        "false_rejection_rate": round(txn_as_noise / txn_total, 4) if txn_total else None,
        "auto_commit_precision": round(auto_correct / auto_total, 4) if auto_total else None,
        "auto_commit_share": round(auto_total / txn_total, 4) if txn_total else None,
        "hitl_routing_recall": round(review_routed / review_expected, 4) if review_expected else None,
        "p50_ms": pct(latencies, 0.5), "p95_ms": pct(latencies, 0.95),
        "llm_calls": llm.METER.calls, "tokens": llm.METER.prompt_tokens + llm.METER.completion_tokens,
        "cost_per_100_usd": round(llm.METER.cost_usd / n * 100, 4) if n else 0.0,
        "by_extractor": by_extractor, "failures": failures,
    }


# ---------------------------------------------------------------- ledger (end-to-end)
def build_e2e_ledger(provider):
    from finagent import db
    from finagent.graphs.ingest_graph import ingest
    from finagent.sources.golden import golden_messages
    db.init_db()
    db.reset_db()
    msgs = golden_messages()
    first = ingest(msgs, provider)
    second = ingest(msgs, provider)
    return first, second


def build_oracle_ledger():
    """Ledger built from ground truth (perfect extraction) to score text-to-SQL in isolation."""
    from finagent import db
    from finagent.schemas import Extraction, RawMessage, to_paise
    from finagent.sources.golden import golden_msg_id, load_golden
    db.init_db()
    db.reset_db()
    for it in sorted(load_golden()["messages"], key=lambda i: (i["received_at"], i["id"])):
        msg = RawMessage(source_message_id=golden_msg_id(it), source=it["source"], sender=it["sender"],
                         subject=it["subject"], received_at=datetime.fromisoformat(it["received_at"]), body=it["body"])
        if not db.save_message(msg):
            continue
        e = dict(it["expected"])
        if not e["is_transaction"] or e.pop("expect_review", False):
            continue
        ex = Extraction(**e, confidence_score=1.0)
        orig = None
        if ex.txn_type in ("refund", "cancellation"):
            orig = db.find_original(ex.original_reference_id, ex.merchant, ex.txn_date.isoformat(), to_paise(ex.net_amount))
        db.commit_transaction(msg.source_message_id, ex, "oracle", refund_of_txn_id=orig)


def golden_to_txn_ids():
    from finagent import db
    return {r["source_message_id"].split(":", 1)[1]: r["id"]
            for r in db.rows("SELECT id, source_message_id FROM transactions")}


def eval_ledger(first, second, golden):
    from finagent import db
    gid2txn = golden_to_txn_ids()
    dup = next(i["id"] for i in golden["messages"] if "cross_source_duplicate" in i["tags"])
    dup_outcome = db.rows("SELECT outcome FROM messages WHERE source_message_id = ?", (f"golden:{dup}",))[0]["outcome"]
    links_ok = links_total = 0
    wrong_links = []
    by_ref = {}
    for i in golden["messages"]:
        e = i["expected"]
        if e and e.get("is_transaction") and e.get("reference_id"):
            by_ref[_key(e["reference_id"])] = i["id"]
    for i in golden["messages"]:
        e = i["expected"]
        if not e or e.get("txn_type") not in ("refund", "cancellation"):
            continue
        links_total += 1
        want_gid = by_ref.get(_key(e.get("original_reference_id")))
        want = gid2txn.get(want_gid) if want_gid else None
        got = db.rows("SELECT refund_of_txn_id FROM transactions WHERE source_message_id = ?", (f"golden:{i['id']}",))
        got = got[0]["refund_of_txn_id"] if got else "missing"
        links_ok += int(got == want)
        if got != want:
            wrong_links.append({"id": i["id"], "linked_to": got, "expected": want})
    return {"committed": first["committed"], "pending_review": first["pending_review"], "noise": first["noise"],
            "duplicates_caught": first["duplicate"], "cross_source_duplicate_caught": dup_outcome == "duplicate",
            "idempotent_rerun": second["already_seen"] == second["received"] and second["committed"] == 0,
            "refund_link_accuracy": round(links_ok / links_total, 4) if links_total else None,
            "wrong_links": wrong_links}


# ---------------------------------------------------------------- text-to-SQL
def eval_sql(golden, provider, label):
    from finagent.graphs.query_graph import run_query
    gid2txn = golden_to_txn_ids()
    rows, lat = [], []
    for q in golden["sql_questions"]:
        t0 = time.time()
        try:
            a = run_query(q["question"], provider=provider)
        except Exception as e:  # provider error (rate limit, network): not the model's fault -> reported separately
            rows.append({"id": q["id"], "ok": False, "errored": True, "error": str(e)[:200]})
            continue
        lat.append(time.time() - t0)
        want_ids = sorted(gid2txn[g] for g in q["expected_ids"] if g in gid2txn)
        value_ok = a.value is not None and abs(float(a.value) - q["expected_value"]) <= max(0.5, 0.001 * abs(q["expected_value"]))
        ids_ok = sorted(a.transaction_ids) == want_ids
        group_ok = True
        if q.get("expected_group"):
            group_ok = bool(a.groups) and a.groups[0]["group"] == q["expected_group"]
        rows.append({"id": q["id"], "ok": a.ok and value_ok and ids_ok and group_ok, "value_ok": value_ok,
                     "ids_ok": ids_ok, "group_ok": group_ok, "value": a.value, "expected": q["expected_value"],
                     "attempts": a.attempts, "sql": a.sql, "errors": a.errors})
    done = [r for r in rows if "attempts" in r]
    errored = len(rows) - len(done)
    if errored:
        print(f"  ! {errored} question(s) on the {label} ledger hit provider errors (e.g. 429); "
              f"accuracy is over the {len(done)} answered. Re-run later with --sql-only.")
    return {"ledger": label, "questions": len(rows), "answered": len(done), "provider_errors": errored,
            "execution_accuracy": round(sum(r["ok"] for r in done) / len(done), 4) if done else None,
            "value_accuracy": round(sum(r.get("value_ok", False) for r in done) / len(done), 4) if done else None,
            "mean_attempts": round(statistics.mean(r["attempts"] for r in done), 2) if done else None,
            "self_corrected": sum(1 for r in done if r["attempts"] > 1 and r["ok"]),
            "p50_ms": pct(lat, 0.5), "p95_ms": pct(lat, 0.95), "details": rows}


# ---------------------------------------------------------------- report
def model_label(provider):
    from finagent import config
    if provider == "none":
        return "rules only"
    p = config.PROVIDERS[provider]
    return f"{provider}: {p['extract_model']} / {p['sql_model']}"


def to_markdown(r):
    ex, ho, led = r["extraction"]["golden"], r["extraction"].get("holdout"), r["ledger"]
    lines = [f"## Eval: {r['label']}  ({r['timestamp']})", "", "| Metric | Golden | Holdout |", "|---|---|---|"]
    for k, name in [("field_f1", "Extraction field F1"), ("noise_rejection_rate", "Noise rejection rate"),
                    ("false_rejection_rate", "Real txns rejected as noise"),
                    ("auto_commit_precision", "Auto-commit precision"), ("auto_commit_share", "Auto-commit share"),
                    ("hitl_routing_recall", "Ambiguous → review"), ("p95_ms", "p95 latency / message (ms)"),
                    ("cost_per_100_usd", "Cost per 100 receipts (USD)")]:
        lines.append(f"| {name} | {ex.get(k)} | {ho.get(k) if ho else '–'} |")
    lines += ["", f"Ledger: idempotent re-run **{led['idempotent_rerun']}**, cross-source duplicate caught "
                  f"**{led['cross_source_duplicate_caught']}**, refund-link accuracy **{led['refund_link_accuracy']}**"]
    for s in r.get("sql", []):
        lines.append(f"Text-to-SQL ({s['ledger']} ledger): execution accuracy **{s['execution_accuracy']}** "
                     f"({s.get('answered', s['questions'])}/{s['questions']} answered), "
                     f"mean attempts {s['mean_attempts']}, self-corrected {s['self_corrected']}, p95 {s['p95_ms']} ms")
    return "\n".join(lines)


def compare():
    latest, sql_latest = {}, {}
    for f in sorted(RESULTS.glob("*.json")):
        r = json.loads(f.read_text())
        if r.get("sql_only"):
            for s_ in r["sql"]:
                sql_latest.setdefault(r["provider"], {})[s_["ledger"]] = s_
        else:
            latest[r["provider"]] = r
            for s_ in r.get("sql", []):
                sql_latest.setdefault(r["provider"], {})[s_["ledger"]] = s_
    if not latest:
        print("No results yet. Run the eval first.")
        return
    hdr = ("| Setup | Field F1 (golden / holdout) | Noise rejection | Auto-commit precision | Text-to-SQL exec acc "
           "(oracle / e2e) | p95 ms / msg | Cost / 100 receipts |")
    print(hdr)
    print("|" + "---|" * 7)
    for r in latest.values():
        g, h = r["extraction"]["golden"], r["extraction"].get("holdout") or {}
        sql = {k: (f"{v['execution_accuracy']}" + (f" ({v['answered']}/{v['questions']})" if v.get('provider_errors') else ""))
               for k, v in sql_latest.get(r["provider"], {}).items()}
        print(f"| {r['label']} | {g['field_f1']} / {h.get('field_f1', '–')} | {g['noise_rejection_rate']} | "
              f"{g['auto_commit_precision']} | {sql.get('oracle', '–')} / {sql.get('e2e', '–')} | {g['p95_ms']} | "
              f"${g['cost_per_100_usd']} |")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default=None, help="none | cloud | ollama (default: LLM_PROVIDER)")
    ap.add_argument("--skip-sql", action="store_true")
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--sql-only", choices=["oracle", "e2e", "both"], help="only re-run text-to-SQL (e.g. after a 429)")
    ap.add_argument("--fail-under", type=float, default=None, help="exit 1 if golden field F1 is below this (CI)")
    a = ap.parse_args()
    if a.compare:
        compare()
        return
    _setup_tmp_db()
    from finagent import config, db, llm
    from finagent.sources.golden import load_golden
    provider = a.provider or config.DEFAULT_PROVIDER
    llm.set_provider(provider)
    db.init_db()
    golden = load_golden()
    holdout = json.loads((ROOT / "evals" / "holdout_set.json").read_text())

    if a.sql_only:
        if not llm.available(provider):
            sys.exit(f"provider {provider} has no LLM configured")
        report = {"provider": provider, "label": model_label(provider), "sql_only": True,
                  "timestamp": datetime.now().isoformat(timespec="seconds"), "sql": []}
        if a.sql_only in ("e2e", "both"):
            build_e2e_ledger(provider)
            report["sql"].append(eval_sql(golden, provider, "e2e"))
        if a.sql_only in ("oracle", "both"):
            build_oracle_ledger()
            report["sql"].append(eval_sql(golden, provider, "oracle"))
        RESULTS.mkdir(parents=True, exist_ok=True)
        stem = f"{provider}_sql_{datetime.now():%Y%m%d_%H%M%S}"
        (RESULTS / f"{stem}.json").write_text(json.dumps(report, indent=2, default=str))
        for s_ in report["sql"]:
            print(f"Text-to-SQL ({s_['ledger']}): execution accuracy {s_['execution_accuracy']} "
                  f"({s_['answered']}/{s_['questions']} answered), mean attempts {s_['mean_attempts']}")
            for d in s_["details"]:
                if not d.get("ok"):
                    print(f"   {d['id']}: value {d.get('value')} vs {d.get('expected')}, ids_ok={d.get('ids_ok')} "
                          f"{d.get('error', '')}")
        return

    print(f"Evaluating with provider={provider} ...")
    report = {"provider": provider, "label": model_label(provider), "timestamp": datetime.now().isoformat(timespec="seconds"),
              "review_threshold": config.REVIEW_THRESHOLD,
              "extraction": {"golden": eval_extraction(golden["messages"], provider),
                             "holdout": eval_extraction(holdout["messages"], provider)}}
    first, second = build_e2e_ledger(provider)
    report["ledger"] = eval_ledger(first, second, golden)
    report["sql"] = []
    if not a.skip_sql and llm.available(provider):
        report["sql"].append(eval_sql(golden, provider, "e2e"))
        build_oracle_ledger()
        report["sql"].append(eval_sql(golden, provider, "oracle"))
    elif not a.skip_sql:
        print("(text-to-SQL skipped: provider has no LLM configured)")

    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = f"{provider}_{datetime.now():%Y%m%d_%H%M%S}"
    (RESULTS / f"{stem}.json").write_text(json.dumps(report, indent=2, default=str))
    md = to_markdown(report)
    (RESULTS / f"{stem}.md").write_text(md + "\n")
    print(md)
    fails = report["extraction"]["golden"]["failures"]
    if fails:
        print(f"\n{len(fails)} golden extraction issues (see {stem}.json for all):")
        for f in fails[:8]:
            print("  -", f)
    if a.fail_under is not None and report["extraction"]["golden"]["field_f1"] < a.fail_under:
        sys.exit(1)


if __name__ == "__main__":
    main()
