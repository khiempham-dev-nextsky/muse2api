/* ================= 动效 ================= */
/* 只移动位置和透明度；曲线在 base.css 里。系统设置了「减少动态效果」时不移动。 */
const EASE_OUT = getComputedStyle(document.documentElement).getPropertyValue('--ease-out').trim();
const calm = matchMedia('(prefers-reduced-motion:reduce)');

/* 列表增减、行展开时，留下的元素从原来的位置滑到新位置，新元素淡入，变高的元素向下展开。
   boxes 是内容会变化的容器；排在它们后面的元素也跟着移动。连续触发时从当前画面继续。 */
function glide(change, ...boxes){
  if (calm.matches || document.hidden || !boxes.some(box => box.checkVisibility())) return change();
  const elements = () => {
    const found = new Set(boxes.flatMap(box => [...box.children]));
    for (const box of boxes)
      for (let el = box; !el.matches('.tab,dialog,body'); el = el.parentElement)
        for (let next = el.nextElementSibling; next; next = next.nextElementSibling) found.add(next);
    return [...found].filter(el => !boxes.some(box => el.contains(box)));
  };
  const key = el => el.dataset?.stTask ? el.parentElement.id + ':' + el.dataset.stTask : el;   // 状态变化时元素会重建
  const before = new Map(elements().map(el => [key(el), el.getBoundingClientRect()]));
  const filled = new Set(boxes.filter(box => box.childElementCount));   // 第一次载入的整个列表不逐个淡入
  change();
  const list = elements();
  list.forEach(el => el.getAnimations().forEach(a => a.id === 'glide' && a.cancel()));
  const seen = r => r?.height && r.bottom > 0 && r.top < innerHeight;
  for (const [el, a, b] of list.map(el => [el, before.get(key(el)), el.getBoundingClientRect()])){
    if (!b.height || !seen(a) && !seen(b)) continue;
    let from, to = {};
    if (a?.height){
      const x = a.left - b.left, y = a.top - b.top, grow = b.height - a.height;
      if (Math.abs(x) + Math.abs(y) < 1 && grow < 1) continue;
      from = {transform: `translate(${x}px,${y}px)`};
      if (grow >= 1){
        const round = getComputedStyle(el).borderRadius;
        from.clipPath = `inset(0 0 ${grow}px round ${round})`;
        to = {clipPath: `inset(0 0 0px round ${round})`};
      }
    } else if (filled.has(el.parentElement)) from = {opacity: 0, transform: 'scale(.97)'};
    else continue;
    el.animate([from, to], {id: 'glide', duration: 220, easing: EASE_OUT});
  }
}

/* 翻页、筛选后整个列表换了内容 */
function swapIn(box){ box.animate([{opacity: .3}, {opacity: 1}], {duration: 140, easing: EASE_OUT}); }

/* 删除：元素立即淡出，完成后重新读取列表时其余元素补位；失败时恢复 */
async function leaveWhile(els, work){
  els = [...els].filter(Boolean);
  els.forEach(el => el.classList.add('is-leaving'));
  try{ return (await Promise.all([work, new Promise(done => setTimeout(done, 140))]))[0]; }
  catch(e){ els.forEach(el => el.classList.remove('is-leaving')); throw e; }
}

/* 等窗口的离场动画结束；期间又打开了就不执行 */
function afterClose(dialog, run){
  Promise.allSettled(dialog.getAnimations().map(a => a.finished)).then(() => { if (!dialog.open) run(); });
}

/* 图片读完再淡入，不让它一截一截地出现 */
document.addEventListener('load', e => { if (e.target.tagName === 'IMG') e.target.classList.add('is-in'); }, true);

/* ---------- 确认和改名窗口 ---------- */
/* 确认返回 true，带输入框（给了 value）时返回文字；取消返回 null */
function ask({title, text = '', ok, danger = false, value}){
  const dialog = $('askDialog'), input = $('askInput'), typing = value !== undefined;
  $('askTitle').textContent = title;
  $('askText').textContent = text;
  $('askText').hidden = !text;
  input.hidden = !typing;
  input.required = typing;
  input.value = value ?? '';
  $('askOk').textContent = ok;
  $('askOk').className = danger ? 'danger' : '';
  dialog.returnValue = '';
  dialog.showModal();
  if (typing) input.select(); else $('askOk').focus();
  return new Promise(resolve => dialog.addEventListener('close', () =>
    resolve(dialog.returnValue !== 'ok' ? null : typing ? input.value.trim() : true), {once: true}));
}
$('askDialog').addEventListener('pointerdown', e => { if (e.target === $('askDialog')) $('askDialog').close(); });
