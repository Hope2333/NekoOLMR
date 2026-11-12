# Vision Encoder Compression: Evidence Table
### How far can ViT / SigLIP / NaViT-class vision towers be compressed without destroying downstream accuracy — with special attention to OCR/document understanding?

*Compiled 2026-11-12. Web research only (arXiv, papers, model cards, engineering blogs). Every numeric claim carries a source URL; anything not found in a source is marked **unsourced**.*

---

## 1. Evidence table

### 1a. Post-training quantization (PTQ) of ViT-class encoders — ImageNet Top-1

| Method | Bits | Model family | Reported quality drop (exact numbers) | Source |
|---|---|---|---|---|
| FQ-ViT | W8A8 + 4-bit attention | DeiT-B | 81.8 → 81.20 (−0.6); attention-4bit variant 80.85 (−0.95) | https://www.ijcai.org/proceedings/2022/0164.pdf |
| FQ-ViT | 4-bit uniform attention maps only | DeiT-T | 72.0 → 8.69 (−63.3 pp — catastrophic) | https://www.ijcai.org/proceedings/2022/0164.pdf |
| PTQ4ViT | W4A4 | DeiT-S | 79.8 → 34.08 (−45.7 pp) | https://arxiv.org/abs/2212.08254 |
| PTQ4ViT | W4A4 | Swin-S | 83.23 → 76.09 (−7.1 pp) | https://arxiv.org/abs/2212.08254 |
| RepQ-ViT | W4A4 | DeiT-S | 79.8 → 69.03 (−10.8 pp) | https://arxiv.org/abs/2212.08254 |
| RepQ-ViT | W4A4 | Swin-S | 83.23 → 79.45 (−3.8 pp) | https://arxiv.org/abs/2212.08254 |
| RepQ-ViT | W4A4 | DeiT-B | 81.3 → 75.6 (−5.7 pp) | https://proceedings.iclr.cc/paper_files/paper/2026/file/087b346ca4d6dd6fcd0663ff6c9a6b69-Paper-Conference.pdf |
| GPTQ (ViT) | W4A4 | DeiT-S | 79.8 → 69.0 (−10.8 pp) | https://proceedings.iclr.cc/paper_files/paper/2026/file/087b346ca4d6dd6fcd0663ff6c9a6b69-Paper-Conference.pdf |
| GPTAQ (ViT) | W4A4 | DeiT-S | 79.8 → 73.8 (−6.0 pp) | https://proceedings.iclr.cc/paper_files/paper/2026/file/087b346ca4d6dd6fcd0663ff6c9a6b69-Paper-Conference.pdf |
| ICLR'26 compensation (best PTQ) | W4A4 | DeiT-S | 79.8 → 74.0 (−5.8 pp) | https://proceedings.iclr.cc/paper_files/paper/2026/file/087b346ca4d6dd6fcd0663ff6c9a6b69-Paper-Conference.pdf |
| ICLR'26 compensation (best PTQ) | W4A4 | DeiT-B | 81.3 → 78.1 (−3.2 pp) | https://proceedings.iclr.cc/paper_files/paper/2026/file/087b346ca4d6dd6fcd0663ff6c9a6b69-Paper-Conference.pdf |
| ICLR'26 compensation (best PTQ) | W2A4 | DeiT-S | 79.8 → 46.5 (−33.3 pp) | https://proceedings.iclr.cc/paper_files/paper/2026/file/087b346ca4d6dd6fcd0663ff6c9a6b69-Paper-Conference.pdf |
| RegCache + ERQ (training-free) | W4A4 | SigLIP-B/16 | 76.05 → 60.99 (−15.1 pp) | https://arxiv.org/html/2510.04547v4 |
| RegCache + ERQ (training-free) | W4A4 | SigLIP2-B/16 | 78.47 → 46.07 (−32.4 pp) | https://arxiv.org/html/2510.04547v4 |
| RegCache + ERQ (training-free) | W6A6 | SigLIP2-B/16 | 78.47 → 75.32 (−3.2 pp) | https://arxiv.org/html/2510.04547v4 |
| RegCache + ERQ (training-free) | W8A8 | SigLIP2-B/16 | 78.47 → 78.05 (−0.4 pp) | https://arxiv.org/html/2510.04547v4 |
| RegCache + ERQ (training-free) | W8A8 | SigLIP-B/16 | 76.05 → 75.98 (−0.1 pp) | https://arxiv.org/html/2510.04547v4 |
| D-Robotics HBDK4 INT8 (BPU NPU) | W8A8 | SigLIP-So400m-p14-384 | 0.7872 → 0.7893 (lossless, +0.002) | https://github.com/D-Robotics/rdk_model_zoo_s/tree/s100/samples/Vision/SigLIP |
| IPTQ-ViT | W8A8 / W4A8 | ViTs (classification + detection) | up to +6.44 pp top-1 (avg +1.78 pp), +1.0 mAP detection — no retraining | https://openaccess.thecvf.com/content/WACV2026/html/Kim_IPTQ-ViT_Post-Training_Quantization_of_Non-linear_Functions_for_Integer-only_Vision_Transformers_WACV_2026_paper.html |
| PFCR | 3-bit PTQ | ViT-B | 75.61% ImageNet (best published PTQ at 3-bit; FP ViT-B ≈ 81.8 → ≈ −6.2 pp) | https://www.sciencedirect.com/science/article/abs/pii/S089360802500437X |
| Mix-QViT | mixed 3/4/6-bit | ViT-B / DeiT-B | 83.59 / 80.71 (beats FIMA-Q by +0.55 / +0.38) | https://openaccess.thecvf.com/content/CVPR2026W/ECV/papers/Ranjan_Mix-QViT_Mixed-Precision_Vision_Transformer_Quantization_Driven_by_Layer_Importance_and_CVPRW_2026_paper.pdf |

