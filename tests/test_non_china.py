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
    env = {k: v for k, v in os.environ.items() if k != "JOB_RAG_EMBED"} | ({"JOB_RAG_EMBED": value} if value else {})
    code = "from job_rag import retrieval as r; print(r.EMBED, r.DEFAULT_METHOD, r.GATED[0], r.NOT_FOUND_THRESHOLD, r.CROSS_FLOOR)"
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)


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
