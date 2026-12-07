# 亮/暗独立配色 + 不可变「经典」主题 + 极性墨色

## 实现
- 主题配置分模式：`cfg.dark = {accent,bg}` / `cfg.light = {accent,bg}`；`cfg.palette` 全局；`cfg.locked` 标记不可变。
- 旧格式自动迁移（accent/bgDark/bgLight → dark/light）；`neko-theme` legacy 兼容。
- 预设 9 套：**经典（不可变）** + 8 可变（棱镜/深海/森林/日落/紫罗兰/纯黑 AMOLED/高对比/灰调）；预设比较按 dark+light+palette+locked 全等。
- 外观面板：编辑对象药丸（亮色设定/暗色设定）+ 单背景色 + 单主题色 + 色阶，均按当前编辑对象读写。
- 不可变：应用「经典」后禁用背景/主题色/配色/编辑对象控件，显示琥珀提示；任何颜色/配色编辑即自动解锁。
- 墨色极性：`_bestInk` 改为「深色/饱和填充→偏白，浅填充→偏深」，不再保留低对比原色；AA 不足兜底纯黑/纯白。
- 预设圆点用 `p.dark.accent`，9 个预设 6 种色相（同色系共享）。

## 实测（CDP）
- 暗色设 accent #ff0000、亮色保持 #3385ff；来回切换互不覆盖。
- 亮色 bg #fff / 暗色 bg #000：切主题后 --surface 分别为 #ffffff / #000000。
- 经典：hint 显示、bg/palette 禁用；改背景后自动解锁（hint 隐藏、控件启用、locked=null）。
- 饱和蓝 #1a73e8（暗色）：container #2e3e56、ink #eaecee、对比 9.14、pill 文字 rgb(236,236,236)（白）。
- 预设 is-on 唯一（棱镜），9 个圆点 6 种颜色。
- 390：sw==cw、预设 9、is-on 1、console 0。