**Key PTQ pattern:** W8A8 is essentially free (≤0.5 pp). W4A4 on ViTs is *not* free — unlike CNNs, naive PTQ collapses (0–35%), and even the best 2026 PTQ methods lose 3–6 pp on ImageNet. SigLIP2 is *harder* to quantize than SigLIP (W4A4: −32 pp vs −15 pp), attributed to prefix-token outliers (RegCache).

### 1b. Quantization-aware training (QAT) of ViT-class encoders

| Method | Bits | Model family | Reported quality drop (exact numbers) | Source |
|---|---|---|---|---|
| Q-ViT | W4A4 | DeiT-S | 79.9 → 80.9 (**+1.0 pp — beats FP**) | https://arxiv.org/abs/2210.06707 |
| Q-ViT | W4A4 | Swin-S | 83.2 → 84.4 (+1.2 pp) | https://arxiv.org/abs/2210.06707 |
| Q-ViT | W3A3 | DeiT-S | 79.9 → 79.0 (−0.9 pp) | https://arxiv.org/abs/2210.06707 |
| Q-ViT | W2A2 | DeiT-S | 79.9 → 72.1 (−7.8 pp) | https://arxiv.org/abs/2210.06707 |
| I-ViT (integer-only) | INT8 | DeiT-S | 79.85 → 80.12 (+0.27 pp) | https://github.com/zkkli/I-ViT |
| I-ViT (integer-only) | INT8 | ViT-B | 84.53 → 84.76 (+0.23 pp) | https://github.com/zkkli/I-ViT |
| Q-MHSA (QAT enhancer) | W4A4/W3A3/W2A2 | Swin-S, DeiT, etc. | restores near-FP detection/segmentation at 4-bit; 2-bit LSQ baseline drops sharply (exact number not in excerpt) | https://openaccess.thecvf.com/content/WACV2026/papers/Qian_A_Universal_Self-Attention_Enhancement_for_Bridging_Low-bit_Quantization_and_Vision_WACV_2026_paper.pdf |
| HQOD (QAT) | 4-bit | ATSS ResNet-50 (COCO) | 39.6% mAP — surpasses FP baseline | https://arxiv.org/abs/2408.02561 |
| Q-DETR (QAT) | 4-bit | DETR ResNet-50 (COCO) | 39.4% AP, −2.6% vs real-valued, 6.6× theoretical speedup | https://arxiv.org/abs/2304.00253 |
| QATMA (QAT) | extreme low-bit | open-vocab detection | up to +4.3 AP (LVIS) / +7.6 AP (COCO zero-shot) over QAT baselines | https://arxiv.org/abs/2603.05964 |

