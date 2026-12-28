/* NekoOLMR WebUI · calendar-picker.js — 日历 + 时间范围选择器（纯函数可单测 + DOM 挂载）。
 * 纯函数：monthMatrix / fmtDateShort / fmtRangeLabel / combineLocal / applyTime。
 * 组件：mountRangePicker(rootEl, { onChange }) → { setRange, setLabel, open, close, getRange, destroy }。
 * destroy() 移除 document 级 keydown/pointerdown 与按钮/弹层监听器（审计 R13 P2-12）。
 * 仅在被调用时才访问 DOM，模块顶层无副作用，bun 可直接 import 纯函数。 */

const pad2 = (n) => String(n).padStart(2, "0");

/* 本地时区 "YYYY-MM-DD"。 */
export function dateKey(d) {
  const t = d instanceof Date ? d : new Date(Number(d) * 1000);
  return `${t.getFullYear()}-${pad2(t.getMonth() + 1)}-${pad2(t.getDate())}`;
}

/** 6×7=42 格日期矩阵（周日起始，含前后补位）。year 全称，month 0 基。 */
export function monthMatrix(year, month) {
  const y = Number(year) || 0;
  const m = Number(month) || 0;
  const firstWeekday = new Date(y, m, 1).getDay(); // 0=周日
  const cells = [];
  for (let i = 0; i < 42; i += 1) {
    const d = new Date(y, m, 1 - firstWeekday + i);
    cells.push({
      y: d.getFullYear(),
      m: d.getMonth(),
      day: d.getDate(),
      weekday: d.getDay(),
      key: dateKey(d),
      inMonth: d.getFullYear() === y && d.getMonth() === m,
    });
  }
  return cells;
}

