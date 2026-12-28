# rust/ 直接依赖清单（ADR 摘要）

计划：`.omo/plans/rust-gateway-skeleton.md`（P1.1）。用户硬约束：最大程度减少外部依赖、不允许功能降级、可分发静态软件（不依赖系统动态库）。

## 禁止项（硬红线）

- **禁止 `openssl-sys` / `native-tls` / `libz-sys`**：会引入系统 C 动态库（OpenSSL / zlib），破坏静态可分发与「零外部动态库」约束。
- **P1.2 起出站 TLS 只允许 `rustls` + `webpki-roots`**（纯 Rust 实现 + 内置根证书，不读系统 CA 存储）。
- 不使用 cargo build script 调外部命令；`gzip` 用 `flate2` 的 `rust_backend`（纯 Rust，不拉 zlib C）。

## 当前直接依赖（T1 已落，对应 `Cargo.lock` 实际解析版本）

| crate | 版本 | 许可证 | 用途 | 不可省理由 | 被否替代（及否决理由） |
|---|---|---|---|---|---|
| `serde` | 1（1.0.230） | MIT OR Apache-2.0 | `AliasEntry` 等类型派生的序列化/反序列化（`features=["derive"]`） | `serde_json` 的类型绑定需要 serde trait；手写 `to_value` 对 `AliasEntry` 冗余且易错 | 纯 `serde_json::Value` 构造：可省 derive 但丢掉强类型 `AliasEntry`，T2 起卡片结构体同样需要 serde |
| `serde_json` | 1（1.0.157） | MIT OR Apache-2.0 | registry JSON 解析/序列化（`Value`、`Map`，保序由 `Map` 的 `BTreeMap` 默认实现，未启用 `preserve_order`） | registry 文档是动态 JSON，`gateway/registry.py` 语义依赖任意嵌套键；手写 JSON 解析器成本与风险远高于依赖本身 | `json`（同质，但生态与 `serde` 绑定不如 serde_json 直接）；`simd-json`（引入 SIMD/更多传递依赖，无必要） |

`cargo tree -p olmr-registry --depth 1` 应只显示 `serde` / `serde_json`。

## P1.1 直接依赖白名单（上限 6，≤ A6 预算 20；T2/T3 落表时更新）

| crate | 版本 | 许可证 | 用途 | 状态 | 被否替代（及否决理由） |
|---|---|---|---|---|---|
| `serde` | 1 | MIT OR Apache-2.0 | 结构体序列化/反序列化 | T1 已落 | 见上 |
| `serde_json` | 1 | MIT OR Apache-2.0 | JSON 编解码（registry、HTTP JSON、ETag 输入） | T1 已落 | 见上 |
| `axum` | 0.8（T2 定） | MIT | HTTP 路由/JSON 响应/304 | T2 计划落 | `hyper` 裸用（路由/抽取手写，代码量更大）；`actix-web`（依赖更重、运行时生态耦合）；`tiny_http`（无异步、T2 流式转发不适用） |
| `tokio` | 1（T2 定，`features=["rt-multi-thread","net","macros","signal"]`） | MIT | 异步运行时 + 信号处理 | T2 计划落 | 同步线程池手写 HTTP（无法承载 T2 SSE 流式转发与 T3 并发） |
| `sha1` | 0.10（T2 定） | MIT OR Apache-2.0 | 纯 Rust SHA-1，弱 ETag `W/"<sha1 hex>"` 对齐 `gateway/gateway.py:6679` | T2 计划落 | `sha2`（算法不同，与 Python `hashlib.sha1` 不一致）；`ring`（含 C/asm，违反纯 Rust 倾向） |
| `flate2` | 1（T3 定，`default-features=false, features=["rust_backend"]`） | MIT OR Apache-2.0 | gzip 响应（`gzip` 探针，>1024 字节才压） | T3 计划落 | `libz-sys`/系统 zlib（**禁止**，动态库依赖）；`zlib-rs`（更重的新实现，无必要） |

## 记账规则

- 新增任何白名单外依赖前，先在本表补一行（用途 / 不可省理由 / 被否替代），并过 `cargo tree | grep -iE 'openssl|native-tls|libz-sys'` 无命中门禁。
- `Cargo.lock` 随工作区提交（应用仓库惯例），确保可复现构建。