**Key QAT pattern:** with retraining, W4A4 is free-to-positive; W3A3 costs <1 pp; W2A2 costs ~8 pp on DeiT-S. Detection QAT at 4-bit is mature.

### 1c. 2-bit / ternary / binary ViT

| Method | Bits | Model family | Reported quality drop | Source |
|---|---|---|---|---|
| Q-ViT (QAT) | W2A2 | DeiT-S | 79.9 → 72.1 (−7.8 pp) | https://arxiv.org/abs/2210.06707 |
| ICLR'26 compensation (best PTQ) | W2A4 | DeiT-S | 79.8 → 46.5 (−33.3 pp) | https://proceedings.iclr.cc/paper_files/paper/2026/file/087b346ca4d6dd6fcd0663ff6c9a6b69-Paper-Conference.pdf |
| FTerViT (QAT, fully ternary weights {-1,0,+1} incl. patch embed + norm affines, 8-bit activations) | W2A8 | DeiT-S | 77.47% Top-1 (FP ≈ 79.9–80.1 → ≈ −2.4 pp); demonstrated on ESP32-S3 MCU | https://arxiv.org/html/2605.21171v2 |
| BitNet b1.58 Reloaded (ternary QAT) | 1.58-bit | small vision models 100K–48M params | SOTA on small-scale vision classification (no single pp number given) | https://arxiv.org/html/2407.09527 |
| Bi-ViT (binary) | 1-bit | ViT | published (ICCV 2023 / AAAI 2024); large drops, exact numbers not extracted | https://arxiv.org/abs/2305.11698 (ICCV'23 paper page) |

**Production status of 2-bit/ternary vision towers:** No production deployment of a 2-bit/ternary *vision tower* was found. Ternary LLMs (BitNet) are used in production LLM stacks, and FTerViT demonstrates MCU deployment (ESP32-S3), but no OCR or document-VLM product ships a ternary vision encoder — **unsourced** (absence of evidence from search).

### 1d. SigLIP / SigLIP2 / NaViT specifically

| Method | Bits | Model family | Reported quality drop | Source |
|---|---|---|---|---|
| RegCache + ERQ (training-free) | W8A8 | SigLIP-B/16 | 76.05 → 75.98 (−0.1 pp) | https://arxiv.org/html/2510.04547v4 |
| RegCache + ERQ (training-free) | W8A8 | SigLIP2-B/16 | 78.47 → 78.05 (−0.4 pp) | https://arxiv.org/html/2510.04547v4 |
| RegCache + ERQ (training-free) | W6A6 | SigLIP2-B/16 | 78.47 → 75.32 (−3.2 pp) | https://arxiv.org/html/2510.04547v4 |
| RegCache + ERQ (training-free) | W4A4 | SigLIP-B/16 | 76.05 → 60.99 (−15.1 pp) | https://arxiv.org/html/2510.04547v4 |
| RegCache + ERQ (training-free) | W4A4 | SigLIP2-B/16 | 78.47 → 46.07 (−32.4 pp) | https://arxiv.org/html/2510.04547v4 |
| D-Robotics HBDK4 INT8 | W8A8 | SigLIP-So400m-p14-384 | 0.7872 → 0.7893 (lossless) | https://github.com/D-Robotics/rdk_model_zoo_s/tree/s100/samples/Vision/SigLIP |
| ETRI component-wise (bitsandbytes INT8 on Jetson) | INT8 | SigLIP-So400m in PaliGemma2/LLaVA-OV | accuracy deltas small (MME ±7–48); but vision-encoding LATENCY increases 2.43–4.66× due to kernel/hardware interaction | https://arxiv.org/html/2607.08029v1 |
| Phi-4-multimodal 4-bit (MLX) | 4-bit backbone, SigLIP kept FP16 | Phi-4-multimodal | mean −2.2 pp (DocVQA 86.2→82.8; OCRBench unchanged 840) | https://huggingface.co/Ferox-AI/Phi-4-multimodal-instruct-mlx-4bit |
| GPTQ / AWQ / SmoothQuant applied directly to a SigLIP vision tower | — | — | **No published report found** — unsourced | — |
| NaViT quantization | — | — | **No published report found** — unsourced. NaViT's own efficiency levers are resolution sampling + token dropping, not weight quantization | https://arxiv.org/abs/2307.06304 |

