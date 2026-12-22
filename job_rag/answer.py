"""整理成答案：把公開事實段落交給 LLM，回附出處的答案。LLM 呼叫只在這裡。
JOB_RAG_LLM 選回答模型：deepseek（預設，原本的設定）或 ollama（本機 Ollama 的 OpenAI 相容端點，模型由 JOB_RAG_OLLAMA_MODEL 指定，
例如 TAIDE；非中國大陸模型版本用這個，見 README「非中國模型版本」）。
JOB_RAG_PROMPT 選提示詞：default（預設，原本的 system＋user）或 gemma（票 43 第二輪：規則與兩個範例併進唯一一則 user，Gemma 沒有 system 角色）。"""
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
OLLAMA_TIMEOUT = 180  # 本機模型第一次要載入顯示卡，比雲端慢；輸出上限（num_predict）設在 Modelfile，用完時回 finish_reason=length
SYSTEM = (
    "你只能根據使用者提供的編號段落，用繁體中文白話回答問題。引用時標註段落編號，例如 [1]。"
    f"段落沒有答案時，只回「{NOT_FOUND}」兩個字，不要猜測或補充。"
    "規則一：事實只能來自編號段落。若有「先前對話」，它只用來理解「那」「它」「他們」指什麼，不得把先前的回答當成證據。"
    "規則二：只陳述段落明確說公司「使用、採用、提供、具備」的事。段落寫「頁面」「介紹」「相關」「未說明關係」時，"
    "不得當作公司已採用或擁有；可以說「資料只提到相關頁面，沒有說明公司是否採用」。"
    "規則三：不要照抄研究筆記的字眼。段落中某項資訊沒有時，寫「資料中沒有提到」，不要寫「查無」"
    f"（整個問題都沒有答案時，才照前面說的只回「{NOT_FOUND}」）；「【推測】」寫成「（資料標註為推測）」，「【自述】」寫成「（公司自述）」。"
)

