# 石墨烯矢量循环（v2）+ 胶囊注释排版

- 选中蓝图卡片：`::before` 115° 渐变（primary 20%→8%→透明）+ `::after` 六边形 mask（28×32 无缝瓦片，opacity .13）。
- 动画改为 **transform 平移**（GPU 合成，7.5s 线性循环 −28px = 恰好一个瓦片宽，视觉无缝），替代原 mask-position 位移与 16s/22s 慢速漂移。
- 内容层 `z-index:1`，蜂窝不压字；`prefers-reduced-motion` 停动。
- 胶囊注释：letter-spacing .01em / line-height 1.45 / text-wrap: pretty；多枚之间 4px。
- 视觉复核（gemini-2.5-flash 8.1s）：蜂窝+渐变、注释排版均「无缺陷」。