### 1e. OCR / document VLMs — vision-tower quantization and text accuracy

| Model | What was quantized | Bits | Text-accuracy effect (exact numbers) | Source |
|---|---|---|---|---|
| Baberu OCR (DINOv2-ViT-B/14 86M vision + 26M decoder, Manga109 n=2000) | **vision tower** | int8-dynamic | nCER 0.0871 → 0.0887 (+0.0016) | https://huggingface.co/genshiai-daichi/baberu-ocr/blob/main/quantization-results.md |
| Baberu OCR | **vision tower** | int4 weight-only | nCER 0.0871 → 0.0881 (+0.0010) — and *smaller* than int8 (52 vs 92 MB) | https://huggingface.co/genshiai-daichi/baberu-ocr/blob/main/quantization-results.md |
| Baberu OCR | decoder only | int8 | nCER 0.0871 → 0.0867 (free, fractionally better) | https://huggingface.co/genshiai-daichi/baberu-ocr/blob/main/quantization-results.md |
| Baberu OCR | vision int4 + decoder int8 | mixed | nCER 0.0893 (+0.0022); model 121 MB vs 616 MB fp32-ONNX (5.1×) | https://huggingface.co/genshiai-daichi/baberu-ocr/blob/main/quantization-results.md |
| GOT-OCR2.0 (MLX, 560M) | decoder only; **vision tower + projector kept bf16 by design** | 4-bit (eff. 6.5 bits) | 8-bit: byte-identical to bf16; 4-bit: CER +0.0116 vs bf16; tok/s 138→273 | https://huggingface.co/mlx-community/GOT-OCR2_0-4bit |
| GOT-OCR2.0 (GGUF, ~0.7B) | full model | Q4_K | byte-identical OCR output vs F16 on test page; vision cosine ≥0.998; Q4_K 445 MB vs F16 1.44 GB | https://github.com/CrispStrobe/CrispEmbed/blob/main/docs/got-ocr2.md |
| TrOCR (transformer OCR) | TFLite conversion (16-bit) | 16-bit | **6.81% accuracy loss** in sentences category post-conversion; PaddleOCR (CNN-RNN) and UltOCR (MASTER) showed minimal degradation | https://doi.org/10.1109/icrai62391.2024.10894257 |
| TurkicOCR-SVTRv2-B | full model | dynamic INT8 | CER 1.76% → 1.93% (+0.17 pp); 84.4→27.1 MB; ~2.7× faster CPU | https://huggingface.co/alenisaw/turkicocr-svtrv2-b-int8 |
| TeleOCR (Qwen2.5-VL-based) | text backbone only; **vision tower kept bf16** | INT8 (12.45 bits/weight) | identical behavior across bf16/INT8/MXFP4/MXFP8 on OCR tasks | https://huggingface.co/sahilchachra/TeleOCR-INT8 |
| Qwen2-VL-2B (whole model, GPTQ) | LLM + (per GPTQ convention, all linear layers incl. vision) | Int8 | DocVQA 88.34 → 88.28 (−0.06) | https://huggingface.co/Qwen/Qwen2-VL-2B-Instruct-GPTQ-Int4 |
| Qwen2-VL-2B (whole model, GPTQ) | same | Int4 | DocVQA 88.34 → 87.21 (−1.13); MMMU −2.66; MathVista −2.71 | https://huggingface.co/Qwen/Qwen2-VL-2B-Instruct-GPTQ-Int4 |
| Qwen2-VL-2B (whole model, AWQ) | same | 4-bit | DocVQA 88.34 → 86.96 (−1.38); MathVista −4.50 | https://axiomlogica.com/ai-ml/qwen2-vl-gptq-awq-benchmarks-multimodal-accuracy |
| InternVL2_5-4B-AWQ | whole model | 4-bit AWQ | OCRBench 82.8 → 80.5 (−2.3); MMBench 82.56 → 82.3 (−0.26) | https://huggingface.co/rootonchair/InternVL2_5-4B-AWQ |
| InternVL3-1B (SPEED-Q staged QAT, ViT+LLM both quantized) | ViT + LLM | 4-bit (≈4.25 bits) | avg 63.67 → 66.99 (**+3.3**); OCRBench 79.7 → 75.6 | https://arxiv.org/html/2511.08914 |
| InternVL3-1B (RTN/GPTQ 4-bit) | ViT + LLM | 4-bit | avg 63.67 → 59.11 (RTN, −4.6) / 59.37 (GPTQ, −4.3); OCRBench 79.7 → 74.1 (RTN) | https://arxiv.org/html/2511.08914 |
| InternVL3-8B (MBQ 2-bit) | ViT + LLM | 2-bit | avg 75.95 → 61.66 (−14.3); OCRBench 88.2 → 70.0 (−18.2) | https://arxiv.org/html/2511.08914 |
| InternVL3-8B (SPEED-Q 2-bit) | ViT + LLM | 2-bit | avg 75.95 → 68.46 (−7.5); OCRBench 88.2 → 75.8 (−12.4) | https://arxiv.org/html/2511.08914 |
| PaddleOCR-VL (0.9B) | vision-tower quantization ablation | — | **No published ablation found** — unsourced | https://arxiv.org/pdf/2510.14528 |
| dots.ocr (3B) | quantized community repos exist (TimmyOVO/dots.ocr-Quantization) | — | **No accuracy numbers published** — unsourced | https://huggingface.co/TimmyOVO/dots.ocr-Quantization |
| Donut | vision-tower quantization ablation | — | **No published ablation found** — unsourced | — |

