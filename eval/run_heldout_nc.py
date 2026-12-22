"""非中國模型版本（票 43）：獨立測試題的答案層重測，流程與 DeepSeek 版相同，只換模型與輸出檔名（舊結果不動）。四個階段：
  answers   對主服務實跑一次（同 run_heldout_answers.py），寫 eval/results_heldout_answers_nc.json
  contexts  向主服務重取段落並比對出處（同 run_heldout_ragas.py contexts），寫 eval/results_heldout_answers_nc_v2.json
  score     Claude Sonnet 5.5 當 RAGAS 評審（同 run_ragas_gpt.py --judge sonnet；要用 .venv-ragas 的 python），進度 dist/logs/ragas_sonnet_nc_progress.json
  report    寫 eval/results_heldout_nc.txt／.json，並和 DeepSeek 版（eval/results_ragas_sonnet.json）並列
主服務要用非中國模型啟動，例如：
  set "JOB_RAG_EMBED=gemma-taide" & set "JOB_RAG_LLM=ollama" & set "JOB_RAG_OLLAMA_MODEL=gemma3-taide-12b" & set "JOB_RAG_PORT=5001" & python -X utf8 app.py
python -X utf8 eval/run_heldout_nc.py answers|contexts|report [--base http://127.0.0.1:5001] [--model 名稱] [--tag nc2 --prompt gemma2]
.venv-ragas/Scripts/python -X utf8 eval/run_heldout_nc.py score [--workers 6]
RAGAS 的嵌入沿用本機 bge-m3（ragas_judge._embed_fn），和舊版同一把尺：它只是評分工具，不是交付系統的一部分。"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
TAG = "nc"  # --tag：nc 是第一輪，nc2 是第二輪（調參後的設定）；各寫各的檔，第一輪的結果不動


def _paths(tag):
    global SRC, V2, PROG, OUT, TAG
    TAG = tag
    SRC = ROOT / f"eval/results_heldout_answers_{tag}.json"
    V2 = ROOT / f"eval/results_heldout_answers_{tag}_v2.json"
    PROG = ROOT / f"dist/logs/ragas_sonnet_{tag}_progress.json"
    OUT = ROOT / f"eval/results_heldout_{tag}"


_paths(TAG)
OLD = ROOT / "eval/results_ragas_sonnet.json"
OLD_ROWS = ROOT / "eval/results_heldout_answers_v2.json"  # DeepSeek＋bge-m3 版的答案（同一份題組）
NOT_FOUND = "查無"
METRICS = ("faithfulness", "answer_relevancy")
# 人工讀答案後寫（2026-12-22，只讀了下面列的題；是推論，不是評審的原話）
MANUALS = {"nc": {
    "不可回答題給了答案的 11 題": "9 題實際上是拒答，只是沒照提示只回「查無」兩字（g010、g011、g021、g022、g032、g033、g043、g087、g099）；"
        "g100 每家都寫「沒有提到」，開頭卻寫「以下是每週只上四天班的公司」，前後矛盾；g044 說神通資訊「提供員工生育補助」，沒有回語料核對，可能無依據。"
        "照字面規則（只回查無才算拒答）是 5/18；把語意上的拒答也算進去約 14/18。DeepSeek 版的 17/18 是照字面規則算的。",
    "生成失敗的 7 題": "g008 直接呼叫 Ollama 重跑：同兩句話一直重複，直到上下文 8192 token 用滿（finish_reason=length，輸出 6515 token）。"
        "g020、g048、g062、g065 同樣是評估程式等 90 秒沒回應，推測是同樣的重複輸出（沒有逐題重跑）。g055、g072 引用了不存在的段落編號（g055 一路編到 [175]），被引用檢查擋下。",
    "忠實度低的題（只看了 g038、g026）": "g038 同一句話對 5 個段落各重寫一次，還把兩件事（MiEcoMatrix 與 MiCart）混成一句；"
        "g026 在段落之外加了一般常識（招募、績效、薪資…）。其餘 27 題沒有逐題看。",
}, "nc2": {
    "不可回答題給了答案的 7 題": "7 題都說資料沒有提到（語意上是拒答），但沒有照規定只回「查無」。加上照規定拒答的 8 題，語意上的拒答是 15/18；"
        "其餘 3 題是生成失敗（g032、g100 用完輸出上限，g044 引用不存在的段落），被擋下，沒有給出假答案。",
    "生成失敗的 5 題": "g068、g091 是 Ollama 連不上自己的 llama-server（server.log：connectex 逾時）而回 HTTP 500，模型沒有產出；獨立測試題只跑一次，所以沒有重跑，算失敗。g032、g100、g044 見上一條。",
    "附了引用但內容錯（看了忠實度低於 0.5 的 10 題，其中 g028、g062、g030、g075 對過段落）": "g028 段落 [1] 說講多 Agent 協作的是王麒詳，答案寫成馬正維；g062 引用的段落 [1] 沒有提到智慧牧羊犬，答案卻把別的獎寫成它的；"
        "g075 把資安監控等不相關的職缺列成車聯網職缺，又漏掉段落 [1] 的正確職缺；g030 只說「有」，沒有列出職缺。沒附引用變少，不代表引用都對。",
    "沒附引用的 7 題": "g053 寫成 [2,3]，計數只認 [2] 這種寫法，所以算沒附引用；app 的引用檢查也不會檢查 [2,3] 這種寫法。其餘 6 題真的沒附。",
}}


def answers(a):
    import run_answers
    run_answers.OUT, run_answers.SETS = SRC, ("questions_heldout",)
    sys.argv = [sys.argv[0], "--base", a.base, "--max-calls", "120"]
    return run_answers.main()


def contexts(a):
    import run_heldout_ragas as h
    h.SRC, h.V2 = SRC, V2
    h.contexts(a)
    d = json.loads(V2.read_text(encoding="utf-8"))
    d["note"] = (f"單次執行；答案由 {a.model} 產生（本機 Ollama，JOB_RAG_PROMPT={a.prompt}），檢索 {a.embed}，可能隨機。"
                 "contexts 由 /api/search 重取並與該次答案的出處比對。")
    d["generator"], d["embed"], d["prompt"] = a.model, a.embed, a.prompt
    V2.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _items():
    return [("held", r["id"], r["question"], r["answer"], r["contexts"]) for r in json.loads(V2.read_text(encoding="utf-8"))["rows"]
            if r["answerable"] and r["answer_status"] == "ok" and r["answer"].strip() != NOT_FOUND and r["contexts"]]


def score(a):
    import run_ragas_gpt as g
    g.JUDGE, g.items, g.prog_file = "sonnet", _items, lambda: PROG
    a.limit = 0
    g.score(a)


def _side(rows):
    """答案層的計數：可回答題被門檻擋、回查無、有答案但沒附 [n] 引用；不可回答題拒答。"""
    import re
    ans = [r for r in rows if r["answerable"]]
    un = [r for r in rows if not r["answerable"]]
    said = [r for r in ans if r["answer_status"] == "ok" and (r["answer"] or "").strip() != NOT_FOUND]
    refused = lambda r: r["answer_status"] == "skipped_low" or (r["answer_status"] == "ok" and (r["answer"] or "").strip() == NOT_FOUND)
    return {"gated": [r["id"] for r in ans if r["answer_status"] == "skipped_low"],
            "model_not_found": [r["id"] for r in ans if r["answer_status"] == "ok" and r["answer"].strip() == NOT_FOUND],
            "answer_failed": [r["id"] for r in ans if r["answer_status"] not in ("ok", "skipped_low")],
            "answered": len(said), "uncited": [r["id"] for r in said if not re.search(r"\[\d{1,3}\]", r["answer"])],
            "unanswerable_refused": f"{sum(map(refused, un))}/{len(un)}",
            "unanswerable_failed": [r["id"] for r in un if r["answer_status"] not in ("ok", "skipped_low")],
            "unanswerable_answered": [r["id"] for r in un if r["answer_status"] == "ok" and (r["answer"] or "").strip() != NOT_FOUND]}


def report(a):
    from run_ragas_gpt import _boot
    MANUAL = MANUALS.get(TAG, {})
    rows = json.loads(V2.read_text(encoding="utf-8"))
    gen, embed = rows.get("generator", "?"), rows.get("embed", "?")
    rows = rows["rows"]
    prog = json.loads(PROG.read_text(encoding="utf-8"))["rows"] if PROG.exists() else {}
    ans = [r for r in rows if r["answerable"]]
    un = [r for r in rows if not r["answerable"]]
    todo = _items()
    per = [{"id": i, "question": q, **{m: prog.get(f"held:{i}", {}).get(m) for m in METRICS}, "error": prog.get(f"held:{i}", {}).get("error")}
           for _, i, q, *_ in todo]
    stat = {}
    for m in METRICS:
        xs = [p[m] for p in per if isinstance(p[m], (int, float))]
        stat[m] = {"n": len(xs), "mean": sum(xs) / len(xs) if xs else None, "ci95": _boot(xs) if len(xs) > 1 else None}
    old = json.loads(OLD.read_text(encoding="utf-8"))["sets"]["held"]
    side, old_side = _side(rows), _side(json.loads(OLD_ROWS.read_text(encoding="utf-8"))["rows"])
    out = {"generator": gen, "embed": embed, "judge": "Claude Sonnet 5.5（claude -p）", "judge_embed": "bge-m3（評分工具，與舊版同一把尺）",
           "n_answerable": len(ans), "n_scored": len(todo),
           **side, "old_side": old_side,
           "context_mismatch": [r["id"] for r in ans if r["answer_status"] == "ok" and r["answer"].strip() != NOT_FOUND and not r["contexts"]],
           "judge_failed": [p["id"] for p in per if p["error"]], "stats": stat, "manual": MANUAL,
           "old": {m: {"n": old[m]["n"], "mean": old[m]["mean"]} for m in METRICS}, "per_question": per}
    OUT.with_suffix(".json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    f = lambda x: "-" if x is None else f"{x:.3f}"
    j = lambda x: "、".join(x) or "無"
    L = [f"獨立測試題答案層（非中國模型版本）：生成 {gen}；檢索 {embed}；評審 {out['judge']}；評審嵌入 {out['judge_embed']}",
         f"可回答題 {len(ans)} 題：送評 {len(todo)} 題；被查無門檻擋住 {len(out['gated'])} 題（{j(out['gated'])}）；生成回查無 {len(out['model_not_found'])} 題（{j(out['model_not_found'])}）；"
         f"生成失敗 {len(out['answer_failed'])} 題（{j(out['answer_failed'])}）；段落重取對不上 {len(out['context_mismatch'])} 題；評審失敗 {len(out['judge_failed'])} 題（{j(out['judge_failed'])}）。",
         f"不可回答題拒答（被門檻擋住或回查無）{out['unanswerable_refused']}；給了答案 {len(out['unanswerable_answered'])} 題（{j(out['unanswerable_answered'])}）；生成失敗 {len(out['unanswerable_failed'])} 題（{j(out['unanswerable_failed'])}）。",
         f"有答案的可回答題 {out['answered']} 題中，沒附 [n] 引用編號 {len(out['uncited'])} 題（{j(out['uncited'])}）。",
         f"對照 DeepSeek＋bge-m3 版：被門檻擋住 {len(old_side['gated'])}、回查無 {len(old_side['model_not_found'])}、生成失敗 {len(old_side['answer_failed'])}、"
         f"不可回答題拒答 {old_side['unanswerable_refused']}、有答案 {old_side['answered']} 題中沒附引用 {len(old_side['uncited'])} 題。", ""]
    for m, lab in (("faithfulness", "忠實度"), ("answer_relevancy", "答案相關性")):
        s, o = stat[m], out["old"][m]
        L.append(f"{lab}：平均 {f(s['mean'])}（{s['n']} 題）" + (f"；95% 區間 {s['ci95'][0]:.3f}–{s['ci95'][1]:.3f}" if s["ci95"] else "")
                 + f"；DeepSeek＋bge-m3 版 {f(o['mean'])}（{o['n']} 題）")
    L += ["", "## 人工讀過的題（推論）"] + [f"{k}：{v}" for k, v in MANUAL.items()]
    L += ["", "題號 忠實度 答案相關性 備註"] + [f"{p['id']} {f(p['faithfulness'])} {f(p['answer_relevancy'])} {p['error'] or ''}" for p in per]
    L += ["", "## 限制", "生成與評審都只跑一次，輸出有隨機性。送評的題和舊版不完全相同（門檻與檢索換了，擋住的題不同），平均不是同一批題的配對比較。"
          "題目由 GPT 單一模型出、金標未經人工確認。"]
    OUT.with_suffix(".txt").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[:8]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["answers", "contexts", "score", "report"])
    ap.add_argument("--base", default="http://127.0.0.1:5001")
    ap.add_argument("--model", default="?")
    ap.add_argument("--embed", default="embeddinggemma-GTAIDE-300m-2605")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--tag", default="nc", choices=["nc", "nc2"])
    ap.add_argument("--prompt", default="default", help="主服務用的 JOB_RAG_PROMPT，只寫進結果檔的說明")
    a = ap.parse_args()
    _paths(a.tag)
    sys.exit({"answers": answers, "contexts": contexts, "score": score, "report": report}[a.phase](a))
