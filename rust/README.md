# rust/ — NekoOLMR 网关 Rust 骨架（P1.1）

P1.1 `rust-gateway-skeleton` 的 Rust 工作区：只实现**只读面**，与 Python 网关（`gateway/gateway.py`）并存、不切流。
计划：`.omo/plans/rust-gateway-skeleton.md`；契约资产：`contracts/`；一致性探针：`contracts/conformance/probes.json`。

## 工作区结构

```
rust/
├── Cargo.toml                 # workspace（resolver=2, edition 2021, MIT）
├── Cargo.lock
├── rust-toolchain.toml        # channel = "stable"（不锁具体版本）
├── DEPS.md                    # 每条直接依赖的用途/许可证/不可省理由/被否替代
├── .gitignore                 # target/
├── scripts/check.sh           # 本地检查脚本（POSIX sh）
└── crates/
    ├── olmr-registry/         # 库：v1/v2 registry 加载、v2 派生镜像、RegistryStore 热读版本号、alias_entries
    └── olmr-gateway/          # 二进制 olmr-gateway：/health / /v1/models /ui /outputs /api/ui/overview
```

## 构建与运行

```sh
# 全工作区检查 / 单测
cargo check --workspace --manifest-path rust/Cargo.toml
cargo test --workspace --manifest-path rust/Cargo.toml

# release 构建（conformance --impl rust 需要）
cargo build --release --manifest-path rust/Cargo.toml -p olmr-gateway

# 本地运行（缺省读 env GATEWAY_REGISTRY / GATEWAY_PORT=8100 / GATEWAY_HOST=127.0.0.1）
cargo run -p olmr-gateway -- --config gateway/registry.json --port 8100

# 一致性探针（P1.1 只支持 6 条只读探针）
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip

# 一键本地检查（cargo check → test → release build → conformance 6 探针）
sh rust/scripts/check.sh
```

`rust/scripts/check.sh` 在缺少 `cargo` 时打印 `cargo 未安装（工具链缺失，跳过 Rust 检查）` 并 **exit 0**——不阻断 `tools/check.sh` 的 Python 门禁；其余步骤任一失败即非零退出，全部通过末行打印 `RUST CHECK OK`。

## 本机工具链现状

- 本机：`/usr/bin/cargo`、`/usr/bin/rustc`（`cargo 1.101.0`，Arch 系统包），**无 `rustup`**。
- 因此本机无法 `rustup target add`，交叉目标（`*-linux-musl`、`aarch64-apple-darwin`、`x86_64-pc-windows-msvc`）只能在 CI 的 `rust-skeleton` job 验证；本机只能原生（`x86_64-unknown-linux-gnu`，动态 glibc）验证。
- CI：`.github/workflows/ci.yml` 的 `rust-skeleton` job，三平台 5 项矩阵：
  `x86_64-unknown-linux-musl`、`aarch64-unknown-linux-musl`（静态 musl）、`aarch64-apple-darwin`（macos-14）、`x86_64-apple-darwin`（macos-13）、`x86_64-pc-windows-msvc`（best-effort，`continue-on-error: true`）。
  musl 项断言 `file` 输出 `statically linked` 且 `ldd` 报 `not a dynamic executable`；`x86_64-unknown-linux-musl` 项额外跑 conformance 6 探针子集。

## P1.1 范围与非目标

**范围内**：registry 快照 + 热读 `config_version`、`/health`、`/`、`/v1/models`（弱 ETag/304、别名卡、GP 透传卡、插件卡形态函数）、静态 `/ui` + `/ui/assets/*`、`/outputs`、`/api/ui/overview` 最小骨架（gzip + ETag）、`tools/conformance.py --impl rust`。

**非目标**（P1.2–P1.8 / P5）：代理转发与方言、流式/重试/限流、costing/metrics/结算、`/v1beta/*`、其它 `/api/ui/*` 数据面、网络层、插件运行时、`webui/` 嵌入二进制、切流开关（`OLMR_EDGE`）、Python 退出。

### P1.1 探针映射（`contracts/conformance/probes.json`，22 条中本计划只做 6 条）

