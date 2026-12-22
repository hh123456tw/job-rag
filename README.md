# 求職情報問答

個人求職用的 RAG 問答工具。它讀我整理的公司調查檔，回答「這家公司做什麼」「有哪些職缺」這類問題。每個答案都附出處。找不到把握的內容時，它回「找不到」，不編答案。

![真實 DeepSeek 回應的畫面](demo/screens/09-真實回應.png)

上圖是 2026-11-24 在本機用真實 DeepSeek 拍的。

## 做法

1. **檢索**：bge-m3 在本機把問句和段落轉成向量，取最相近的 5 段。
2. **查無門檻**：最高相似度低於門檻，就回「找不到」，不呼叫 LLM。
3. **整理答案**：DeepSeek 只讀檢索到的段落，寫出附編號出處的答案。
4. **引用檢查**：答案引用了沒送出的段落編號，整個答案擋下。

索引只收公開事實段落。私人筆記在載入語料時就丟掉。

## 成績

獨立測試題 100 題由另一個模型出題。這些題沒有用來調任何參數。

| 項目 | 結果 | 題數 |
|---|---|---|
| 檢索 MRR（bge-m3） | 0.867，95% 區間 [0.801, 0.923] | 72 |
| 檢索 Hit@3 | 0.931 | 72 |
| RAGAS 忠實度 | 0.982 | 69 |
| RAGAS 答案相關性 | 0.824 | 69 |
| 逐句複查：有依據的陳述 | 206 / 212 | 69 |

RAGAS 與逐句複查的評審是 Claude Sonnet 5.5。

**檢索方式的取捨**（同一批 72 題，和 bge-m3 比 MRR）：

| 方式 | MRR | 和 bge-m3 的差 | 結論 |
|---|---|---|---|
| bge-m3 | 0.867 | — | 採用 |
| BM25 + bge-m3 混合 | 0.798 | -0.069，區間 [-0.123, -0.026] | 比較差 |
| bge-m3 + reranker | 0.910 | +0.043，區間 [-0.012, +0.103] | 區間含 0，不能說有差；CPU 每題約 7 秒，沒有上線 |

另外在 25 題上比過 5 種方式（BM25、bge-small-zh、bge-m3、e5-large、混合），結果在 `eval/results_methods.txt`。

## 限制

- 獨立測試題由單一模型出題，金標沒有經過人工確認。
- 評審只跑一次，輸出有隨機性。
- 查無門檻用 30 題挑出，拒答率偏樂觀。
- 問全部公司的技術名詞題，多數被門檻擋掉。有答案和沒答案的題，最高分混在一起，門檻分不開。

## 跑法

```
pip install -r requirements.txt
set JOB_RAG_CORPUS=<語料資料夾>      # 完整語料不進 git
python -X utf8 app.py                # 開 http://localhost:5000
python -m pytest tests               # 用假語料，不需要模型
```

Windows 也可以雙擊 `start.bat`。整理答案需要 `.env` 裡的 `DEEPSEEK_API_KEY`（範本是 `.env.example`）。

## 非中國模型版本

交付給政府機關的系統不能用中國大陸的模型。這一版換掉回答和檢索兩個模型，再用同一份獨立測試題、同一套評估方法重測。原本的 DeepSeek 和 bge-m3 設定保留，仍是預設值。

| 角色 | 舊（預設） | 新 |
|---|---|---|
| 回答 | DeepSeek（deepseek-flash，雲端） | Gemma-3-TAIDE-12b-Chat-2602，Q4_K_M 量化，本機 Ollama |
| 向量檢索 | bge-m3（BAAI） | embeddinggemma-GTAIDE-300m-2605（TAIDE）；另外測了 multilingual-e5-large |
| RAGAS 評審 | Claude Sonnet 5.5 | 不變 |
| 評審用的嵌入 | bge-m3 | 不變：它是評分工具，不是交付系統的一部分，換了就不能和舊數字比 |

