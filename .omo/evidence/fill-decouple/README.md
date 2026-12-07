# 填充色与文字钳制解耦（结构件跟随深/浅色阶）

## 根因
`themeVars` 先按「文字可读性」把主题色明度钳到暗 55–88 / 亮 25–60，然后**同一份被钳制的色**同时用于 `--primary`、`--primary-container`、`--primary-fill`。
→ 用户点深色阶（如 #1e3760）时，填充被抬成 #a3b0c6 浅灰蓝，开关/按钮等结构件全部变浅 —— 即反馈的“降级”。

## 修法
- 新增 `rawAccent`：来自用户选中色，仅做宽安全界（L 6–94）与配色模式（鲜艳/高对比/灰 A-C/墨水屏）变换，**不做文字钳制**。
- `--primary`（文字）仍走可读性钳制；`--primary-container`（深族着色底）与 `--primary-fill`（选中填充）改用 `rawAccent`。
- 结构件跟随填充：`.switch input:checked + i` 用 `--primary-fill`、滑块用 `--on-primary-fill`；`input[type=range|checkbox|radio]`、`progress` 用 `accent-color: var(--primary-fill)`。

## 实测
- accent=#1e3760（深）：fill=#1e3760、ink=#edeff2、switch 轨道 rgb(30,55,96)、container=#141b2a；文字 --primary 仍可读 #a3b0c6。
- accent=#9ec5ff（默认）：fill=#9ec5ff、ink=#13181f（深字）——与改前一致，无回归。
- 门禁：bun 13 pass / 254 断言；UI 审计 78 OK；pytest 952 passed。