**Key OCR pattern:** the only *vision-tower-specific* OCR quantization ablation found (Baberu OCR) shows int4 weight-only on the vision tower costs +0.001 nCER — essentially free. But every production OCR quantization (GOT-OCR2 MLX, TeleOCR) deliberately keeps the vision tower in bf16 and quantizes only the decoder. Whole-model 4-bit GPTQ/AWQ costs ~1–2.3 points on OCRBench/DocVQA; 2-bit costs 12–18 points.

### 1f. Visual token reduction (the alternative lever)

| Method | Reduction | Compute/memory saved | Quality cost | Source |
|---|---|---|---|---|
| FastV (ECCV 2024) | prunes ~90% visual tokens after LLM layer 2 | on LLaVA-OneVision-7B at 50% reduction: FLOPs −46.6%, latency −41.9%, KV cache −49.5% | performance −2.0% | https://arxiv.org/abs/2403.06764 |
| LLaVA-PruMerge (ICCV 2025) | 14× token compression (18× avg) | proportional | comparable VQA/reasoning performance | https://arxiv.org/abs/2403.15388 |
| VisPruner (ICCV 2025) | retains ~5% tokens | LLaVA-NeXT-7B: 2880→~360 tokens, FLOPs 43.6→14.8 T, CUDA 313→117 ms | 91.5% of FP performance (LLaVA-1.5-7B) | https://openaccess.thecvf.com/content/ICCV2025/papers/Zhang_Beyond_Text-Visual_Attention_Exploiting_Visual_Cues_for_Effective_Token_Pruning_ICCV_2025_paper.pdf |
| DivPrune (CVPR 2025) | diversity-based pruning | 89% TFLOP reduction | 1.6–3.5% accuracy drop (MMB/OKVQA/POPE/SQA) | https://openaccess.thecvf.com/content/CVPR2025/papers/Alvar_DivPrune_Diversity-based_Visual_Token_Pruning_for_Large_Multimodal_Models_CVPR_2025_paper.pdf |
| PACT (CVPR 2025) | 71.3% token reduction | 225% throughput; GPU mem 27.4→19.05 GB | 98.6% metric ratio retained | https://openaccess.thecvf.com/content/CVPR2025/papers/Dhouib_PACT_Pruning_and_Clustering-Based_Token_Reduction_for_Faster_Visual_Language_CVPR_2025_paper.pdf |
| VFlowOpt (ICCV 2025) | 50% reduction | FLOPs −48.0%, latency −43.8%, KV −49.5% | performance +0.6% | https://openaccess.thecvf.com/content/ICCV2025/supplemental/Yang_VFlowOpt_A_Token_ICCV_2025_supplemental.pdf |
| SVD-Prune | up to 99.3% token budget cut | encoder-side pruning: FLOPs −82.4%, 4.18× end-to-end speedup | (paper reports retained quality; exact pp not extracted) | https://arxiv.org/abs/2611.02284 |
| Caution: "When Token Pruning is Worse than Random" (CVPR 2026) | — | — | attention-based pruning can be *worse than random* at deep layers; **TextVQA/OCR tasks need visual tokens until deeper layers (layer 24+)** | https://openaccess.thecvf.com/content/CVPR2026/supplemental/Wang_When_Token_Pruning_CVPR_2026_supplemental.pdf |
| Qwen2-VL dynamic-resolution ablation | 64 vs 3136 vs 1924 tokens | — | OCRBench 572 vs 786 vs 866 — OCR accuracy scales strongly with token count | https://arxiv.org/html/2409.12191v2 |

