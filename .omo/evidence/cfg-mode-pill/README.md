# 配置三模式药丸：尺寸修正 + 浅色蜂窝纹

- 根因：说明文字 `<span class="hint">` 在 `.mtabs` 容器**内部**换行 → 容器高 63px，`.mtab-hl`（top:3/bottom:3）被拉成 **55px 双层大丸**。
- 修：说明移到药丸外独立一行（`.cfg-hint`）；实测容器 36px、hl 64×28 与选中药丸完全重合，`elementFromPoint` 命中按钮本身（文字在纹路之上）。
- 选中丸：`--primary-container` 浅色底 + 六边形蜂窝 mask（24×28 瓦片，primary 15% 不透明度）+ 22s 线性漂移；`prefers-reduced-motion` 停止动画。
- 暗/亮双主题实测：hl bg 分别为主题 container 色，文字色随 `--on-primary-container`。
