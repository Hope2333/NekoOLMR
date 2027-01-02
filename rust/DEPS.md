# rust/ 直接依赖清单（ADR 摘要）

计划：`.omo/plans/rust-gateway-skeleton.md`（P1.1）。用户硬约束：最大程度减少外部依赖、不允许功能降级、可分发静态软件（不依赖系统动态库）。

## 禁止项（硬红线）

- **禁止 `openssl-sys` / `native-tls` / `libz-sys`**：会引入系统 C 动态库（OpenSSL / zlib），破坏静态可分发与「零外部动态库」约束。
- **P1.2 起出站 TLS 只允许 `rustls` + `webpki-roots`**（纯 Rust 实现 + 内置根证书，不读系统 CA 存储）。
- 不使用 cargo build script 调外部命令；`gzip` 用 `flate2` 的 `rust_backend`（纯 Rust，不拉 zlib C）。

## 当前直接依赖（T1/T2 已落，对应 `Cargo.lock` 实际解析版本）

| crate | 版本 | 许可证 | 用途 | 不可省理由 | 被否替代（及否决理由） |
|---|---|---|---|---|---|
| `serde` | 1（1.0.230） | MIT OR Apache-2.0 | `AliasEntry` 等类型派生的序列化/反序列化（`features=["derive"]`） | `serde_json` 的类型绑定需要 serde trait；手写 `to_value` 对 `AliasEntry` 冗余且易错 | 纯 `serde_json::Value` 构造：可省 derive 但丢掉强类型 `AliasEntry`，T2 起卡片结构体同样需要 serde |
| `serde_json` | 1（1.0.157，`features=["preserve_order"]`） | MIT OR Apache-2.0 | registry JSON 解析/序列化（`Value`、`Map`；启用 `preserve_order` → `Map` 为 `IndexMap` 保 registry 插入序，`/v1/models` 卡片顺序与 Python 一致） | registry 文档是动态 JSON，`gateway/registry.py` 语义依赖任意嵌套键；手写 JSON 解析器成本与风险远高于依赖本身 | `json`（同质，但生态与 `serde` 绑定不如 serde_json 直接）；`simd-json`（引入 SIMD/更多传递依赖，无必要） |
| `axum` | 0.8（0.8.9） | MIT | HTTP 路由（`/`、`/health`、`/v1/models`）、JSON 响应与 304/ETag 头 | T2 起全部 HTTP 面；手写 HTTP/1.1 解析无法承载 T3 SSE 流式与并发 | `hyper` 裸用（路由/抽取手写，代码量更大）；`actix-web`（依赖更重、运行时生态耦合）；`tiny_http`（无异步） |
| `tokio` | 1（1.55.1，`features=["rt-multi-thread","net","macros","signal","time","io-util"]`；`time`/`io-util` 为 P1.2 T2 补：读超时/流式逐块读取与测试假上游） | MIT | 异步运行时 + TCP 监听 + 信号优雅退出 | axum 的运行时依赖；`#[tokio::main]` 与 `TcpListener::bind` | 同步线程池手写 HTTP（无法承载 T2 SSE 流式转发与 T3 并发） |
| `sha1` | 0.10（0.10.7） | MIT OR Apache-2.0 | 纯 Rust SHA-1，弱 ETag `W/"<sha1 hex>"` 对齐 `gateway/gateway.py:6679` | 与 Python `hashlib.sha1` 字节一致；纯 Rust 无 C | `sha2`（算法不同，ETag 字节不一致）；`ring`（含 C/asm，违反纯 Rust 倾向） |
| `flate2` | 1（`default-features=false, features=["rust_backend"]`） | MIT OR Apache-2.0 | gzip 响应压缩（`/api/ui/overview` body > 1024 字节且 `Accept-Encoding: gzip`，对齐 `gateway/gateway.py:2342` `GZipMiddleware(minimum_size=1024)` 与 `gzip` 探针） | 纯 Rust `rust_backend`（miniz_oxide），无 C/系统动态库，满足静态可分发与「零外部动态库」；`zlib` 是 `rust_backend` 之外的 C 实现被显式禁用 | `libz-sys`/系统 zlib（**禁止**，动态库依赖）；`zlib-rs`（更重的新实现，无必要）；不压缩（`gzip` 探针必红） |
| `reqwest` | 0.12（0.12.28，`default-features=false, features=["rustls-tls-webpki-roots","socks"]`） | MIT OR Apache-2.0 | 出站 HTTP 客户端：池化 `Client`（connect 10s / `read_timeout` / keepalive 8 / 空闲 90s）、`Proxy::all`（含 socks5）、rustls TLS | 计划硬约束：TLS 仅 rustls + webpki-roots（纯 Rust + 内置根证书，不读系统 CA、不拉 OpenSSL）；自带连接池、单次读超时、HTTP 代理与 socks5；不启用 `stream`/`json`/`gzip`/`http2`（正文用 `Response::chunk()`/`bytes()`，mock 上游 HTTP/1.0/1.1） | `hyper`+`hyper-rustls` 裸用（要手写池/代理/超时/重定向）、`ureq`（同步/无 socks5/无流式）、`curl` crate（libcurl C 依赖，违反禁止项） |
| `futures-util` | 0.3（0.3.34，`default-features=false, features=["std"]`） | MIT OR Apache-2.0 | SSE 流式响应体：`stream::unfold` 把 `tokio::sync::mpsc::Receiver` 转成 `Stream` 交给 `axum::body::Body::from_stream`（P1.2 T4） | `Body::from_stream` 需要 `TryStream`，标准库/axum 不提供 `Stream` 适配器；`futures-util` 原本已由 axum 传递引入（未新增传递依赖），仅提升为直接依赖 | `tokio_stream`（新引入独立 crate，功能同质）；手写 `Stream` impl（样板代码 + pin 处理，无收益） |