# JOB_RAG_PROMPT=gemma（票 43 第二輪）：TAIDE 第一輪常不附引用、加常識、不照規定只回查無，所以規則寫成條列並附範例。
# 範例用虛構的「範例科技」，不取自任何題組或語料。
GEMMA = (
    "你是求職資料助理。只能根據下面的編號段落，用繁體中文白話回答問題。\n"
    "規則：\n"
    "1. 每一句都在句尾附上依據的段落編號，例如「月薪 5 萬到 7 萬元 [1]。」。找不到段落依據的句子不要寫。\n"
    f"2. 段落裡完全沒有問題的答案時，整個回答只寫「{NOT_FOUND}」兩個字，不加任何其他字。\n"
    "3. 不要加段落以外的常識、建議或提醒，例如「建議再次確認」「可以考慮應徵」。\n"
    "4. 同一件事只寫一次，不要對每個段落重複同一句話。\n"
    "5. 只陳述段落明確說公司「使用、採用、提供、具備」的事。段落只寫「頁面」「介紹」「相關」時，"
    "寫「資料只提到相關頁面，沒有說明公司是否採用」。\n"
    f"6. 問題的一部分段落沒有寫時，寫「資料中沒有提到某某」，不要寫「{NOT_FOUND}」。"
    "「【推測】」寫成「（資料標註為推測）」，「【自述】」寫成「（公司自述）」。\n"
    "7. 若有「先前對話」，它只用來理解「那」「它」「他們」指什麼，不是證據。\n\n"
    "範例一（有答案）\n段落：\n[1] (範例科技 / 職缺 / 後端工程師)\n後端工程師，月薪 50,000~70,000 元，需熟悉 Go 與 PostgreSQL。\n"
    "[2] (範例科技 / 公司簡介)\n範例科技成立於 2010 年，總部在台中。\n"
    "問題：範例科技的後端工程師要會什麼？月薪多少？\n回答：範例科技的後端工程師要熟悉 Go 與 PostgreSQL，月薪 50,000~70,000 元 [1]。\n\n"
    "範例二（沒有答案）\n段落：\n[1] (範例科技 / 公司簡介)\n範例科技成立於 2010 年，總部在台中。\n"
    f"問題：範例科技有員工旅遊嗎？\n回答：{NOT_FOUND}\n\n"
    "以下是真正的段落與問題。\n"
)
# gemma2：調參題組上看到 gemma 的兩個問題後改的版本——整題沒答案時寫「資料中沒有提到…」而不是查無（規則 2 和 6 互相衝突），
# 條列的項目不附編號。改法：規則 2、6 分清「整題沒有」和「一部分沒有」，加條列附編號的範例，結尾再提醒一次。
GEMMA2 = (
    GEMMA.replace(f"2. 段落裡完全沒有問題的答案時，整個回答只寫「{NOT_FOUND}」兩個字，不加任何其他字。",
                  f"2. 段落裡沒有問題的答案時，整個回答只寫「{NOT_FOUND}」兩個字，不加任何其他字。"
                  f"不要用「資料中沒有提到…」「根據所提供的資料…無法確定」這類句子當作整個回答，這時一律只寫「{NOT_FOUND}」。")
    .replace("6. 問題的一部分段落沒有寫時，寫「資料中沒有提到某某」",
             "6. 問題問了好幾件事，段落只回答其中一部分時，先寫有答案的部分並附編號，再寫「資料中沒有提到某某」")
    .replace("1. 每一句都在句尾附上依據的段落編號，例如「月薪 5 萬到 7 萬元 [1]。」。",
             "1. 每一句、條列的每一項，都在句尾附上依據的段落編號，例如「月薪 5 萬到 7 萬元 [1]。」。不要用「根據所提供的資訊」開頭。")
    .replace("以下是真正的段落與問題。\n",
             "範例三（條列，一部分沒有答案）\n段落：\n[1] (範例科技 / 職缺總覽)\n後端工程師（台中）、資料工程師（台北）。\n"
             "[2] (範例科技 / 職缺 / 資料工程師)\n資料工程師，需熟悉 Python 與 Airflow。\n"
             "問題：範例科技有哪些職缺？資料工程師要會什麼？有遠端上班嗎？\n"
             "回答：範例科技的職缺有：\n- 後端工程師（台中）[1]\n- 資料工程師（台北）[1]\n資料工程師要熟悉 Python 與 Airflow [2]。資料中沒有提到是否可以遠端上班。\n\n"
             "以下是真正的段落與問題。\n")
)
assert GEMMA2.count("範例三") == 1 and "不要用「資料中沒有提到…」" in GEMMA2 and "條列的每一項" in GEMMA2 and "先寫有答案的部分" in GEMMA2
PROMPTS = ("default", "gemma", "gemma2")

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
    user = f"{history_block(history)}段落：\n{context}\n\n問題：{question}"
    prompt = os.environ.get("JOB_RAG_PROMPT", "default")
    if prompt == "default":
        messages = [{"role": "system", "content": SYSTEM + (CROSS_RULES if cross else "")}, {"role": "user", "content": user}]
    elif prompt in ("gemma", "gemma2"):
        tail = f"\n回答（每句、每項都附段落編號；沒有答案只寫「{NOT_FOUND}」）：" if prompt == "gemma2" else "\n回答："
        messages = [{"role": "user", "content": (GEMMA if prompt == "gemma" else GEMMA2) + (CROSS_RULES + "\n" if cross else "") + user + tail}]
    else:
        raise AnswerError(f"JOB_RAG_PROMPT 只能是 {'、'.join(PROMPTS)}，收到 {prompt}")
    body = {"messages": messages, "stream": False}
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
        cut = resp["choices"][0].get("finish_reason") == "length"
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise AnswerError(f"{name} 回應格式不符") from e
    if cut:  # 輸出上限用完：答案沒寫完（TAIDE 第一輪多半是重複輸出），不顯示半截的答案
        raise AnswerError("答案超過輸出長度上限（可能在重複輸出），已擋下")
    extra = {"usage": u} if (u := _usage(resp)) else {}
    if not text or text.rstrip("。.！! ") == NOT_FOUND:  # 「查無。」也算查無；「查無此職缺…」不算
        return {"answer": NOT_FOUND, "sources": []} | extra
    if bad := bad_citations(text, len(used)):  # 引用了沒給它的段落：這個答案不能核對，擋下不顯示
        raise AnswerError(f"答案引用了不存在的段落編號（{'、'.join(f'[{n}]' for n in bad)}），已擋下")
    sources = []
    for h in used:  # 出處不重複：同一個位置的多個段落只列一次
        src = {k: h[k] for k in ("company", "file", "heading_path")}
        if src not in sources:
            sources.append(src)
    return {"answer": text, "sources": sources} | extra
