# 设计 Token 表（自动生成，勿手改）

由 `python3 tools/gen_tokens.py` 从 `webui/app.css` 提取，共 **50** 个 token 名。
新增/修改 token 后重新运行；`--check` 用于 CI 校验是否落后。

## `:root`

| Token | 值 |
| --- | --- |
| `--surface` | `#0f0f13` |
| `--surface-container-low` | `#15151a` |
| `--surface-container` | `#1a1a20` |
| `--surface-container-high` | `#22222a` |
| `--surface-high` | `#22222a` |
| `--surface-highest` | `#2b2b35` |
| `--on-surface` | `#f1f1f4` |
| `--on-surface-variant` | `#a6a6b2` |
| `--outline` | `#4a4a55` |
| `--outline-variant` | `#2d2d37` |
| `--primary` | `#9ec5ff` |
| `--on-primary` | `#08131f` |
| `--primary-container` | `#1c3a5e` |
| `--on-primary-container` | `#d8e6ff` |
| `--success` | `#4ec47a` |
| `--warning` | `#f0a94c` |
| `--error` | `#ff5a5f` |
| `--prism-violet` | `#b48cff` |
| `--prism-amber` | `#ffc46b` |
| `--scrim` | `rgb(4 4 8 / 0.62)` |
| `--r-xs` | `4px` |
| `--r-sm` | `8px` |
| `--r-md` | `14px` |
| `--r-lg` | `20px` |
| `--r-xl` | `26px` |
| `--r-full` | `999px` |
| `--sp-1` | `4px` |
| `--sp-2` | `8px` |
| `--sp-3` | `12px` |
| `--sp-4` | `16px` |
| `--sp-5` | `24px` |
| `--sp-6` | `32px` |
| `--sp-7` | `40px` |
| `--ease-standard` | `cubic-bezier(0.2, 0, 0, 1)` |
| `--ease-decel` | `cubic-bezier(0.05, 0.7, 0.1, 1)` |
| `--ease-emph` | `cubic-bezier(0.2, 0.8, 0.2, 1)` |
| `--dur-fast` | `120ms` |
| `--dur` | `200ms` |
| `--dur-slow` | `260ms` |
| `--rail` | `76px` |
| `--gap` | `12px` |
| `--topbar-h` | `68px` |
| `--font-sans` | `var(--font-ui)` |
| `--font-ui` | `-apple-system, "SF Pro Text", "Segoe UI", Roboto, "Noto Sans SC", "PingFang SC", sans-serif` |
| `--font-mono` | `"JetBrains Mono", ui-monospace, "SFMono-Regular", "Cascadia Mono", monospace` |
| `--font-display` | `var(--font-ui)` |
| `--z-rail` | `10` |
| `--z-topbar` | `20` |
| `--z-modal` | `100` |
| `--z-toast` | `120` |

## `:root[data-theme="light"]`

| Token | 值 |
| --- | --- |
| `--surface` | `#f6f6f9` |
| `--surface-container-low` | `#efeff4` |
| `--surface-container` | `#e9e9f0` |
| `--surface-container-high` | `#e0e0e9` |
| `--surface-high` | `#e0e0e9` |
| `--surface-highest` | `#d6d6e1` |
| `--on-surface` | `#16161c` |
| `--on-surface-variant` | `#4c4c58` |
| `--outline` | `#82828f` |
| `--outline-variant` | `#c8c8d4` |
| `--primary` | `#0b57d0` |
| `--on-primary` | `#ffffff` |
| `--primary-container` | `#d6e5ff` |
| `--on-primary-container` | `#002045` |
| `--success` | `#17743a` |
| `--warning` | `#8a5300` |
| `--error` | `#b32025` |
| `--prism-violet` | `#6d3fd1` |
| `--prism-amber` | `#9a6200` |
| `--scrim` | `rgb(24 24 34 / 0.28)` |

## `:root[data-amoled="1"]`

| Token | 值 |
| --- | --- |
| `--surface` | `#000` |
| `--surface-container-low` | `#07070a` |
| `--surface-container` | `#0e0e12` |
| `--surface-container-high` | `#16161c` |
| `--surface-high` | `#16161c` |
| `--surface-highest` | `#1e1e26` |
| `--outline-variant` | `#262630` |