兩個 TAIDE 模型的授權：gemma-version-taide-models-license-agreement（[回答模型](https://huggingface.co/taide/Gemma-3-TAIDE-12b-Chat-2602)、[向量模型](https://huggingface.co/taide/embeddinggemma-GTAIDE-300m-2605)）。

**新舊對照**（獨立測試題；檢索是同一批 72 題、同一天、同一份語料；方括號是 95% 區間）

| 欄 | 回答模型 | 向量模型 | 提示詞 | 生成參數 |
|---|---|---|---|---|
| 舊 | deepseek-flash | bge-m3 | `default` | API 預設值 |
| TAIDE 第一輪 | Gemma-3-TAIDE-12b Q4_K_M | embeddinggemma-GTAIDE | `default` | temperature 0.1、top_k 64、top_p 0.95、num_ctx 8192；沒有重複懲罰，沒有輸出上限 |
| TAIDE 第二輪 | 同上 | 同上 | `gemma2` | 同上，加 repeat_penalty 1.1、num_predict 1536 |

| 指標 | 舊：DeepSeek＋bge-m3 | TAIDE 第一輪 | TAIDE 第二輪 | multilingual-e5-large（只測檢索） |
|---|---|---|---|---|
| 檢索 MRR | 0.867 [0.801, 0.923] | 0.817 [0.740, 0.891] | 檢索沒改，同左 | 0.811 [0.736, 0.880] |
| 檢索 Hit@3 | 0.931 | 0.861 | 檢索沒改，同左 | 0.903 |
| RAGAS 忠實度 | 0.982（69 題） | 0.797 [0.730, 0.857]（76 題） | 0.830 [0.759, 0.895]（79 題） | — |
| RAGAS 答案相關性 | 0.824（69 題） | 0.835 [0.790, 0.874]（76 題） | 0.815 [0.765, 0.860]（79 題） | — |
| 不可回答題拒答（只回「查無」才算） | 17/18 | 5/18（語意上約 14/18） | 8/18（語意上 15/18） | — |
| 有答案但沒附 [n] 引用 | 0/69 | 33/76 | 7/79 | — |
| 生成失敗 | 0/100 | 7/100 | 5/100（其中 2 題是 Ollama 連線錯誤） | — |

結果：第二輪明顯改善的只有引用編號。忠實度仍比 DeepSeek 低約 0.15；同時送評的 74 題裡，第二輪比第一輪高 0.043，區間 [-0.039, 0.125] 含 0，不能說有進步。

- 檢索：和 bge-m3 比，e5 的 MRR 差 -0.055（區間 [-0.116, -0.004]，差異可信）；TAIDE 向量模型的 Hit@3 差 -0.069（區間 [-0.125, -0.014]，差異可信），MRR 差 -0.050（區間含 0）。
- 第二輪還差在哪：附了引用不代表內容對（g028 把講者寫錯、g062 把別的獎寫成該產品的、g075 列了不相關的職缺）；沒答案時多半寫「資料中沒有提到…」，不照規定只回「查無」；仍有 2 題重複輸出到上限（現在會提早停並擋下，不顯示半截答案）。
- 第一輪的問題：同一句話對每個段落各寫一次；加上段落外的常識；沒照指示只回「查無」；常常不附引用編號。7 題失敗裡，5 題重複輸出到評估程式 90 秒逾時（直接重跑 g008：輸出 6515 token，一直到上下文 8192 用滿），2 題引用了不存在的段落編號，被引用檢查擋下。沒附引用的 33 題裡，23 題用「根據所提供的…」開頭，19 題是條列。
- 第二輪的設定只用調參題組 65 題選（10 組設定，`eval/results_tune_taide.txt`），獨立測試題只跑一次。重複懲罰最有效：同樣用 `gemma` 提示詞和 temperature 0.3，拿掉它，失敗從 2 題變 14 題。temperature 調高到 1.0，忠實度最低（0.612）。
- 逐題結果：`eval/results_heldout_embed.txt`（檢索）、`eval/results_heldout_nc.txt`、`eval/results_heldout_nc2.txt`（第一輪、第二輪的答案層，含人工讀過的題）、`eval/results_gates_<模型>.txt`（門檻）。

**跑法**

```
rem 1. 在 Hugging Face 申請兩個 repo 的授權後下載（約 28.6 GB）
python -c "from huggingface_hub import snapshot_download as d; d('taide/embeddinggemma-GTAIDE-300m-2605', local_dir='models/embeddinggemma-GTAIDE-300m-2605'); d('taide/Gemma-3-TAIDE-12b-Chat-2602', local_dir='models/Gemma-3-TAIDE-12b-Chat-2602')"

rem 2. 轉成 Q4_K_M。Ollama 0.40 不能量化 Gemma 3 的 safetensors（只支援 MLX），所以用 llama.cpp b13576
rem    （官方 release 的 llama-b13576-bin-win-cpu-x64.zip 與同版原始碼，解到 models\llama.cpp\；另需 pip install sentencepiece）
set PYTHONPATH=models\llama.cpp\llama.cpp-b13576\gguf-py
python models\llama.cpp\llama.cpp-b13576\convert_hf_to_gguf.py models\Gemma-3-TAIDE-12b-Chat-2602 --outtype bf16 --outfile models\gguf\gemma3-taide-12b-bf16.gguf
models\llama.cpp\bin\llama-quantize.exe models\gguf\gemma3-taide-12b-bf16.gguf models\gguf\gemma3-taide-12b-Q4_K_M.gguf Q4_K_M
ollama create gemma3-taide-12b -f scripts/Modelfile.gemma3-taide
ollama create gemma3-taide-12b-r2 -f scripts/Modelfile.gemma3-taide-r2      & rem 第二輪的生成參數，權重共用
rem    BF16 中間檔 26.4 GB，轉完可以刪；Q4_K_M 8.17 GB，RTX 3080 12 GB 全部放在顯示卡上

rem 3. 用新模型啟動（四個都要設成環境變數；第一輪是 gemma3-taide-12b，不設 JOB_RAG_PROMPT）
set JOB_RAG_EMBED=gemma-taide
set JOB_RAG_LLM=ollama
set JOB_RAG_OLLAMA_MODEL=gemma3-taide-12b-r2
set JOB_RAG_PROMPT=gemma2
python -X utf8 app.py

rem 4. 重測
python -X utf8 eval/run_heldout_embed.py                     # 三個向量模型的檢索
python -X utf8 eval/calibrate_gates.py gemma-taide           # 只用調參題挑門檻
set "JOB_RAG_PORT=5001" & python -X utf8 app.py              # 第 3 步的設定，另開一個視窗
python -X utf8 eval/run_heldout_nc.py answers --tag nc2      & rem 第一輪的檔不加 --tag
python -X utf8 eval/run_heldout_nc.py contexts --tag nc2 --prompt gemma2 --model "Gemma-3-TAIDE-12b-Chat-2602（Q4_K_M，gemma3-taide-12b-r2）"
.venv-ragas\Scripts\python -X utf8 eval/run_heldout_nc.py score --tag nc2
python -X utf8 eval/run_heldout_nc.py report --tag nc2

rem 5. 重做調參（只用調參題組；不需要開主服務）
python -X utf8 eval/tune_taide.py setup
python -X utf8 eval/tune_taide.py answers
.venv-ragas\Scripts\python -X utf8 eval/tune_taide.py score --config r1-cap,g03,g10,h01,h03
python -X utf8 eval/tune_taide.py report
```

`JOB_RAG_EMBED` 可以是 `bge-m3`（預設）、`e5-large`、`gemma-taide`；`JOB_RAG_LLM` 可以是 `deepseek`（預設）、`ollama`；`JOB_RAG_PROMPT` 可以是 `default`（預設）、`gemma`、`gemma2`。拼錯就報錯，不會改用預設值。

**限制**

- 回答和檢索同時換掉，沒有拆開測（例如 DeepSeek＋TAIDE 向量），所以分不出變差各來自哪一邊。
- 新門檻只用調參題挑：讓「擋或不擋」和 bge-m3 一致的題最多。獨立測試題沒有用來選設定。但第二輪動手前，先讀過第一輪在獨立測試題的失敗輸出找原因，所以第二輪的提示詞不是完全沒看過這份題。
- 「未指定公司」的門檻在調參題和測試題裡都沒有題用到，沒有實測。
- 送評的題不同（舊 69 題、第一輪 76 題、第二輪 79 題），忠實度的平均不是同一批題的配對比較。
- 只測了 Q4_K_M，沒測原版 BF16；量化可能讓品質變差。
- 第二輪的獨立測試題跑到第 96 題時被中斷，用同一組設定補跑最後 4 題，前 96 題沒有重跑。
- 引用檢查只認 `[2]` 這種寫法，`[2,3]` 不會被檢查。
- 生成和評審都只跑一次。人工只讀了報告裡列的題。

## 文件

- [詳細說明](docs/details.md)：每個功能的做法、每次評估的指令與結果、每個決定的理由。
- `SPEC.md`：規格。`GLOSSARY.md`：名詞。
- `eval/`：評估題、評估程式與原始結果。
