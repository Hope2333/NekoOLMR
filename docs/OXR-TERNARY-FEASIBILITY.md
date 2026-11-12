# OXR 三值化可行性判定（实测取证）

日期：2026-11-11 · 对象：`/home/miao/models/oxr`（OXR 1.534B，单文件 `model.safetensors`）

## 0. 结论摘要

| 问题 | 判定 |
|---|---|
| OXR 是 transformer 吗 | **是**，三段式：Qwen3 几何语言主干 + SigLIP2-NaViT 视觉编码器 + 302M 自定义视觉投影头 |
| 语言主干能三值化吗 | **能**（441M 权重是标准 Linear，与 Qwen3 同构，现有 `decompose` 直接可用） |
| 视觉侧能三值化吗 | **不建议**（414M ViT + 302M head 是 OCR 精度承载者） |
| 整体压缩上限 | **约 3.0–4.3×**（3070 MB → 1040 / 713 MB），不是 9× |
| 现在能直接跑三值 GGUF 吗 | **不能**：llama.cpp 无 OXR 架构，302M head + 视觉 token 注入需新写 converter 与计算图 |
| 最小验证成本 | **约 30 分钟、3.4 GB 显存、零部署风险**（PyTorch 内 sim-quant，Stage A） |

## 1. 实测结构（safetensors 头部直读，非估算）

| 前缀 | 参数量 | 张量数 | 说明 |
|---|---:|---:|---|
| `llm.model` | 0.596 B | 310 | 28 层 Qwen3 几何：hidden 1024 / inter 3072 / 16 heads / 8 KV |
| `llm.lm_head` | 0.156 B | 1 | `[151936, 1024]` 文本词表投影 |
| `visual_tokenizer.vit.vision_model` | 0.414 B | 437 | SigLIP2-NaViT，`encoder.layers.N.layer_norm1/2`、`mlp.fc1/fc2`、`self_attn.{q,k,v,out}_proj` |
| `visual_tokenizer.head` | 0.302 B | 3 | `head.0.weight [65532, 4608]` = 301.8 M，跨模态投影到 65532 视觉词表 |
| `vte.weight` | 0.067 B | 1 | `[65536, 1024]` 视觉 token embedding |
| **合计** | **1.534 B** | **752** | 全 BF16 = 3.07 GB |

语言主干单层（`llm.model.layers.N`）实测形状：

```
self_attn.q_proj  [2048, 1024]    self_attn.k_proj  [1024, 1024]
self_attn.v_proj  [1024, 1024]    self_attn.o_proj  [2048, 1024]
mlp.gate_proj     [3072, 1024]    mlp.up_proj       [3072, 1024]
mlp.down_proj     [1024, 3072]
```

单层 ≈ 15.75 M，28 层 ≈ **441 M** —— 这是三值化唯一天然合适的子集（29% 参数）。

## 2. 三值化分区

| 区域 | 参数量 | 建议精度 | 理由 |
|---|---:|---|---|
| `llm.model.layers.*.{q,k,v,o,gate,up,down}_proj` | 441 M | **PTQ1_0 @1.75 bpw, block 64, density 0.60** | 与 Qwen3 同构；wsprobe 已验证该配方在 24B 上可用（C27：密度 0.60 使 PPL 40.05→35.05） |
| `visual_tokenizer.vit` | 414 M | Q8_0 (8.5 bpw)，最低 Q4_K_M (4.85) | OCR 的字符定位依赖视觉特征，三值化会直接掉 CER |
| `visual_tokenizer.head` | 302 M | Q8_0，最低 Q6_K | `[65532,4608]` 单张量，输出即视觉词表分布，误差无补偿 |
| `llm.lm_head` / `vte.weight` | 223 M | Q6_K | 输出层与词表，按 C26 的“每 token 必过通路多给精度”原则 |

## 3. 体积核算（含对早前口头估算的修正）

早前口算漏掉了 `lm_head + vte` 共 223 M，故 926 MB 的数字偏低，正确值如下：

| 方案 | trunk | ViT | head | embd/head | 合计 | 压缩比 |
|---|---:|---:|---:|---:|---:|---:|
| BF16 现状 | — | — | — | — | 3070 MB | 1.00× |
| A 保守 | 96 MB | 440 (Q8) | 321 (Q8) | 183 (Q6) | **1040 MB** | **2.95×** |
| B 均衡 | 96 MB | 251 (Q4_K) | 321 (Q8) | 183 (Q6) | **851 MB** | **3.61×** |
| C 激进 | 96 MB | 251 (Q4_K) | 183 (Q4_K) | 183 (Q6) | **713 MB** | **4.31×** |
| 幻想全三值 | — | — | — | — | 336 MB | 9.1×（不可用） |

> 结论：三值化只贡献 96 MB÷3070 MB = **3%** 的压缩收益；真正决定体积的是视觉侧的 716 M。这与 24B 语言模型“三值换 8×”的场景本质不同。

