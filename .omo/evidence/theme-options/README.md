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

## 临时「自定义」预设
- 当前配色不等于任何预设时，预设行末自动追加「自定义」药丸：is-on、disabled、is-custom（不可主动选）。
- 选中任一预设（颜色回到预设值）→ 自定义立即消失，该预设被选中。
- 实测：初始 8 项 0 自定义；改主题色 #ff00aa → 9 项、自定义为唯一 is-on 且 disabled；点「深海」→ 8 项、自定义消失、深海 is-on。

## 色阶按主题可用区间生成（修「浅色阶不可用」）
- 根因：色阶原按绝对明度 95→23 生成，亮色主题把 accent 夹在 25–60 → 浅阶点击被夹成同色（看似失效）。
- 修：`ACCENT_RAMP_L = { dark: 88→55, light: 60→25 }`，`accentRamp(hex, dark)`；渲染与 CSS 变量都传当前主题。
- 实测：亮色 10 阶点击 → 10 个不同 --primary（#3385ff→#003580），每阶与 data-color 完全一致；暗色同样 10 个不同值。

## 色阶族（深/浅/灰）+ 可调阶数
- `RAMP_KINDS = deep(深色系, sat×1) / light(浅色系, sat×0.55, L 提高) / gray(灰色系, sat=0)`；色阶族药丸在主题色阶右侧（移动端换行且右对齐，measured gapRight=0）。
- `RAMP_COUNTS = 5/8/10/12/16`，`#ramp-count` 选择器；`cfg.rampKind/rampCount` 持久化。
- 色阶区间避开可读性守卫：深色系 暗 88→64（lum 0.288→0.688）、亮 60→42；浅色系 暗 92→70、亮 76→52；灰色系同深色系 —— 实测六组全部单调、无回弹。
- 每阶仍可点击设色（want===got）；锁定「经典」时色阶族与阶数均禁用。
- 移动端 390：ramp 占满行宽（396），药丸组贴右（gapRight 0），sw==cw。
