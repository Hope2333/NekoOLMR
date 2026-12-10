# 设计语言包：35 套（壳层 × 皮肤 × 卡型 × 标题形态）

- 壳层 8：rail（侧栏）/ top（顶栏）/ dock（右坞）/ float（底部浮岛）/ editorial（杂志窄栏）/ terminal（等宽窄条）/ magazine（文字目录）/ canvas（浮动工具岛）。
- 皮肤 12：prism / paper / noir / neon / forest / ocean / plum / amber / slate / mint / rose / ice（各自字体、圆角、密度、强调色、底色）。
- 卡型 3：solid / outline（透明底）/ band（通栏去侧框）；标题 3：normal / wide（大写宽距）/ underline（底栏线）。
- 组合取 35 套（每套唯一），id 形如 `rail-prism-1`。
- 实测：rail w76/x0；top w1440/h52 无溢出；dock x1364；float w268 悬浮底部（页面 padding-bottom 160）；editorial rail 隐藏、正文 980 居中、标题 38.4px 衬线；terminal w56 + 等宽标题；magazine w236 + 正文 1120；canvas 浮动岛 42px。
- 视觉复核：四壳明显不同；已修顶栏重叠与浮岛遮内容。