**Key token-reduction pattern:** 50% token reduction is nearly free (−2 to +0.6 pp); 90%+ reduction costs a few points on general VQA — but OCR/document tasks are the *worst case* for token pruning (they need tokens until deep layers, and accuracy scales with token count).

### 1g. Mobile OCR backbones (parameter counts)

| Model | Params / size | Accuracy | Source |
|---|---|---|---|
| PP-OCRv4_mobile_det | 4.7 MB (inference model) | Hmean 63.8–77.35 (eval-set dependent) | https://paddlepaddle.github.io/PaddleX/3.0/en/pipeline_usage/tutorials/ocr_pipelines/OCR.html |
| PP-OCRv4_mobile_rec (ch) | 10.6 MB | acc 78.74% | https://paddlepaddle.github.io/PaddleX/3.0/en/pipeline_usage/tutorials/ocr_pipelines/OCR.html |
| PP-OCRv4_mobile_rec (en) | 7.5 MB | acc 70.39% | https://paddlepaddle.github.io/PaddleX/3.0/en/pipeline_usage/tutorials/ocr_pipelines/OCR.html |
| PP-OCRv4_server_det | 109 MB | Hmean 82.48 | https://paddlepaddle.github.io/PaddleX/3.0/en/pipeline_usage/tutorials/ocr_pipelines/OCR.html |
| PP-OCRv3 mobile total | det 3.6M + cls 1.4M + rec 12M = **17.0M params** | — | http://www.paddleocr.ai/main/version2.x/ppocr/overview.html |
| PP-OCR mobile v2 total | det 3.0M + cls 1.4M + rec 5.0M = **9.4M params** | — | http://www.paddleocr.ai/main/version2.x/ppocr/overview.html |
| PP-OCRv6_tiny_det | 1.9 MB (0.43M params) | — | https://paddlepaddle.github.io/PaddleX/3.0/en/pipeline_usage/tutorials/ocr_pipelines/OCR.html |