/** epoch 秒 → "MM-DD HH:MM"（本地时区）。 */
export function fmtDateShort(ts) {
  const d = new Date(Number(ts) * 1000);
  return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

/** 起止 epoch → "MM-DD HH:MM → MM-DD HH:MM"。 */
export function fmtRangeLabel(since, until) {
  return `${fmtDateShort(since)} → ${fmtDateShort(until)}`;
}

/** "YYYY-MM-DD" + "HH:MM"（本地时区）→ epoch 秒。 */
export function combineLocal(dateStr, hhmm) {
  const [y, m, d] = String(dateStr || "").split("-").map(Number);
  const [hh, mm] = String(hhmm || "00:00").split(":").map(Number);
  return Math.floor(new Date(y || 1970, (m || 1) - 1, d || 1, hh || 0, mm || 0, 0, 0).getTime() / 1000);
}

/** 在 epoch 秒所在日期上替换为 "HH:MM"（本地时区）→ epoch 秒。 */
export function applyTime(epoch, hhmm) {
  const d = new Date(Number(epoch) * 1000);
  const [hh, mm] = String(hhmm || "00:00").split(":").map(Number);
  d.setHours(hh || 0, mm || 0, 0, 0);
  return Math.floor(d.getTime() / 1000);
}

const WEEK_LABELS = ["日", "一", "二", "三", "四", "五", "六"];
const hmOf = (ts) => {
  const d = new Date(Number(ts) * 1000);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
};

/**
 * 把日历选择器挂到已存在的按钮 / 弹层锚点上（index.html 内为静态锚点）。
 * 默认沿用指标页 #mq-range-btn / #mq-cal；用量卡通过 opts 指定 #usage-range-btn / #usage-cal。
 * @param {ParentNode} rootEl 查找容器（默认 document）
 * @param {{ onChange?: (since:number, until:number)=>void, btn?: string, pop?: string, idPrefix?: string }} opts
 */
export function mountRangePicker(rootEl, opts = {}) {
  const root = rootEl || document;
  const doc = root.nodeType === 9 ? root : (root.ownerDocument || document);
  const btnSel = opts.btn || "#mq-range-btn";
  const popSel = opts.pop || "#mq-cal";
  const idPrefix = opts.idPrefix || "mq-";
  const btn = root.querySelector(btnSel);
  const pop = root.querySelector(popSel);
  if (!btn || !pop) return { setRange() {}, setLabel() {}, open() {}, close() {}, getRange() { return null; }, destroy() {} };
  const onChange = typeof opts.onChange === "function" ? opts.onChange : () => {};
  const btnText = btn.querySelector(`#${idPrefix}range-text`) || btn;

  const now = new Date();
  let view = { y: now.getFullYear(), m: now.getMonth() };
  let selStart = null; // "YYYY-MM-DD"
  let selEnd = null; // "YYYY-MM-DD"
  let pending = "start"; // 下一次点格子设哪一端
  let timeStart = "00:00"; // 起止时刻预填（open 渲染时回填输入框）
  let timeEnd = "23:59";

  function renderDays() {
    const cells = monthMatrix(view.y, view.m);
    const todayKey = dateKey(new Date());
    const box = pop.querySelector(".cal-days");
    if (!box) return;
    box.innerHTML = cells
      .map((c) => {
        const cls = ["cal-day"];
        if (!c.inMonth) cls.push("out");
        if (c.key === todayKey) cls.push("is-today");
        if (selStart && selEnd && c.key >= selStart && c.key <= selEnd) cls.push("in-range");
        if (c.key === selStart) cls.push("is-start");
        if (c.key === selEnd) cls.push("is-end");
        const pressed = c.key === selStart || c.key === selEnd;
        return `<button type="button" class="${cls.join(" ")}" data-key="${c.key}" aria-label="${c.key}" aria-pressed="${pressed ? "true" : "false"}">${c.day}</button>`;
      })
      .join("");
  }

  function renderTitle() {
    const t = pop.querySelector(".cal-title");
    if (t) t.textContent = `${view.y} 年 ${view.m + 1} 月`;
  }

  function render() {
    pop.innerHTML = `
      <div class="cal-head">
        <button type="button" class="cal-nav" data-cal-nav="-1" aria-label="上个月">‹</button>
        <span class="cal-title"></span>
        <button type="button" class="cal-nav" data-cal-nav="1" aria-label="下个月">›</button>
      </div>
      <div class="cal-grid cal-week">${WEEK_LABELS.map((w) => `<span>${w}</span>`).join("")}</div>
      <div class="cal-grid cal-days"></div>
      <div class="cal-times">
        <label class="hint" for="${idPrefix}since-time">开始 <input type="time" id="${idPrefix}since-time" class="cal-since-time" value="${timeStart}" aria-label="开始时间"></label>
        <label class="hint" for="${idPrefix}until-time">结束 <input type="time" id="${idPrefix}until-time" class="cal-until-time" value="${timeEnd}" aria-label="结束时间"></label>
      </div>
      <div class="cal-actions">
        <button type="button" class="mini" data-cal-cancel>取消</button>
        <button type="button" class="btn primary" data-cal-ok>确定</button>
      </div>`;
    renderTitle();
    renderDays();
  }

  function currentTimes() {
    return {
      start: pop.querySelector(".cal-since-time")?.value || "00:00",
      end: pop.querySelector(".cal-until-time")?.value || "23:59",
    };
  }

  function confirm() {
    const { start, end } = currentTimes();
    let sd = selStart;
    let ed = selEnd;
    if (!sd) return;
    if (!ed) ed = sd;
    let s = combineLocal(sd, start);
    let e = combineLocal(ed, end);
    if (e < s) [s, e] = [e, s];
    btnText.textContent = fmtRangeLabel(s, e);
    onChange(s, e);
    close();
  }

  function open() {
    if (destroyed || !pop.hidden) return;
    pop.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    render();
    const focusTarget =
      pop.querySelector(".cal-day.is-start") ||
      pop.querySelector(".cal-day.is-today") ||
      pop.querySelector(".cal-day");
    focusTarget?.focus?.();
  }

  function close() {
    if (pop.hidden) return;
    pop.hidden = true;
    btn.setAttribute("aria-expanded", "false");
    btn.focus?.();
  }

  function onDay(key) {
    if (pending === "start" || !selStart) {
      selStart = key;
      selEnd = null;
      pending = "end";
    } else {
      selEnd = key;
      if (selEnd < selStart) [selStart, selEnd] = [selEnd, selStart];
      pending = "start";
    }
    renderDays();
  }

  let destroyed = false;

  function onBtnClick() {
    if (destroyed) return;
    if (pop.hidden) open();
    else close();
  }

  function onPopClick(ev) {
    if (destroyed) return;
    const nav = ev.target.closest("[data-cal-nav]");
    if (nav) {
      const delta = Number(nav.dataset.calNav) || 0;
      const d = new Date(view.y, view.m + delta, 1);
      view = { y: d.getFullYear(), m: d.getMonth() };
      renderTitle();
      renderDays();
      return;
    }
    if (ev.target.closest("[data-cal-ok]")) return confirm();
    if (ev.target.closest("[data-cal-cancel]")) return close();
    const day = ev.target.closest(".cal-day");
    if (day) return onDay(day.dataset.key);
  }

  function onDocKeydown(ev) {
    if (destroyed) return;
    if (ev.key === "Escape" && !pop.hidden) close();
  }

  function onDocPointerdown(ev) {
    if (destroyed) return;
    if (pop.hidden) return;
    if (pop.contains(ev.target) || btn.contains(ev.target)) return;
    close();
  }

  function destroy() {
    if (destroyed) return;
    destroyed = true;
    doc.removeEventListener("keydown", onDocKeydown);
    doc.removeEventListener("pointerdown", onDocPointerdown);
    btn.removeEventListener("click", onBtnClick);
    pop.removeEventListener("click", onPopClick);
    pop.hidden = true;
    btn.setAttribute("aria-expanded", "false");
  }

  btn.addEventListener("click", onBtnClick);
  pop.addEventListener("click", onPopClick);
  doc.addEventListener("keydown", onDocKeydown);
  doc.addEventListener("pointerdown", onDocPointerdown);

  function setRange(range, labelText) {
    if (range && range.mode === "custom") {
      const sd = new Date(Number(range.since) * 1000);
      view = { y: sd.getFullYear(), m: sd.getMonth() };
      selStart = dateKey(sd);
      selEnd = dateKey(new Date(Number(range.until) * 1000));
      pending = "start";
      timeStart = hmOf(range.since);
      timeEnd = hmOf(range.until);
      btnText.textContent = fmtRangeLabel(range.since, range.until);
      if (!pop.hidden) {
        render();
        const s = pop.querySelector(".cal-since-time");
        const e = pop.querySelector(".cal-until-time");
        if (s) s.value = hmOf(range.since);
        if (e) e.value = hmOf(range.until);
      }
    } else if (labelText != null) {
      btnText.textContent = labelText;
    }
  }

  function setLabel(text) {
    if (text != null) btnText.textContent = text;
  }

  return {
    setRange,
    setLabel,
    open,
    close,
    destroy,
    getRange() {
      if (!selStart) return null;
      const { start, end } = currentTimes();
      let s = combineLocal(selStart, start);
      let e = combineLocal(selEnd || selStart, end);
      if (e < s) [s, e] = [e, s];
      return { since: s, until: e };
    },
  };
}
