# ADR-0001：Go net 移植允许的唯一第三方依赖 — gopkg.in/yaml.v3

- 状态：Accepted（P2.1，2026-12）
- 决策者：NekoOLMR net 移植线
- 相关：`.omo/plans/go-net-port.md`（依赖政策 / risk-1）、`go/go.mod`、`go/internal/genconfig/emit.go`

## 背景

P2.1 把 Python `net/`（13 个模块）逐包移植到 Go（`go/`，module `neko-olmr/go`），要求与 Python 实现
**行为与输出逐字节一致**（golden 对比，见 `tools/export_net_goldens.py` 与 `go/internal/*/testdata`），
且 `CGO_ENABLED=0` 纯 Go、三平台两架构可交叉编译。

移植中必须处理的 YAML 需求分两类：

1. **解析**：`store`（config.yaml / state.json）、`linkparser`（节点 YAML/分享链接）、`subscriptions`（订阅载荷）、
   `genconfig`（golden 输入）都要读 YAML，而 Go 标准库**没有** YAML 解析器。
2. **生成**：`net/genconfig.py:render_yaml` 用 PyYAML 6 `yaml.safe_dump(allow_unicode=True, sort_keys=False,
   default_flow_style=False)` 产出 mihomo 配置，要求逐字节一致（含**无缩进的块序列**与 PyYAML 标量引号规则）。

## 决策

**唯一允许的第三方依赖是 `gopkg.in/yaml.v3`（v3.0.1）**，且只用于「解析」与「非逐字节敏感的 YAML 读取」。
生成 mihomo 配置的 `render_yaml` **不使用** yaml.v3 的 Encoder：`go/internal/genconfig/emit.go` 是手写的
最小 YAML 块风格发射器（仅覆盖 genconfig 会产出的节点形状），因为 yaml.v3 的 Encoder 无法复现
PyYAML 的 indentless sequences 与标量引号规则（计划 risk-1 明确允许这一手写发射器）。

依赖约束（CI `go-net` job 会断言）：

- `go list -m all` 的第三方模块数 **≤ 3**（当前仅 `gopkg.in/yaml.v3` 与其测试依赖 `gopkg.in/check.v1`）。
- 新增任何依赖必须新开 ADR 说明「为什么标准库/既有代码不行」与「回退路径」。

## 许可证

`gopkg.in/yaml.v3` v3.0.1 为 **MIT / Apache-2.0 双许可**（上游 `LICENSE` 文件同时包含两份文本，版权归 Canonical Ltd.）。
项目内部使用，不引入 copyleft 义务。

## 备选方案与否决理由

| 备选 | 否决理由 |
|---|---|
| 只用标准库 | 标准库无 YAML 解析；`encoding/json` 读不了 config.yaml / 订阅载荷 |
| 手写 YAML 解析器 | 订阅/节点 YAML 需完整解析（flow/block、多文档、锚点、标量类型）；手写解析器风险远大于一个成熟依赖 |
| `github.com/goccy/go-yaml` / `sigs.k8s.io/yaml` | 同为第三方依赖但体积/行为与本决策无异；不减少依赖数，yaml.v3 是事实标准且 API 稳定 |
| 用 yaml.v3 的 Encoder 直接做 render_yaml | 无法逐字节复现 PyYAML safe_dump（缩进/引号差异），golden 必红；故改为手写发射器 + 解析仍用 yaml.v3 |

## 退出条件（Exit condition）

满足任一即可移除 yaml.v3 并把本 ADR 标为 Superseded：

1. P3 阶段 `nekomo` 自带 YAML 解析能力，`go/` 直接复用其实现；
2. 手写解析器覆盖 golden 全部解析用例（`linkparser`/`store`/`subscriptions`），且不再需要读任意 YAML。

## 影响

- `go.mod` 只允许 `require gopkg.in/yaml.v3 v3.0.1`。
- 任何新依赖需 ADR + 主代理批准；CI 的 `第三方依赖 <= 3` 检查是硬门。
