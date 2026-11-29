# T1 二维阶梯（填满 VRAM + 视觉按需 mmproj）

## 用户指令
- 「T1 档位阶梯进行重新设计，因为有余量没有全部利用」
- 「其实我们希望完全利用满完全的VRAM」
- 「还要计算多数情况为单纯文本模型加载，仅有少数情况下才用得到多模态部分」

## 实测标定（RTX 4060 Laptop 8GB / Vulkan / q4_0 KV）
| 档 | ctx | 实测 used | 推算 base | KV |
|---|---|---|---|---|
| 9B Q2 | 32768 | 2896 | 2576 | 10.0 KiB/token |
| 9B Q2 | 131072 | 3910 | 2576 | 10.0 KiB/token |
| 27B PTQ1 | 32768 | 6841 | 6233 | 19.0 KiB/token |
| 27B PTQ1 | 65536 | 7449 | 6233 | 19.0 KiB/token |
| 27B-long (FFN 下沉) | 131072 | 7348 | 4916 | 19.0 KiB/token |
| 9B f16 KV 对照 | 32768 | — | — | 33.0 KiB/token |

## 设计
- `T1_TIERS`：档位 × 最大 ctx × base × KV 率 × mmproj 占用。
- `_tier_plan(free, ctx_hint, running, vision)`：从强到弱选第一个放得下的档，
  **选定后把预算剩余全部换成 ctx**（1024 对齐），显存利用率 ≈94–96%。
- 27b-long 仅 `want > 65536` 时启用（FFN 下沉更慢）。
- `vision=True` 时跳过无 mmproj 的 27b 档，自动降到 9b/4b/2b。
- 纯文本默认**不加载 mmproj**（省 ~600 MiB）；视觉请求触发重启并加载。
- 本地 llama 加 `--parallel 1`：默认 4 slots 会放大 KV/图分配导致 OOM。

## 活体实证
- 纯文本 `model=t1` → `[t1-stable] bonsai-27b ctx=65536`；进程参数 `--ctx-size 65536`、无 `--mmproj`；显存 7615/8188。
- 视觉请求（1×1 PNG）→ `[t1-stable] bonsai-9b ctx=262144`（vision-capability switch）；进程带 `--mmproj`；显存 7860/8188（96%）；返回正确识图结果。
- 全量 pytest：878 passed / 4 skipped。

## 总览面板对齐（2026-11-29）
- 旧面板读 `T1_ESTIMATES + 512`（7999/6532/5487/3292），与 `_tier_plan` 脱节，且 9b 重复出现。
- 改为后端 `_tier_ladder(free, running)` 用同一预算模型逐档给出「可容纳的最大 ctx / 需求」，
  `decision` 直接来自 `_tier_plan`；前端只渲染后端字段，并显示 `当前 ctx` 与 `reserve_mib`。
- 实测：27b ctx64Ki 需 7449；27b-long 128Ki 需 7348（注「需 >64K 时启用」）；9b 256Ki 需 5136；
  4b 256Ki 需 4664；2b 256Ki 需 2428。全部与选档一致。
