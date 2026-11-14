# REGISTRY-SCHEMA — gateway/registry.json 字段说明

NekoOLMR 网关（8100）的模型注册表 `gateway/registry.json`。本文档记录全部字段
与「预留 = 当前忽略」语义，作为后续多帐号 / 编组 / 暴露策略（C11 等）的 schema 契约。

## 顶层键

| 键 | 类型 | 说明 |
|----|------|------|
| `default` | str | 默认模型名（`resolve(None)` 返回它） |
| `idle_seconds` | int | 本地后端空闲回收秒数（`GATEWAY_IDLE` 可覆盖） |
| `port_pool` | list[int] | 本地后端端口池 |
| `models` | dict[str, cfg] | 模型注册表（主表） |
| `image_models` | dict[str, cfg] | 图像模型注册表（`/v1beta` 域） |
| `online_groups` | list | 在线后端编组（预存在，`/api/ui/registry` 管理） |
| `templates` | dict | 配置模板（预存在，`/api/ui/registry` 管理） |

> 网络层（todo 10–13）相关顶层键如 `net` 若存在，属 `config/net.json` 域，勿在此改。

## 模型字段（models / image_models 内每项）

### 路由决策字段（**参与**路由，改动会改变行为）

| 字段 | 类型 | 说明 |
|------|------|------|
| `backend` | str | `llama` / `online` / `router` / `auto` |
| `model_prefix` | list[str] | 在线后端前缀匹配（`resolve()` 用） |
| `upstream_model` | str | registry 键 ≠ 上游模型名时的真实上游名 |
| `tiers` | list[str] | router 档位（低→高，每项为已注册模型名） |
| `prefer` | list[str] | router 偏好档（可选） |
| `path` / `base_url` / `key_path` / `proxy` | str | 后端定位（本地路径 / 在线 URL / 密钥 / 代理） |

### 元数据字段（不参与路由，仅展示/记录）

`kind`、`ctx`、`ctx_source`、`max_output`、`device`、`n_gpu_layers`、`threads`、
`cache_type`、`params`、`quant`、`estimate`、`mmproj`、`note`、`provider`、
`cost`、`modalities`、`reasoning`、`tool_call`、`attachment`、`temp`、`top_p`、
`top_k`、`presence_penalty`、`extra_args`、`override`、`spec_type`、`spec_n_max`、
`mtp`、`docparse_url`、`url`、`group`（在线编组，预存在且**活跃**，非预留）。

### 预留字段（todo 15：只接受不实现）

以下字段**允许写入并原样保留**，但**不参与**路由决策（路由仍按
`backend` / `model_prefix` / `resolve`）。默认值仅语义，不注入、不读取。
非法值启动即报错（`gateway/gateway.py` 启动校验 + `/api/ui/registry` 热编辑校验），
不静默接受。

| 字段 | 类型 | 默认 | 语义（当前忽略） |
|------|------|------|------------------|
| `accounts` | list | `[]` | 多帐号池（未来按帐号轮换/独立出口，C11） |
| `exposure` | `"group"` \| `"raw"` | `"group"` | 暴露策略（编组 vs 原始透传） |
| `priority` | int | `0` | 同组内优先级（越大越优先，未来编组用） |
| `canonical_model_id` | str | `""` | 上游规范模型 id（modelsync 已写，仅记录） |

> `canonical_model_id` 已由 `tools/modelsync.py`（todo 14）写入部分模型；本字段
> 仅作记录，不参与路由。`accounts` / `exposure` / `priority` 为纯预留，当前无任何
> 读取方。

## 预留 = 当前忽略（设计契约）

1. **不实现多帐号轮换**：`accounts` 仅被接受与保留，无轮换逻辑。
2. **不实现编组**：`exposure` / `priority` 仅被接受与保留，无编组路由。
3. **不改 `/v1/models` 输出形状**：`model_card()` 不输出预留字段（透传默认关闭）。
4. **路由不变**：`resolve()` 与 `backend` / `model_prefix` 逻辑零改动。

## 未来计划交叉引用

- **C11**（随 `accounts` / 多帐号）：按后端指定独立出口节点 + 多帐号轮换。
  届时加 `accounts` 后路由仍不变（本计划 IS-5 已固化该延期）。
- 编组 / 暴露策略（`exposure` / `priority`）后续 plan 落地，本计划仅预留 schema。
