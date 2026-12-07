# 主题选项升级（色阶可点 / 背景绑定 / 预设多行 / 纯黑·墨水屏开关）

## 交付
- **色阶可点**：`#accent-ramp` 每格带 `data-color`，点击即把该阶设为主题色（当前编辑对象）；格间 1px 分隔。
- **背景跟随主题**：`#opt-bindbg` 开关（默认开）；开启时背景色输入禁用、随预设切换；关闭后可手动指定；`cfg.bindBg`。
- **预设多行**：`#theme-presets` 加 `.pills-wrap`（flex-wrap + 容器 radius 14px 圆角矩形），装不下自动换行。
- **纯黑背景**：独立开关 `#opt-pureblack`（默认关），仅暗色模式可用（亮色下禁用）；`cfg.pureBlack` → surface #000。
- **墨水屏模式**：独立开关 `#opt-eink`（默认关），仅亮色模式可用（暗色下禁用）；`cfg.eink` → surface #ffffff + 全灰阶（accent sat=0 → 实测 #999999）。
- 移除原「纯黑 AMOLED」预设（改由开关控制，避免与预设混淆）。
- 主题色行紧凑：取色器 28px、色点 20px、gap 5px。

## 实测（CDP，console 0）
- 亮色：pureBlack 禁用=true、eink 禁用=false；开 eink → surface #ffffff、primary #999999、aria-checked=true。
- 暗色：pureBlack 禁用=false、eink 禁用=true；开纯黑 → surface #000000，关 → #0f0f13。
- 背景绑定：bind 开 → 输入禁用；关 → 输入可编辑。
- 色阶点击第 6 格（#1473ff）→ 编辑器主题色 = #1473ff。
- 390：预设 2 行（高 60px）、容器 radius 14px、色阶 10 格、三个开关均存在、sw==cw。
- 全矩阵：溢出 0、空卡 0、console 0；pytest 949 passed / 4 skipped。
