# PVL-A 调研备忘录（PaddleOCR-VL 0.9B）— librarian bg_ae2779b8 / ses_e31d96bb5ffecx9jpKgd2ybXey，2026-11-12

## 1. 模型源与可达性（本机实测）
- HuggingFace: `PaddlePaddle/PaddleOCR-VL`（v1），另有 `-1.5`、`-1.6`、`-1.6-GGUF` — https://huggingface.co/PaddlePaddle/PaddleOCR-VL
- ModelScope: `PaddlePaddle/PaddleOCR-VL`（492K 下载）与 `PaddlePaddle/PaddleOCR-VL-1.6` — https://modelscope.cn/api/v1/models/PaddlePaddle/PaddleOCR-VL
- 实测可达性：ModelScope **200 OK (1.3s)**；hf-mirror **200 OK (4.9s)**；huggingface.co **TIMEOUT (20s)** → ModelScope 主源

## 2. 推理栈
- **非 Qwen 系**：NaViT 风格动态分辨率视觉编码器 + **ERNIE-4.5-0.3B** LLM（百度自研），合计 958,588,736 参数 BF16
- **全管线两段式**：PP-DocLayoutV3 版面模型 → 0.9B VLM 逐裁剪块读 → 合并；VLM 单独 ≠ PaddleOCR-VL
  — https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL.en.md
- 三条运行路径：(a) PaddlePaddle 原生引擎（默认，全管线）；(b) transformers 引擎（`PaddleOCRVL(engine="transformers")`，1.5/1.6 需 transformers≥5.0）；(c) vLLM/SGLang/FastDeploy 只跑 VLM（版面仍在客户端 Paddle）

## 3. 许可与体积
- **Apache-2.0**（商用可）：ModelScope API `"License":"apache-2.0"` + HF card badge
- VLM 权重 `model.safetensors` = **1.92 GB**（1,917,255,968 B，BF16）；ModelScope 总存储 **2.14 GB**
- 版面模型 PP-DocLayoutV3：独立仓 `PaddlePaddle/PP-DocLayoutV3`（数十 MB 级，inference.pdiparams 212MB）

## 4. CPU 可行性
- x64 CPU 名义支持，但官方文档明言 VL 系列 “**CPU inference is not recommended**”；无官方 CPU 延迟数据
- 厂商 GPU 吞吐：A100 单卡 ~1.0–1.4 页/s（batch 512）；vLLM/SGLang/FastDeploy 均不支持 CPU
- 结论：本机 8GB NVIDIA GPU 上跑（1.92GB BF16 VLM 放得下），CPU 路线放弃

## 5. 服务化
- **无官方 FastAPI 示例**。两个自建选项：(a) `paddleocr genai_server --backend vllm`（8118 端口 /v1，OpenAI 兼容，**只服务 VLM 不含版面**，官方警告勿直接喂整页图）；(b) 全管线 HTTP：Docker Compose (8080) 或 `paddlex --serve --pipeline PaddleOCR-VL`（单请求串行）
- 官方托管 API（AI Studio `PaddleOCRClient().parse_document`）默认 VL-1.6，需 access token，~3000 页/日配额

## RECOMMENDATION（采纳）
ModelScope 下载（`modelscope download PaddlePaddle/PaddleOCR-VL`）+ **PaddlePaddle 原生 GPU 引擎**
（`paddlepaddle-gpu` + `pip install "paddleocr[doc-parser]"`，`PaddleOCRVL().predict()` 全管线）；
vLLM-only 弃用（丢版面）；CPU 路线弃用（官方不推荐）。

## 来源清单（6 URL）
1. https://huggingface.co/PaddlePaddle/PaddleOCR-VL
2. https://modelscope.cn/api/v1/models/PaddlePaddle/PaddleOCR-VL
3. https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PaddleOCR-VL.en.md
4. https://paddleocr.dev/paddleocr-vl
5. https://github.com/PaddlePaddle/PaddleOCR/discussions/16822
6. https://huggingface.co/docs/transformers/model_doc/paddleocr_vl