| `indexmap` | 2（2.14.0） | MIT OR Apache-2.0 | `serde_json` `preserve_order` 的传递依赖（非直接依赖） | 保 registry 文档 `models` 键插入序，否则 `Map` 用 `BTreeMap` 按字母序改写 `/v1/models` 顺序（T2 缺陷：Python `conf-ok` 首、Rust 变成 `conf-429` 首） | `BTreeMap` 默认序（顺序与 Python 不一致，已否）；手写保序 JSON 解析器（成本/风险远高于一个纯 Rust 传递依赖） |

`cargo tree -p olmr-registry --depth 1` 应只显示 `serde` / `serde_json`；
`cargo tree -p olmr-gateway --depth 1` 应只显示 `axum`/`tokio`/`serde`/`serde_json`/`sha1`/`flate2`/`futures-util`/`reqwest`/`olmr-registry`（9 个直接依赖，≤ A6 预算 20）。

传递依赖说明（P1.2 T2/T4）：`reqwest` 经 `rustls-tls-webpki-roots` 传递引入 `rustls` 与 `webpki-roots`（MPL-2.0，文件级弱 copyleft，仅传递、仅用于出站 TLS），以及 `ring`（纯 Rust/asm，无 C 系统动态库）；`futures-util` 由 axum 传递引入，P1.2 T4 起提升为直接依赖（`Body::from_stream` 需要 `Stream` 适配器）。`cargo tree | grep -iE 'openssl|native-tls|libz-sys'` 必须无命中。

**P1.4 `rust-policy-retry` 无新增直接依赖**（策略/限流/bluegraph/hedge 全为纯逻辑，只用 `std` 与既有 `serde_json`/`tokio`）；`tokio` 的 `time`/`io-util` 已由 P1.2 T2 启用（本计划只补 `reqwest` 行到上表，不动版本）；`cargo tree -p olmr-gateway --depth 1` 直接依赖集合与 P1.2 一致。

## P1.1 直接依赖白名单（上限 6，≤ A6 预算 20；T2/T3 落表时更新）

| crate | 版本 | 许可证 | 用途 | 状态 | 被否替代（及否决理由） |
|---|---|---|---|---|---|
| `serde` | 1 | MIT OR Apache-2.0 | 结构体序列化/反序列化 | T1 已落 | 见上 |
| `serde_json` | 1（`preserve_order`） | MIT OR Apache-2.0 | JSON 编解码（registry、HTTP JSON、ETag 输入） | T1 已落（T2 启 `preserve_order`） | 见上 |
| `axum` | 0.8（T2 定） | MIT | HTTP 路由/JSON 响应/304 | T2 已落 | `hyper` 裸用（路由/抽取手写，代码量更大）；`actix-web`（依赖更重、运行时生态耦合）；`tiny_http`（无异步、T2 流式转发不适用） |
| `tokio` | 1（T2 定，`features=["rt-multi-thread","net","macros","signal"]`） | MIT | 异步运行时 + 信号处理 | T2 已落 | 同步线程池手写 HTTP（无法承载 T2 SSE 流式转发与 T3 并发） |
| `sha1` | 0.10（T2 定） | MIT OR Apache-2.0 | 纯 Rust SHA-1，弱 ETag `W/"<sha1 hex>"` 对齐 `gateway/gateway.py:6679` | T2 已落 | `sha2`（算法不同，与 Python `hashlib.sha1` 不一致）；`ring`（含 C/asm，违反纯 Rust 倾向） |
| `flate2` | 1（T3 定，`default-features=false, features=["rust_backend"]`） | MIT OR Apache-2.0 | gzip 响应（`gzip` 探针，>1024 字节才压） | T3 已落 | `libz-sys`/系统 zlib（**禁止**，动态库依赖）；`zlib-rs`（更重的新实现，无必要） |
| `reqwest` | 0.12.28（P1.2 T2 落，`default-features=false, features=["rustls-tls-webpki-roots","socks"]`） | MIT OR Apache-2.0 | 出站 HTTP 客户端（池化/代理四模式/rustls） | P1.2 T2 已落 | 见上（`hyper`+`hyper-rustls` 裸用、`ureq`、`curl`） |

## 记账规则

- 新增任何白名单外依赖前，先在本表补一行（用途 / 不可省理由 / 被否替代），并过 `cargo tree | grep -iE 'openssl|native-tls|libz-sys'` 无命中门禁。
- `Cargo.lock` 随工作区提交（应用仓库惯例），确保可复现构建。