| 探针 id | P1.1 | 归属 |
|---|---|---|
| `health`、`root`、`v1_models`、`etag_304` | ✅ | P1.1（T2） |
| `ui_overview`、`gzip` | ✅ | P1.1（T3） |
| `v1beta_models` | ❌ | P1.3 `rust-dialects` |
| `ui_metrics`、`ui_analysis`、`ui_billing`、`ui_settlement`、`ui_metrics_history`、`ui_storage` | ❌ | P1.5 `rust-costing-metrics` |
| `net_status` | ❌ | P2 Go 控制面 |
| `error_unknown_model`、`error_bad_json` | ✅ | P1.2 `rust-proxy-streaming` |
| `sse_ok`、`fault_429`、`fault_500`、`fault_hang`、`fault_slow`、`fault_cut` | ✅ | P1.2 / P1.4 |

`/api/ui/overview` 的 `sessions/blacklist/online/probes/metrics/metrics24h` 只出空数组/零值，`gpu` 只出 `{available:false,error:null}`——**不伪造指标**，真实数据面归 P1.5。

## P1.2 范围（`rust-proxy-streaming`）

**范围内**：`/v1/chat/completions` 非流式转发（`upstream_model` 映射、`Bearer` key、共享 gzip、无 ETag）、SSE 流式转发
（逐帧转发 + 收尾/错误帧规则，不合成 `finish_reason:"stop"`，不压缩）、上游连接池（`reqwest` + rustls/webpki-roots）、
代理四模式（`inherit/direct/always/on_error`，`on_error` 连接级兜底）、错误形状（`errors.rs` 分类器/`neko.upstream_error`/
`backend_unavailable`/`proxy_config_error`）。单次尝试（`attempts=1`），重试/策略引擎归 P1.4；模态工具/退化保护归 P1.6。

```sh
# P1.2 一致性探针（14 条全绿）
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut

# 全量 22 条（其余 8 条预期 FAIL，归 P1.3/P1.5/P2）
python3 tools/conformance.py --impl rust --json-out /tmp/conf-rust-full.json

# 一键本地检查（cargo check → test → release build → conformance 14 探针）
sh rust/scripts/check.sh
```

**非目标**（归后续计划）：P1.3 方言端点（`/v1/completions`、`/v1/responses`、`/v1/messages`、`/v1beta/*`、完整 `/GP` 镜像）；
P1.5 costing/metrics/结算；P1.6 模态工具与退化保护；P1.8 切流开关（`OLMR_EDGE`）。P1.4 策略/重试见下节。

## P1.3 范围（`rust-dialects`）

**范围内**：`/v1/completions`（不调用 `gp_translate`）、`/v1/responses`（仅非流式）、`/v1/messages`（Anthropic 方言 + tools + 流式）
与 `/v1/messages/count_tokens`、`/v1beta/models` 与 `/v1beta/models/{model_path}`（Gemini 非流式 + `:streamGenerateContent` 流式）、
`/GP` 前缀镜像作用域（`/GP` → 307 `/GP/v1/models`；`/GP/*` 改写 path；GP 作用域 `/v1/models` 仅 canonical 团组卡 + 整体面追加
`passthrough=true` 团队卡）、上游模型名映射（`upstream_model`）、多方言错误形状（`openai`/`responses`/`anthropic`/`gemini`/`ollama` 纯函数）
与共享调用辅助（`dialect.rs`/`gp.rs`/`teams.rs`）。**不新增直接依赖**（`rust/DEPS.md`）。

```sh
# P1.3 一致性探针（15 条全绿；替代 P1.2 的 14 探针命令）
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut,v1beta_models

# 全量 22 条（其余 7 条预期 FAIL，归 P1.5/P2：ui_metrics/ui_analysis/ui_billing/ui_settlement/ui_metrics_history/ui_storage/net_status）
python3 tools/conformance.py --impl rust --json-out /tmp/conf-rust-full.json

# 一键本地检查（cargo check → test → release build → conformance 15 探针）
sh rust/scripts/check.sh
```