### 1h. Low-rank / SVD factorization of VLM projections

| Method | Target | Rank / ratio | Accuracy impact | Speed | Source |
|---|---|---|---|---|---|
| WSVD (ICLR 2026) | LLM attention/FFN projections in VLMs | parameter ratio ρ1 = 70% | <1% drop on ScienceQA-IMG/SEED-Bench (LLaVA-Next 13B; even beats FP16 by +0.3%) | 1.8× decoding speedup (RTX 4090) | https://proceedings.iclr.cc/paper_files/paper/2026/file/e79f5871643773a83e41c06d42d81cb8-Paper-Conference.pdf |
| QSVD (NeurIPS 2025) | QKV projections + quantization | R1 = 46.7% | <1% drop (LLaVA-1.5 13B; beats FP16 on VizWiz by +2%); W8A4 with 9.38% of original KV cache approaches FP16 | — | https://papers.neurips.cc/paper_files/paper/2025/file/028ef7e68a5ea25fc26cd6abf3a5c147-Paper-Conference.pdf |
| LASER (2026) | LLM projections in VLMs | ρ1 = 50% | <1% drop (LLaVA-Next 13B) | 2.3× decoding speedup | https://arxiv.org/html/2606.00573v1 |
| JW-SVD (ACL 2026) | cross-modal mismatch in post-training MLLM SVD | — | recovers >30% of perceptual performance lost by SVD baselines (Qwen2.5-VL) | — | https://aclanthology.org/2026.acl-long.1977.pdf |

**Key SVD pattern:** all published SVD work targets the *LLM's* attention/FFN projections, not the multimodal projector/connector specifically. No dedicated multimodal-projector SVD ablation was found — **unsourced**. The general finding is that ~50–70% rank retention is enough for <1% drop, and SVD+quantization compose well.

---

## 2. What is proven vs unproven (verdict)

1. **Proven:** W8A8 PTQ of vision encoders is essentially free (≤0.5 pp on ImageNet; lossless on SigLIP-So400m on a real NPU stack) — this is production-ready today.
2. **Proven:** W4A4 on ViTs is *not* free with PTQ — naive methods collapse (0–35%), best 2026 PTQ still loses 3–6 pp on ImageNet, and SigLIP2 is markedly harder than SigLIP (−32 pp vs −15 pp at W4A4). With QAT, W4A4 is free-to-positive, but that requires retraining data and a training loop.
3. **Proven:** 2-bit/ternary ViT exists in research (Q-ViT W2A2 −7.8 pp; FTerViT fully-ternary −2.4 pp at W2A8 on an MCU) but has **no production deployment in any vision tower** — it is research-only.
4. **Unproven:** No published GPTQ/AWQ/SmoothQuant report on a SigLIP/SigLIP2/NaViT vision tower specifically; no published vision-tower quantization ablation for PaddleOCR-VL, dots.ocr, or Donut. The OCR-specific evidence base is essentially one custom model (Baberu OCR) plus whole-model GPTQ/AWQ numbers.
5. **Proven (with an OCR caveat):** token reduction at ~50% is nearly free, but OCR/document tasks are the worst case — they need visual tokens until deep layers, and OCR accuracy scales strongly with token count (Qwen2-VL: 572→866 OCRBench from 64→dynamic tokens).

---

## 3. OCR/document VLMs: what happens to CER/WER when the vision tower is quantized to 8/4/2 bits

