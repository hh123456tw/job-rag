"""票 43：替新的嵌入模型挑三個查無門檻（未指定公司、已指定公司、跨公司）：python -X utf8 eval/calibrate_gates.py e5-large|gemma-taide
bge-m3 的門檻是相似度的值，別的模型分數尺度不同，不能沿用。做法：只用調參題（30 題組 eval/questions.json、
新 20 題 eval/questions_real.json、跨公司 15 題 eval/questions_cross.json；獨立測試題與跨公司驗證題不碰），
每組各自找一個新模型的門檻，讓「擋／不擋」和 bge-m3 現行門檻的決定一致的題最多；同分取較低（與 stats.pick_threshold 相同）。
意思是：新模型版的拒答行為盡量照 bge-m3 版，不另外調鬆或調緊。需要 JOB_RAG_CORPUS、JOB_RAG_MODELS。
寫 eval/results_gates_<模型>.txt／.json；挑出的值要手動填進 retrieval.GATES[<模型>]。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
import app  # noqa: E402
import run_real  # noqa: E402
from job_rag import retrieval  # noqa: E402
from job_rag.evaluate import _asked  # noqa: E402

SETS = ("questions", "questions_real", "questions_cross")


def top_score(method, q, route):
    root = retrieval._root(None, "demo")
    if route == "跨公司":  # 與 app._cross_hits 相同的公司範圍；top＝這些公司全部段落的最高分
        names = set(retrieval.public_company_counts()) - {"綜合"}
        live = {n for _, n in app._company_buttons()} & names
        said = retrieval.mentioned_companies(q["question"]) & live
        cos = (said if len(said) >= 2 else live) or names
        pool, ranked = retrieval._rank_vector(root, method, q["question"], None)
        return max(sc for i, sc in ranked if pool[i]["company"] in cos)
    co = q.get("company") or retrieval.detect_company(q["question"])
    _, ranked = retrieval._rank_vector(root, method, _asked(q["question"], co), co)
    return ranked[0][1]


def pick_agree(bge, new, t_bge):
    """新模型門檻：讓 (new < t) == (bge < t_bge) 的題最多；候選＝相鄰新模型分數的中點與兩端；同分取較低。"""
    xs = sorted(set(new))
    cands = [xs[0] - 1e-3] + [(a + b) / 2 for a, b in zip(xs, xs[1:])] + [xs[-1] + 1e-3]
    agree = lambda t: sum((e < t) == (b < t_bge) for b, e in zip(bge, new))
    best = max(agree(t) for t in cands)
    return round(min(t for t in cands if agree(t) == best), 3), best


def main():
    out_file = ROOT / "eval" / f"results_gates_{NEW}"
    rows = []
    for s in SETS:
        for q in json.loads((ROOT / "eval" / f"{s}.json").read_text(encoding="utf-8"))["questions"]:
            r = run_real.route(q)
            grp = "跨公司" if r == "跨公司" else ("已指定公司" if r in ("公司頁內提問", "偵測到公司") else "未指定公司")
            rows.append({"set": s, "id": q["id"], "group": grp, "answerable": q["answerable"],
                         "bge-m3": top_score("bge-m3", q, r), NEW: top_score(NEW, q, r)})
    T, D, C = retrieval.GATES["bge-m3"]
    t_bge = {"未指定公司": T, "已指定公司": round(T - D, 3), "跨公司": C}
    picked = {}
    for g, tb in t_bge.items():
        rs = [r for r in rows if r["group"] == g] or [r for r in rows if r["group"] != "跨公司"]  # 組內沒有題（未指定公司常見）：改用全部非跨公司題對這個門檻的決定
        t, n = pick_agree([r["bge-m3"] for r in rs], [r[NEW] for r in rs], tb)
        picked[g] = {"n": len(rs), "fallback": not any(r["group"] == g for r in rows), "bge_threshold": tb, "new_threshold": t, "agree": n,
                     "new_blocked_answerable": [r["id"] for r in rs if r["answerable"] and r[NEW] < t],
                     "new_blocked_unanswerable": [r["id"] for r in rs if not r["answerable"] and r[NEW] < t],
                     "bge_blocked_answerable": [r["id"] for r in rs if r["answerable"] and r["bge-m3"] < tb],
                     "bge_blocked_unanswerable": [r["id"] for r in rs if not r["answerable"] and r["bge-m3"] < tb]}
    gates = (picked["未指定公司"]["new_threshold"], round(picked["未指定公司"]["new_threshold"] - picked["已指定公司"]["new_threshold"], 3),
             picked["跨公司"]["new_threshold"])
    out = {"sets": SETS, "picked": picked, "model": NEW, "gates": gates, "rows": rows}
    out_file.with_suffix(".json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    L = [f"{NEW}（models/{retrieval.MODELS[NEW][0]}）的查無門檻（票 43）。只用調參題：" + "、".join(f"eval/{s}.json" for s in SETS) + "；獨立測試題沒有用。",
         "挑法：每組找一個新模型的門檻，讓擋／不擋的決定和 bge-m3 現行門檻一致的題最多；同分取較低。", "",
         "組別　題數　bge-m3 門檻　新模型門檻　決定一致　新模型擋住（不可回答題／誤擋可回答題）　bge-m3 擋住（不可回答題／誤擋可回答題）"]
    for g, p in picked.items():
        j = lambda x: "、".join(x) or "無"
        L.append(f"{g}{'（組內沒有題，用全部非跨公司題）' if p['fallback'] else ''}　{p['n']}　{p['bge_threshold']:.3f}　{p['new_threshold']:.3f}　{p['agree']}/{p['n']}　"
                 f"{j(p['new_blocked_unanswerable'])}／{j(p['new_blocked_answerable'])}　{j(p['bge_blocked_unanswerable'])}／{j(p['bge_blocked_answerable'])}")
    L += ["", f"填進 retrieval.GATES[\"{NEW}\"] 的值：{gates}（未指定公司門檻, 已指定公司降多少, 跨公司門檻）",
          "限制：調參題少（未指定公司組只有幾題），門檻只能當方向；新模型的分數若擠在較窄的範圍，門檻差 0.01 影響就很大。"]
    text = "\n".join(L) + "\n"
    out_file.with_suffix(".txt").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    NEW = sys.argv[1] if len(sys.argv) > 1 else ""
    if NEW not in retrieval.GATES or NEW == "bge-m3":
        raise SystemExit(f"用法：calibrate_gates.py {'|'.join(m for m in retrieval.GATES if m != 'bge-m3')}")
    main()
