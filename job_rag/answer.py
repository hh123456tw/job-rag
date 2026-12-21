"""整理成答案：把公開事實段落交給 LLM，回附出處的答案。LLM 呼叫只在這裡。
JOB_RAG_LLM 選回答模型：deepseek（預設，原本的設定）或 ollama（本機 Ollama 的 OpenAI 相容端點，模型由 JOB_RAG_OLLAMA_MODEL 指定，
例如 TAIDE；非中國大陸模型版本用這個，見 README「非中國模型版本」）。"""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

URL = "https://api.deepseek.com/chat/completions"  # https://api-docs.deepseek.com/
DEFAULT_MODEL = "deepseek-flash"  # 官方文件：由 DeepSeek-V4.1-Flash-1017 提供；可用 DEEPSEEK_MODEL 覆寫
NOT_FOUND = "查無"
TIMEOUT = 30
OLLAMA_URL = "http://127.0.0.1:11434/v1/chat/completions"  # https://docs.ollama.com/api/openai-compatibility ；可用 OLLAMA_HOST 改主機
OLLAMA_TIMEOUT = 180  # 本機模型第一次要載入顯示卡，比雲端慢；沒設輸出上限，模型重複輸出時會等到逾時（見 README 非中國模型版本）
SYSTEM = (
    "你只能根據使用者提供的編號段落，用繁體中文白話回答問題。引用時標註段落編號，例如 [1]。"
    f"段落沒有答案時，只回「{NOT_FOUND}」兩個字，不要猜測或補充。"
    "規則一：事實只能來自編號段落。若有「先前對話」，它只用來理解「那」「它」「他們」指什麼，不得把先前的回答當成證據。"
    "規則二：只陳述段落明確說公司「使用、採用、提供、具備」的事。段落寫「頁面」「介紹」「相關」「未說明關係」時，"
    "不得當作公司已採用或擁有；可以說「資料只提到相關頁面，沒有說明公司是否採用」。"
    "規則三：不要照抄研究筆記的字眼。段落中某項資訊沒有時，寫「資料中沒有提到」，不要寫「查無」"
    f"（整個問題都沒有答案時，才照前面說的只回「{NOT_FOUND}」）；「【推測】」寫成「（資料標註為推測）」，「【自述】」寫成「（公司自述）」。"
)

# 只在跨公司模式加（票 31）：段落來自不同公司，逐家整理，不下主觀結論
CROSS_RULES = (
    "跨公司規則：每個段落來自不同公司。逐家公司寫一行，格式「公司名：內容 [n]」，每行都附段落編號。"
    "只寫該公司段落有寫的；段落沒寫到問題的公司，寫「公司名：資料沒寫」。"
    "問「哪間比較好」「最…」時，只列各家的資料與依據，不下主觀結論，不排名，不說哪一間最好。"
)


class AnswerError(RuntimeError):
    """整理成答案失敗。訊息直接顯示給使用者。"""


