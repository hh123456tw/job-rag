"""非中國模型版本（票 43）：回答模型與嵌入模型可用環境變數切換；預設仍是原本的 DeepSeek／bge-m3。HTTP 用替身。"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from job_rag.answer import AnswerError, answer
from tests.test_answer import PUB, FakePost

ROOT = Path(__file__).parent.parent


def test_ollama_uses_local_endpoint_without_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setenv("JOB_RAG_LLM", "ollama")
    monkeypatch.setenv("JOB_RAG_OLLAMA_MODEL", "taide-8b")
    post = FakePost()
    r = answer("問題", [PUB], post=post, env_file="不存在.env")
    url, headers, body, _ = post.calls[0]
    assert r["answer"] == "答案 [1]"
    assert url == "http://127.0.0.1:11434/v1/chat/completions"
    assert "Authorization" not in headers and body["model"] == "taide-8b" and "thinking" not in body


def test_ollama_host_override(monkeypatch):
    monkeypatch.setenv("JOB_RAG_LLM", "ollama")
    monkeypatch.setenv("JOB_RAG_OLLAMA_MODEL", "m")
    monkeypatch.setenv("OLLAMA_HOST", "10.0.0.2:11434")
    post = FakePost()
    answer("問題", [PUB], post=post)
    assert post.calls[0][0] == "http://10.0.0.2:11434/v1/chat/completions"


def test_ollama_without_model_is_an_error(monkeypatch):
    monkeypatch.setenv("JOB_RAG_LLM", "ollama")
    monkeypatch.delenv("JOB_RAG_OLLAMA_MODEL", raising=False)
    with pytest.raises(AnswerError, match="JOB_RAG_OLLAMA_MODEL"):
        answer("問題", [PUB], post=FakePost())


def test_unknown_llm_is_an_error_not_a_fallback(monkeypatch):
    monkeypatch.setenv("JOB_RAG_LLM", "deepseeek")  # 拼錯不能默默退回 DeepSeek
    with pytest.raises(AnswerError, match="JOB_RAG_LLM"):
        answer("問題", [PUB], post=FakePost())


def test_ollama_down_says_so(monkeypatch):
    monkeypatch.setenv("JOB_RAG_LLM", "ollama")
    monkeypatch.setenv("JOB_RAG_OLLAMA_MODEL", "m")
    with pytest.raises(AnswerError, match="無法連到 Ollama"):
        answer("問題", [PUB], post=FakePost(exc=OSError("refused")))


def _embed_config(value):
    env = {k: v for k, v in os.environ.items() if k != "JOB_RAG_EMBED"} | {"PYTHONUTF8": "1"} | ({"JOB_RAG_EMBED": value} if value else {})
    code = "from job_rag import retrieval as r; print(r.EMBED, r.DEFAULT_METHOD, r.GATED[0], r.NOT_FOUND_THRESHOLD, r.CROSS_FLOOR)"
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")


def test_embed_default_is_bge_m3_with_old_gates():
    assert _embed_config(None).stdout.split() == ["bge-m3", "bge-m3", "bge-m3", "0.7", "0.5"]


def test_embed_e5_switches_method_and_gates():
    assert _embed_config("e5-large").stdout.split() == ["e5-large", "e5-large", "e5-large", "0.875", "0.817"]


def test_embed_gemma_taide_switches_method_and_gates():
    assert _embed_config("gemma-taide").stdout.split() == ["gemma-taide", "gemma-taide", "gemma-taide", "0.475", "0.153"]


def test_gemma_taide_prefixes_follow_model_card():
    from job_rag import retrieval
    assert retrieval.MODELS["gemma-taide"] == ("embeddinggemma-GTAIDE-300m-2605", "", "title: none | text: ")


def test_compared_methods_list_unchanged():  # /about 頁「比較了 5 種找法」讀這個清單
    from job_rag import retrieval
    assert retrieval.METHODS == ("bm25", "bge-small-zh", "bge-m3", "e5-large", "hybrid")


def test_embed_unknown_refuses_to_start():
    r = _embed_config("bge-m4")
    assert r.returncode != 0 and "JOB_RAG_EMBED" in r.stderr


# 票 43 第二輪：JOB_RAG_PROMPT=gemma 把規則併進唯一一則 user；輸出上限用完的半截答案要擋下
def test_gemma_prompt_is_one_user_turn(monkeypatch):
    monkeypatch.setenv("JOB_RAG_PROMPT", "gemma")
    post = FakePost()
    answer("問題甲", [PUB], post=post)
    msgs = post.calls[0][2]["messages"]
    assert [m["role"] for m in msgs] == ["user"]
    assert "每一句都在句尾附上" in msgs[0]["content"] and "公開事實ABC" in msgs[0]["content"]
    assert msgs[0]["content"].endswith("問題：問題甲\n回答：")
    assert "跨公司規則" not in msgs[0]["content"]


def test_gemma_prompt_keeps_cross_rules(monkeypatch):
    monkeypatch.setenv("JOB_RAG_PROMPT", "gemma")
    post = FakePost()
    answer("問題", [PUB], post=post, cross=True)
    assert "跨公司規則" in post.calls[0][2]["messages"][0]["content"]


def test_default_prompt_unchanged(monkeypatch):
    monkeypatch.delenv("JOB_RAG_PROMPT", raising=False)
    post = FakePost()
    answer("問題", [PUB], post=post)
    msgs = post.calls[0][2]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user"] and "每一句都在句尾附上" not in msgs[0]["content"]


def test_unknown_prompt_is_an_error(monkeypatch):
    monkeypatch.setenv("JOB_RAG_PROMPT", "Gemma")  # 大小寫不同也不默默退回預設
    with pytest.raises(AnswerError, match="JOB_RAG_PROMPT"):
        answer("問題", [PUB], post=FakePost())


class CutPost(FakePost):
    def __init__(self, reason):
        super().__init__()
        self.reason = reason

    def __call__(self, url, headers, body, timeout):
        r = super().__call__(url, headers, body, timeout)
        r["choices"][0]["finish_reason"] = self.reason
        return r


def test_answer_cut_by_length_is_blocked():
    with pytest.raises(AnswerError, match="輸出長度上限"):
        answer("問題", [PUB], post=CutPost("length"))


def test_answer_finished_normally_is_kept():
    assert answer("問題", [PUB], post=CutPost("stop"))["answer"] == "答案 [1]"


def test_gemma2_prompt_reminds_at_the_end(monkeypatch):
    monkeypatch.setenv("JOB_RAG_PROMPT", "gemma2")
    post = FakePost()
    answer("問題", [PUB], post=post)
    c = post.calls[0][2]["messages"][0]["content"]
    assert "範例三" in c and c.endswith("沒有答案只寫「查無」）：")


@pytest.mark.parametrize("reply", ["查無", "查無。", "查無！", " 查無 "])
def test_not_found_with_punctuation_counts_as_not_found(reply):
    assert answer("問題", [PUB], post=FakePost(reply)) == {"answer": "查無", "sources": []}


@pytest.mark.parametrize("reply", ["查無此職缺 [1]", "查無資料，但段落提到 A [1]"])
def test_text_starting_with_not_found_is_an_answer(reply):
    assert answer("問題", [PUB], post=FakePost(reply))["answer"] == reply
