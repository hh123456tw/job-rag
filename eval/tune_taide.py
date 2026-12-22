"""票 43 第二輪：TAIDE 回答的生成參數與提示詞只在調參題組（questions、questions_real、questions_cross，共 65 題）上比較。
獨立測試題（questions_heldout）不在這裡用；選定的設定由 run_heldout_nc.py 在獨立測試題只跑一次。
  setup              每組設定建一個 Ollama 模型（FROM gemma3-taide-12b，只改 PARAMETER；共用同一份權重，不多佔磁碟）
  answers [--config] 在本行程內用 Flask test client 打 /api/answer（與網站同一套流程：公司偵測、門檻、跨公司），每題寫完就存
  score [--config]   Claude Sonnet 5.5 評忠實度與答案相關性（要用 .venv-ragas 的 python），進度 dist/logs/ragas_sonnet_tune_progress.json
  report             寫 eval/results_tune_taide.txt／.json
python -X utf8 eval/tune_taide.py setup|answers|report [--config r1,g03]
.venv-ragas/Scripts/python -X utf8 eval/tune_taide.py score --config g03 [--workers 6]"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
SETS = ("questions", "questions_real", "questions_cross")
OUT = ROOT / "eval/results_tune_taide"
PROG = ROOT / "dist/logs/ragas_sonnet_tune_progress.json"
CTX = ROOT / "dist/logs/tune_taide_contexts.json"  # 送進生成的段落，只給評審用；語料不進 git，所以不寫進結果檔
BASE = "gemma3-taide-12b"  # scripts/Modelfile.gemma3-taide 建的模型：temperature 0.1、top_k 64、top_p 0.95、num_ctx 8192
NOT_FOUND = "查無"
# 名稱 -> (提示詞 JOB_RAG_PROMPT, 覆寫的 PARAMETER)。r1 就是第一輪的設定。
CONFIGS = {
    "r1": ("default", {}),
    "r1-cap": ("default", {"repeat_penalty": 1.1, "num_predict": 1536}),
    "g01": ("gemma", {"temperature": 0.1, "repeat_penalty": 1.1, "num_predict": 1536}),
    "g03": ("gemma", {"temperature": 0.3, "repeat_penalty": 1.1, "num_predict": 1536}),
    "g03-norp": ("gemma", {"temperature": 0.3, "num_predict": 1536}),
    "g07": ("gemma", {"temperature": 0.7, "repeat_penalty": 1.1, "num_predict": 1536}),
    "g10": ("gemma", {"temperature": 1.0, "repeat_penalty": 1.1, "num_predict": 1536}),
    # gemma2：看過上面 g 組的調參題輸出後改的提示詞（見 job_rag/answer.py GEMMA2）
    "h01": ("gemma2", {"temperature": 0.1, "repeat_penalty": 1.1, "num_predict": 1536}),
    "h03": ("gemma2", {"temperature": 0.3, "repeat_penalty": 1.1, "num_predict": 1536}),
    "h07": ("gemma2", {"temperature": 0.7, "repeat_penalty": 1.1, "num_predict": 1536}),
}
INFRA = "HTTP 500"  # Ollama 連不上自己的 llama-server（server.log：connectex 逾時），模型沒有產出；調參時重跑這種列，獨立測試題不重跑、算失敗


def model_name(cfg):  # 參數相同的設定共用一個 Ollama 模型
    params = CONFIGS[cfg][1]
    return BASE if not params else f"{BASE}-tune-" + "-".join(f"{k}{v}" for k, v in params.items())


def _pick(a):
    names = a.config.split(",") if a.config else list(CONFIGS)
    if bad := [n for n in names if n not in CONFIGS]:
        raise SystemExit(f"沒有這些設定：{bad}；可用 {list(CONFIGS)}")
    return names


def setup(a):
    for cfg in _pick(a):
        if not CONFIGS[cfg][1]:
            continue
        mf = f"FROM {BASE}\n" + "".join(f"PARAMETER {k} {v}\n" for k, v in CONFIGS[cfg][1].items())
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "Modelfile").write_text(mf, encoding="utf-8")
            r = subprocess.run(["ollama", "create", model_name(cfg), "-f", str(Path(d) / "Modelfile")], capture_output=True, text=True)
        print(cfg, model_name(cfg), "ok" if r.returncode == 0 else r.stderr[-300:])
        if r.returncode:
            return 1


def _load():
    return json.loads(OUT.with_suffix(".json").read_text(encoding="utf-8")) if OUT.with_suffix(".json").exists() else {"rows": {}}


def _ctx():
    return json.loads(CTX.read_text(encoding="utf-8")) if CTX.exists() else {}


def answers(a):
    os.environ.update(JOB_RAG_EMBED="gemma-taide", JOB_RAG_LLM="ollama")  # 要在 import app 之前設：檢索模型在 import 時決定
    import app as web
    from job_rag.answer import format_source
    web._unlimited = lambda mode: True  # 本機評估不受每小時上限
    seen = {}
    real = web.answer

    def rec(q, hits, **kw):  # 記下真正送進生成的段落，評忠實度用
        seen["hits"] = hits
        return real(q, hits, **kw)
    web.answer = rec
    client = web.app.test_client()
    data, ctx = _load(), _ctx()
    for cfg in _pick(a):
        prompt, _ = CONFIGS[cfg]
        os.environ.update(JOB_RAG_PROMPT=prompt, JOB_RAG_OLLAMA_MODEL=model_name(cfg))
        for name in SETS:
            for q in json.loads((ROOT / "eval" / f"{name}.json").read_text(encoding="utf-8"))["questions"]:
                key = f"{cfg}:{name}:{q['id']}"
                old = data["rows"].get(key)
                if old and INFRA not in (old["error"] or ""):
                    continue
                seen.clear()
                t0 = time.perf_counter()
                r = client.get("/api/answer", query_string={"q": q["question"], "company": q.get("company") or ""}).get_json()
                st = {"ok": "ok", "low": "skipped_low"}.get(r.get("status"), "error")
                hits = seen.get("hits") or []
                data["rows"][key] = {"config": cfg, "set": name, "id": q["id"], "question": q["question"], "answerable": q["answerable"],
                                     "answer_status": st, "answer": r.get("answer"), "error": r.get("message") if st == "error" else None,
                                     "seconds": round(time.perf_counter() - t0, 1), "infra_retries": old.get("infra_retries", 0) + 1 if old else 0}
                ctx[key] = [format_source(i, h) for i, h in enumerate(hits, 1)] if st == "ok" else []
                CTX.parent.mkdir(parents=True, exist_ok=True)
                CTX.write_text(json.dumps(ctx, ensure_ascii=False), encoding="utf-8")
                OUT.with_suffix(".json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
                print(key, st, data["rows"][key]["seconds"], flush=True)


def _items(cfgs):
    ctx = _ctx()
    return [(f"{r['config']}:{r['set']}", r["id"], r["question"], r["answer"], ctx.get(k, [])) for k, r in _load()["rows"].items()
            if r["config"] in cfgs and r["answerable"] and r["answer_status"] == "ok" and r["answer"].strip() != NOT_FOUND]


def score(a):
    import run_ragas_gpt as g
    cfgs = _pick(a)
    g.JUDGE, g.items, g.prog_file = "sonnet", lambda: _items(cfgs), lambda: PROG
    a.limit = 0
    g.score(a)


def report(a):
    from run_heldout_nc import _side
    data = _load()
    for r in data["rows"].values():  # 與 answer.py 相同：「查無。」算查無
        if r["answer"] and r["answer"].rstrip("。.！! ") == NOT_FOUND:
            r["answer"] = NOT_FOUND
    prog = json.loads(PROG.read_text(encoding="utf-8"))["rows"] if PROG.exists() else {}
    out, L = {}, ["調參題組 65 題（questions 30、questions_real 20、questions_cross 15）；檢索 embeddinggemma-GTAIDE；生成 Gemma-3-TAIDE-12b Q4_K_M（本機 Ollama）；"
                  "評審 Claude Sonnet 5.5；每組只跑一次。",
                  "Ollama 連不上自己的 llama-server 而回 HTTP 500 的題重跑過（模型沒有產出），其餘的題沒有重跑。忠實度是 - 的組沒有送評。",
                  "選定 h01：沒附引用只剩 2 題；和 h03 比，忠實度相近（差距在雜訊內），答案相關性、生成失敗、拒答較好。拒答在每一組都沒有解決。", "",
                  "設定 提示詞 參數 | 生成失敗 | 有答案 沒附引用 | 不可回答題拒答 | 忠實度(題數) | 答案相關性 | 平均秒數"]
    for cfg, (prompt, params) in CONFIGS.items():
        rows = [r for r in data["rows"].values() if r["config"] == cfg]
        if not rows:
            continue
        side = _side(rows)
        keys = [f"{cfg}:{x[0].split(':', 1)[1]}:{x[1]}" for x in _items([cfg])]
        m = {k: [prog[x][k] for x in keys if isinstance(prog.get(x, {}).get(k), (int, float))] for k in ("faithfulness", "answer_relevancy")}
        mean = {k: (sum(v) / len(v) if v else None) for k, v in m.items()}
        failed = [f"{r['set']}:{r['id']}" for r in rows if r["answer_status"] == "error" and INFRA not in r["error"]]
        infra = [f"{r['set']}:{r['id']}" for r in rows if r["answer_status"] == "error" and INFRA in r["error"]]
        out[cfg] = {"prompt": prompt, "params": {"temperature": 0.1, "top_k": 64, "top_p": 0.95, "num_ctx": 8192} | params, "n": len(rows),
                    "failed": failed, "infra_failed": infra, "infra_retries": sum(r.get("infra_retries", 0) for r in rows), "errors": sorted({r["error"] for r in rows if r["error"]}), "answered": side["answered"], "uncited": len(side["uncited"]),
                    "unanswerable_refused": side["unanswerable_refused"], "unanswerable_answered": side["unanswerable_answered"],
                    "faithfulness": mean["faithfulness"], "answer_relevancy": mean["answer_relevancy"], "n_scored": len(m["faithfulness"]),
                    "n_to_score": len(keys), "seconds": round(sum(r["seconds"] for r in rows) / len(rows), 1)}
        o, f = out[cfg], (lambda x: "-" if x is None else f"{x:.3f}")
        L.append(f"{cfg} {prompt} {json.dumps(params, ensure_ascii=False)} | {len(failed)}/{len(rows)}（Ollama 500 仍失敗 {len(infra)}） | {o['answered']} {o['uncited']} | "
                 f"{o['unanswerable_refused']} | {f(o['faithfulness'])}({o['n_scored']}/{o['n_to_score']}) | {f(o['answer_relevancy'])} | {o['seconds']}")
    OUT.with_suffix(".json").write_text(json.dumps(data | {"summary": out}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    OUT.with_suffix(".txt").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["setup", "answers", "score", "report"])
    ap.add_argument("--config", default="")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    sys.exit({"setup": setup, "answers": answers, "score": score, "report": report}[a.phase](a))