def _post(url, headers, body, timeout):
    req = urllib.request.Request(url, json.dumps(body).encode("utf-8"), headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _key(env_file) -> str:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key and Path(env_file).is_file():
        for line in Path(env_file).read_text(encoding="utf-8").splitlines():
            name, _, val = line.partition("=")
            if name.strip() == "DEEPSEEK_API_KEY":
                key = val.strip().strip("\"'")
    if not key:
        raise AnswerError("未設定 DEEPSEEK_API_KEY：請在 .env 填入金鑰")
    return key


def format_source(i: int, h: dict) -> str:
    """生成端看到的段落格式；評審端也用同一份，才算看到同樣的證據。"""
    return f"[{i}] ({h['company']} / {h['heading_path']})" + chr(10) + h["text"]


def history_block(history) -> str:
    """「先前對話」區塊（票 22）：只放最近幾輪的問與答，標明不是證據。沒有先前對話回空字串。"""
    if not history:
        return ""
    turns = chr(10).join(f"問：{t['q']}{chr(10)}答：{t['a']}" for t in history)
    return f"先前對話（只用來理解「那」「它」指什麼，不是證據）：{chr(10)}{turns}{chr(10) * 2}"


def _usage(resp) -> dict:
    """DeepSeek 回應裡的 token 用量，只取輸入／輸出兩欄且必須是非負整數；缺或壞就不帶，不補數字。"""
    u = resp.get("usage") if isinstance(resp, dict) else None
    if not isinstance(u, dict):
        return {}
    return {k: u[k] for k in ("prompt_tokens", "completion_tokens") if type(u.get(k)) is int and u[k] >= 0}


def bad_citations(text: str, n_hits: int) -> list[int]:
    """答案裡不在 1..n_hits 的引用編號（由小到大、不重複）。只看 [1]～[999] 這種寫法：
    [2026] 這類四位數是年份不是引用；沒有任何引用的答案不算錯（例如「資料中沒有提到」）。
    shortcut: 只查編號存不存在，不查那一段有沒有寫這句話；要更嚴就加數字與專有名詞比對。"""
    return sorted({int(n) for n in re.findall(r"\[(\d{1,3})\]", text)} - set(range(1, n_hits + 1)))


def answer(question: str, hits: list[dict], post=_post, env_file=".env", history=None, cross=False) -> dict:
    """hits 來自 search()，只可能是公開事實段落。history 是已驗證的最近幾輪 [{"q","a"}]。回 {"answer", "sources"}，DeepSeek 有給用量時多一個 "usage"；失敗丟 AnswerError。"""
    used = hits
    if not used:
        return {"answer": NOT_FOUND, "sources": []}
    context = (chr(10) * 2).join(format_source(i, h) for i, h in enumerate(used, 1))
    body = {
        "messages": [{"role": "system", "content": SYSTEM + (CROSS_RULES if cross else "")},
                     {"role": "user", "content": f"{history_block(history)}段落：\n{context}\n\n問題：{question}"}],
        "stream": False,
    }
    llm = os.environ.get("JOB_RAG_LLM", "deepseek")
    if llm == "ollama":
        name, model = "Ollama", os.environ.get("JOB_RAG_OLLAMA_MODEL", "").strip()
        if not model:
            raise AnswerError("未設定 JOB_RAG_OLLAMA_MODEL：請填本機 Ollama 的模型名稱")
        host = os.environ.get("OLLAMA_HOST", "").strip()
        url = f"{host if host.startswith('http') else 'http://' + host}/v1/chat/completions" if host else OLLAMA_URL
        headers, timeout = {"Content-Type": "application/json"}, OLLAMA_TIMEOUT
    elif llm == "deepseek":
        name, model, url, timeout = "DeepSeek", os.environ.get("DEEPSEEK_MODEL") or DEFAULT_MODEL, URL, TIMEOUT
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {_key(env_file)}"}
        body["thinking"] = {"type": "disabled"}
    else:
        raise AnswerError(f"JOB_RAG_LLM 只能是 deepseek 或 ollama，收到 {llm}")
    body["model"] = model
    try:
        resp = post(url, headers, body, timeout)
    except urllib.error.HTTPError as e:
        why = {401: "金鑰錯誤", 402: "餘額不足", 404: "找不到模型"}.get(e.code, f"HTTP {e.code}")
        raise AnswerError(f"{name} 回報錯誤：{why}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AnswerError(f"無法連到 {name}（{'逾時或沒有啟動' if llm == 'ollama' else '逾時或無網路'}）：{e}") from e
    except ValueError as e:  # 回 200 但不是 JSON（HTML、空白、截斷）
        raise AnswerError(f"{name} 回應格式不符") from e
    try:
        text = resp["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise AnswerError(f"{name} 回應格式不符") from e
    extra = {"usage": u} if (u := _usage(resp)) else {}
    if not text or text == NOT_FOUND:
        return {"answer": NOT_FOUND, "sources": []} | extra
    if bad := bad_citations(text, len(used)):  # 引用了沒給它的段落：這個答案不能核對，擋下不顯示
        raise AnswerError(f"答案引用了不存在的段落編號（{'、'.join(f'[{n}]' for n in bad)}），已擋下")
    sources = []
    for h in used:  # 出處不重複：同一個位置的多個段落只列一次
        src = {k: h[k] for k in ("company", "file", "heading_path")}
        if src not in sources:
            sources.append(src)
    return {"answer": text, "sources": sources} | extra