**边界指引**（归后续计划）：单次尝试 `attempts=1`、`PolicyEngine`/重试/hedge/冷却/本地限流桶归 **P1.4 `rust-policy-retry`**
（届时 `messages`/gemini 的 429/5xx 也可能改为 503 `neko.upstream_error`）；`_record_call`/metrics、`count_tokens::deepseek_count`
钩子（恒 `None`）、`est_ctx_hint`（仅取 `max_tokens`）归 **P1.5 `rust-costing-metrics`**；`_media_only_kind` 400 校验、模态工具/退化保护、
`/v1/images|videos` 归 **P1.6 `rust-modalities-tools`**；`X-Session-ID` 亲和/黑名单归 P1.7；`OLMR_EDGE` 切流归 **P1.8**。
`completions`/`responses`/`messages` 不在 conformance 探针内，以 `tests/{completions,responses,anthropic,count_tokens,gemini,gp_mirror}.rs` 单测与
Python 转换函数对照为证。

## P1.4 范围（`rust-policy-retry`）

**范围内**：bluegraph `compile_graph` JSON 合约与校验（`bluegraph.rs`，7 预设逐字段等于 `contracts/fixtures/bluegraph_compile_graph.json`）、
`PolicyEngine` 八类错误×动作（`policy.rs`，`DEFAULT_POLICY`/`Action`/预设 `off`/`cheap`/`standard`/`robust`/`aggressive`/`persist`/`cool`）、
重试循环（`retry.rs` + `chat_proxy.rs`/`sse.rs` 接线：策略裁决、换后端、冷却、413 压缩重试、transport 连接级重试、本地限流桶）、
hedge/adaptive 对冲与重试预算（`hedge.rs`：`hedge_plan`/`recent_p50_ms`/`hedge_post_json`/`hedge_open_stream`）、
本地限流桶 rpm/tpm/并发 + cooldown 持久化（`limits.rs`，桶键 `(provider, account)`）。不变量：**429 永不透传**
（`fault_429` → 503 `neko.upstream_error`，`attempts` 由 1 变 2）、读超时永不重试（`fault_hang` → `backend_unavailable`）、
`pinned` 模型永不换后端、本地 429 仅 `neko.local_rate_limit` 且带 `Retry-After`。**不新增直接依赖**（`rust/DEPS.md`）。

```sh
# P1.4 一致性探针（14 条全绿；与 P1.2 同一探针集）
python3 tools/conformance.py --impl rust --only health,root,v1_models,etag_304,ui_overview,gzip,error_unknown_model,error_bad_json,sse_ok,fault_429,fault_500,fault_hang,fault_slow,fault_cut

# 全量 22 条（其余 8 条预期 FAIL，归 P1.3/P1.5/P2）
python3 tools/conformance.py --impl rust --json-out /tmp/conf-rust-full.json

# 一键本地检查（cargo check → test → release build → conformance 14 探针）
sh rust/scripts/check.sh
```

**边界指引**：`PolicyState` 的计数（`hedge_launches`/`hedge_wins`/`retries`/`exhausted`/`local_limited`/`cooldown_disabled`/`payload_413`）
与 `notifications` 到 `/api/ui/metrics`、`_record_call` 归 **P1.5 `rust-costing-metrics`**；模态工具/`_media_only_kind`/退化保护归
**P1.6 `rust-modalities-tools`**；方言端点（`/v1/completions`、`/v1/responses`、`/v1/messages`、`/v1beta/*`、完整 `/GP` 镜像）归
**P1.3 `rust-dialects`**；`OLMR_EDGE` 切流归 **P1.8 `rust-shadow-cutover`**。P1.4 不新增 conformance 探针（探针集冻结），
策略语义由 `tests/{bluegraph_compile,policy_engine,limits,retry_integration,hedge_budget}.rs` 固化。

## 依赖纪律

直接依赖白名单见 `rust/DEPS.md`（`axum`、`tokio`、`serde`、`serde_json`、`sha1`、`flate2`、`reqwest`、`futures-util`，≤ 20 预算）。禁止 `openssl-sys`/`native-tls`/`libz-sys`；P1.2 起出站 TLS 只允许 `rustls` + `webpki-roots`。

## 证据

`.omo/evidence/rust-gateway-skeleton/README.md`（P1.1 T1–T5 命令、退出码、结论索引）；
`.omo/evidence/rust-proxy-streaming/README.md`（P1.2 T1–T5 索引）；
`.omo/evidence/rust-policy-retry/README.md`（P1.4 T1–T5 索引）。
`.omo/evidence/rust-dialects/README.md`（P1.3 T1–T5 索引）。
