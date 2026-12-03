# 设置页溢出 + 钥匙 tab 高亮/动画 + 添加弹窗提供者快选

## 修复
1. **设置页 PC 溢出**（用户截图）：唯一真凶 `SELECT#bp-preset` 按最长 option 自适应到 360px，
   顶穿 `.bp-meta` 的 `minmax(180px,1fr)` 网格列 → 编辑器 min-content 859 > 容器 746 → 整页右裁。
   修：`.bp-meta > * { min-width:0 }` + `.bp-meta .sel/input/textarea { width:100%; min-width:0 }`
   + `.bp-list .bp-item { min-width:0 }` + 描述 `overflow-wrap:anywhere`。
   实测：layout scroll==client==1300；preset 360→229px，right 1520→1389 ≤ editor 1408。
2. **钥匙 tab 无高亮**：`syncModelsTabs` 的 is-on 条件漏 `name==="keys"` → 补齐；
   新增 `.mtab-ind` 指示条（core.js `positionMtabInd()` 按 is-on 偏移定位，applyPage 调用；
   CSS transition 180ms = 切换动画）。实测 indLeft==tabLeft==794、indW==tabW==56。
3. **添加弹窗提供者快选 + NekoRouter 模型**：`#reg-provider-quick`（自定义/3 个现有 provider/
   NekoRouter Zen 插件项）；选 __nr__ 填 base_url=https://opencode.ai/zen/v1 + 拉
   `/api/plugins/nekorouter/status` 的 `config.models` 渲染 chips（data-nrmodel 点击填 name/upstream_model）。
   后端 `nr_status` 缓存空时懒拉 `fetch_models`（108 个）。
   修 chips `[object Object]`：对象 → `m.id`/`m.name`。

## 验证
- 设置页：scroll==client、preset 229px、无出界元素；钥匙 tab is-on+aria-selected=true、指示条对齐；
  快选 4 选项（含 NekoRouter）、base_url 带入、chips 12 个（Big Pickle/MiMo-V2.6-Flash Free/…）。
- console_errors=0；全量 932 passed / 4 skipped。
- 截图：set-fixed.png / keys-tab.png / prov-quick3.png。
