"""非中國模型版本（票 43）：獨立測試題「走一般檢索的可回答題」，三個嵌入模型同一天、同一份語料並排比：
bge-m3（舊，BAAI）、multilingual-e5-large（intfloat）、embeddinggemma-GTAIDE-300m-2605（TAIDE）。python -X utf8 eval/run_heldout_embed.py
量法與 eval/run_heldout_methods.py 的 bge-m3 那一行相同：公司名自動偵測開、去重開；名次最多看到 DEPTH；不套查無門檻；不呼叫 LLM。
需要 JOB_RAG_CORPUS、JOB_RAG_MODELS（含三個模型）。寫 eval/results_heldout_embed.txt／.json。"""
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
import run_real  # noqa: E402
from job_rag import retrieval  # noqa: E402
from job_rag.evaluate import DEPTH, hit_rank, metrics, questions_digest  # noqa: E402
from job_rag.stats import metric_interval, paired_metric_interval, verdict  # noqa: E402

QFILE = ROOT / "eval" / "questions_heldout.json"
OUT = ROOT / "eval" / "results_heldout_embed"
METHODS = ("bge-m3", "e5-large", "gemma-taide")
NEW = METHODS[1:]
KINDS = ("hit@1", "hit@3", "hit@5", "mrr")


def main():
    qs = json.loads(QFILE.read_bytes().decode("utf-8"))["questions"]
    plain = [q for q in qs if q["answerable"] and run_real.route(q) != "跨公司"]
    ranks = {m: {} for m in METHODS}
    for q in plain:
        co = q.get("company") or retrieval.detect_company(q["question"])
        for m in METHODS:
            ranks[m][q["id"]] = hit_rank(retrieval.search(q["question"], method=m, company=co, k=DEPTH, gate=False, dedupe=True), q["gold"])
    ids = [q["id"] for q in plain]
    r = {m: [ranks[m][i] for i in ids] for m in METHODS}
    out = {"date": datetime.date.today().isoformat(), "digest": questions_digest(qs), "n": len(plain), "depth": DEPTH, "ranks": ranks,
           "methods": {m: {**{k: metrics(r[m])[k] for k in KINDS}, "ci": {k: list(metric_interval(r[m], k)) for k in KINDS}} for m in METHODS},
           "diff": {m: {k: {"diff": metrics(r[m])[k] - metrics(r["bge-m3"])[k], "ci": list(paired_metric_interval(r[m], r["bge-m3"], k))}
                        for k in ("hit@3", "mrr")} for m in NEW},
           "better": {m: [i for i in ids if (ranks[m][i] or 99) < (ranks["bge-m3"][i] or 99)] for m in NEW},
           "worse": {m: [i for i in ids if (ranks[m][i] or 99) > (ranks["bge-m3"][i] or 99)] for m in NEW}}
    OUT.with_suffix(".json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    L = [f"獨立測試題：三個嵌入模型的檢索比較。題檔 eval/questions_heldout.json（摘要 {out['digest'][:16]}）；量測日期 {out['date']}。",
         f"只算走一般檢索的可回答題 {out['n']} 題。公司名自動偵測開、去重開；名次最多看到 {DEPTH}；不套查無門檻。", "",
         "找法　Hit@1　Hit@3　Hit@5　MRR（方括號＝題目重抽的 95% 區間）"]
    for m, v in out["methods"].items():
        L.append(f"{m}　" + "　".join(f"{v[k]:.3f} [{v['ci'][k][0]:.3f}, {v['ci'][k][1]:.3f}]" for k in KINDS))
    for m in NEW:
        L += ["", f"== {m} 減 bge-m3（同一批重抽的題目）=="]
        for k, lab in (("hit@3", "Hit@3"), ("mrr", "MRR")):
            d = out["diff"][m][k]
            L.append(f"{lab}：{d['diff']:+.3f}，95% 區間 [{d['ci'][0]:+.3f}, {d['ci'][1]:+.3f}]。{verdict(tuple(d['ci']))}。")
        b, w = out["better"][m], out["worse"][m]
        L.append(f"名次變前 {len(b)} 題（{'、'.join(b) or '無'}）；變後 {len(w)} 題（{'、'.join(w) or '無'}）；其餘相同。")
    L += ["", "== 限制 ==", "題目由 GPT 單一模型出、金標未經人工確認；題數少，區間寬。"]
    text = "\n".join(L) + "\n"
    OUT.with_suffix(".txt").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
