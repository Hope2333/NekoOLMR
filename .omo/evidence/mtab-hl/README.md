# 模型/提供者/钥匙 切换器：单一高亮（滑动药丸），去除下划线

用户 m07893：「…有两个高亮，保留合适的高亮（去除下划线高亮）并调整高亮动态和动画」

## 改动
- 删除下划线指示条 `.mtab-ind`；改为单枚**滑动药丸** `.mtab-hl`（background primary-container，
  left/width 由 core.js positionMtabInd 驱动，`240ms` 滑动）。
- `.mtab.is-on` 不再自绘底色（`background: transparent`），只改文字色 → 视觉上只有一枚高亮。
- 首次显示（药丸宽 0）不播放滑动，避免从左滑入的怪动画；切换 tab 时才有滑动。
- reduced-motion 关过渡；两容器（页内条 + 顶栏镜像条）都生效。

## 实测
- 切换 models→providers：120ms 时药丸仍在 666（在途），400ms 后 724/68（到位）→ 确认有滑动动画。
- `.mtab-ind` 残留 0；is-on 背景 rgba(0,0,0,0)（无双高亮）。
- 滚动镜像条：药丸 666/56 对齐 is-on；亮色主题药丸 rgb(214,229,255)。
- console_errors=0；全量 932 passed / 4 skipped。