**8-bit (INT8):**
- Baberu OCR vision tower int8-dynamic: nCER 0.0871 → 0.0887 (**+0.0016**, ~1.8% relative) — https://huggingface.co/genshiai-daichi/baberu-ocr/blob/main/quantization-results.md
- D-Robotics SigLIP-So400m INT8 on BPU NPU: zero-shot accuracy 0.7872 → 0.7893 (lossless) — https://github.com/D-Robotics/rdk_model_zoo_s/tree/s100/samples/Vision/SigLIP
- TurkicOCR-SVTRv2-B full-model INT8: CER 1.76% → 1.93% (+0.17 pp) — https://huggingface.co/alenisaw/turkicocr-svtrv2-b-int8
- GOT-OCR2.0 8-bit (decoder-only): byte-identical output to bf16 — https://huggingface.co/mlx-community/GOT-OCR2_0-4bit
- **Verdict: 8-bit vision-tower quantization is safe for OCR.** Expected CER degradation ≤0.2 pp absolute.

**4-bit:**
- Baberu OCR vision tower int4 weight-only: nCER 0.0871 → 0.0881 (**+0.0010**) — the single best direct evidence that a 4-bit vision tower preserves OCR accuracy — https://huggingface.co/genshiai-daichi/baberu-ocr/blob/main/quantization-results.md
- Whole-model 4-bit GPTQ on Qwen2-VL-2B: DocVQA −1.13; AWQ: DocVQA −1.38 — https://huggingface.co/Qwen/Qwen2-VL-2B-Instruct-GPTQ-Int4
- Whole-model 4-bit AWQ on InternVL2_5-4B: OCRBench −2.3 — https://huggingface.co/rootonchair/InternVL2_5-4B-AWQ
- SPEED-Q staged QAT 4-bit on InternVL3-1B (ViT+LLM): OCRBench 79.7 → 75.6 (−4.1) — https://arxiv.org/html/2511.08914
- **Verdict: 4-bit is plausible but not proven for OCR vision towers.** One custom-model ablation says free; whole-model 4-bit costs 1–4 OCRBench points; no large-scale OCR benchmark has isolated a 4-bit vision tower. Note the industry pattern: GOT-OCR2 MLX and TeleOCR both *deliberately keep the vision tower in bf16* and quantize only the decoder — a strong implicit signal that 4-bit vision towers are not trusted for OCR in production.
- Also note: 4-bit PTQ of SigLIP2-class encoders on ImageNet loses 32 pp (RegCache) — the encoder's *own* representation quality degrades severely at W4A4, even if downstream OCR may tolerate it.

**2-bit:**
- No direct 2-bit vision-tower OCR measurement exists — **unsourced**.
- Closest proxies: Q-ViT W2A2 DeiT-S −7.8 pp ImageNet (https://arxiv.org/abs/2210.06707); InternVL3-8B 2-bit whole-model: OCRBench 88.2 → 70.0 (−18.2) (https://arxiv.org/html/2511.08914); SPEED-Q 2-bit: OCRBench −12.4.
- **Verdict: 2-bit vision towers destroy OCR accuracy.** Expect double-digit OCRBench degradation; treat as research-only.

---

## 4. Bottom line for a 414M SigLIP2-NaViT + 302M projection head OCR model

1. **Safe:** INT8 (W8A8) everywhere including the vision tower — ≤0.2 pp CER risk, proven on SigLIP-So400m on real NPUs; 4-bit weight-only on the *decoder/LLM* side is also safe (GOT-OCR2 pattern: byte-identical to +0.01 CER).
2. **Research-only:** 4-bit on the SigLIP2 vision tower (one custom ablation says +0.001 nCER, but SigLIP2's W4A4 ImageNet collapse of −32 pp says the encoder representation itself degrades badly — validate on your own OCR eval before trusting it); token pruning beyond ~50% (OCR needs tokens until deep layers); SVD of the 302M projection head at ≥50% rank retention (<1% drop expected by analogy to WSVD/QSVD, but no projector-specific ablation exists).
3. **Impossible today:** 2-bit/ternary vision tower for OCR (−12 to −18 OCRBench points at whole-model level, −7.8 pp ImageNet at tower level, zero production deployments); and any compression scheme for SigLIP2-NaViT with published, validated OCR numbers — none exists, so everything beyond INT8 must be validated empirically on your own eval set.