## 4. 三个阻塞点（按工程量排序）

1. **llama.cpp 无 OXR 架构（数天级）**
   - 需新增 `ARCH_OXR`：`llm.*` 可复用 Qwen3 的图，但 `visual_tokenizer.head[65532,4608]` + `vte[65536,1024]` 的视觉词表注入没有对应实现。
   - 现阶段 `llama-quantize` 只认已注册架构；三值 PTQ1_0 内核可用，缺的是转换器与计算图。
2. **ViT 精度敏感（不可验证风险）**
   - SigLIP2-NaViT 的 patch 嵌入与 attention 对量化误差无冗余；Q4 以下可能直接破坏小字号/表格线识别。
   - 需 Stage A 的 CER 对照才能定量。
3. **302M 单张量 head（无逐块校准空间）**
   - `[65532,4608]` 一次性投影，任何块级误差都会平摊到全部视觉词表；只能靠 Q8 保精度。

## 5. Stage A：最小验证实验（推荐先做，30 分钟）

**目的**：只回答一个问题——`llm.model.layers.*` 三值化后，同一批图的 markdown/CER 退化多少。**不碰部署、不写 converter、不改 GGUF。**

**环境**：`~/.venvs/oxr/bin/python`（已有 torch/transformers/PIL/numpy/requests）

**步骤**：

1. 加载
   ```python
   from transformers import AutoModel, AutoProcessor
   m = AutoModel.from_pretrained("/home/miao/models/oxr", trust_remote_code=True, dtype=torch.bfloat16)
   ```
2. 定点替换（只动 28 层 × 7 矩阵 = 196 个张量）
   ```python
   import re, torch
   from importlib import import_module
   decomp = import_module("partial_scale_train").decompose  # ~/Projects/wsprobe/experiments
   pat = re.compile(r"^llm\.model\.layers\.\d+\.(self_attn\.(q|k|v|o)_proj|mlp\.(gate|up|down)_proj)\.weight$")
   for name, p in list(m.named_parameters()):
       if pat.match(name):
           codes, alpha, _ = decomp(p.data.float(), 1.75, block=64, density=0.60)
           nb = codes.shape[1]
           p.data.copy_((codes.reshape(codes.shape[0], nb, 64) * alpha.reshape(-1, nb, 1))
                        .reshape_as(p.data).to(p.dtype))
   ```
3. 评测集：`/tmp/ocr_test/*.png` + `~/Documents/*.png`（≥10 张，含中文、表格、小字号）
4. 指标（同一 prompt、同一 decode 参数）：
   - **CER**（字符错误率，用 bf16 输出作参考真值 + 人工抽检 3 张）
   - markdown 结构完整率（标题/表格行数是否保留）
   - 端到端耗时
5. **判据**：
   | CER 相对退化 | 判定 |
   |---|---|
   | ≤ 5% | trunk 三值可行 → 值得做 Stage B |
   | 5–15% | 可行但需 QAT（块尺度 A 臂，参照 C13 的 +26.5%→ 需再降） |
   | > 15% | **判否**，停止该方向 |

**资源**：加载 3.07 GB BF16 + 量化临时张量 ≈ 3.4 GB 显存；若 GPU 被占用可 CPU 跑（慢 3–5×）。

## 6. Stage B：若 Stage A 通过（数天级，可选）

1. 写 `conversion/oxr.py`：拆 `llm`（复用 Qwen3 映射）+ 存 `visual_tokenizer.*` 为自定义张量。
2. 在 llama.cpp 增加图：`vte` 查表 → ViT 前向 → `head` 投影 → 视觉 token 拼接进 `llm` 输入序列。
3. 量化：trunk 走 `llama-quantize --type PQ2_0`（或 PTQ1_0 + `ternaryize_gguf.py` 调 density 到 0.60），视觉侧固定 Q8/Q4。
4. 验收：与 BF16 同图对比 CER ≤5%，显存 ≤1.2 GB。

## 7. 放弃判据（写死，避免无限投入）

出现任一条件即终止：
- Stage A CER 退化 >15%；
- Stage B 的视觉 token 注入导致输出格式崩坏（markdown 结构完整率 <80%）；
- 完整实现后体积 >1.3 GB（压缩比 <2.4×，不如直接 Q4 全模型）。

## 8. 附：与本项目既有结论的关系

- C13/C27（三值只对“参数冗余大的语言主干”友好）在本模型上再次成立：主干仅占 29%。
- C26（精度应花在每 token 必过通路上）直接对应：`vte`/`lm_head`/`head` 保持 Q6–Q8。
- 24B 的成功配方（IQ2_XXS 6.07 GB / 24.01 PPL）不可平移：那是纯语言模型，无视觉侧 716 M 的精度包袱。
