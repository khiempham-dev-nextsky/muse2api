/* ================= 任务记录 ================= */
let allTasks = [];
let taskStatus = '';              // 状态筛选，空为全部
let taskPage = 1;
let taskPageSize = 20;
const taskOpen = new Set();       // 已展开详情的任务，刷新列表后保持展开
const TASK_STATES = {processing: '生成中', queued: '排队中', succeeded: '已完成', failed: '失败'};
const TASK_ICONS = {
  image: '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>',
  video: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M10 9l5 3-5 3z"/>',
  more: '<path d="M6 9l6 6 6-6"/>',
  del: '<path d="M3 6h18M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>',
};

function _normTaskStatus(st){
  if (st === 'completed' || st === 'succeeded') return 'succeeded';
  if (st === 'processing' || st === 'running') return 'processing';
  if (st === 'queued' || st === 'pending') return 'queued';
  if (st === 'failed' || st === 'error') return 'failed';
  return st || '';
}

function updateTaskStats(ts){
  let done = 0, run = 0, queue = 0, fail = 0;
  for (const item of ts){
    const s = _normTaskStatus(item.status);
    if (s === 'succeeded') done++;
    else if (s === 'processing') run++;
    else if (s === 'queued') queue++;
    else if (s === 'failed') fail++;
  }
  $('tTotal').textContent = ts.length;
  $('tDone').textContent = done;
  $('tRun').textContent = run;
  $('tQueue').textContent = queue;
  $('tFail').textContent = fail;
}

function getFilteredTasks(){
  const q = ($('taskSearch')?.value || '').trim().toLowerCase();
  const kind = $('taskKindFilter')?.value || '';
  const dFrom = $('taskDateFrom')?.value || '';
  const dTo = $('taskDateTo')?.value || '';
  const fromTs = dFrom ? new Date(dFrom + 'T00:00:00').getTime() / 1000 : 0;
  const toTs = dTo ? new Date(dTo + 'T23:59:59').getTime() / 1000 : 0;

  const hasFilter = !!(q || taskStatus || kind || dFrom || dTo);
  $('taskFilterReset').hidden = !hasFilter;

  const list = allTasks.filter(item => {
    if (taskStatus && _normTaskStatus(item.status) !== taskStatus) return false;
    if (kind && (item.kind || '') !== kind) return false;
    if (fromTs && (item.created_at || 0) < fromTs) return false;
    if (toTs && (item.created_at || 0) > toTs) return false;
    if (q){
      const hay = `${item.id || ''} ${item.prompt || ''} ${item.account || ''} ${item.error || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const dir = $('taskSort').value === 'asc' ? 1 : -1;
  list.sort((a, b) => dir * ((a.created_at || 0) - (b.created_at || 0)));
  return { list, hasFilter };
}

function renderTasks(){
  const { list, hasFilter } = getFilteredTasks();
  const total = list.length;
  const pages = Math.max(1, Math.ceil(total / taskPageSize));
  if (taskPage > pages) taskPage = pages;
  const start = (taskPage - 1) * taskPageSize;
  const slice = list.slice(start, start + taskPageSize);

  if ($('taskPagerInfo')){
    $('taskPagerInfo').textContent = hasFilter
      ? (LANG === 'en' ? `Showing ${total} of ${allTasks.length} tasks` : `筛选出 ${total} / ${allTasks.length} 条任务`)
      : (LANG === 'en' ? `${total} tasks total` : `共 ${total} 条任务`);
  }

  // Render pagination buttons
  if (pages === 1) $('taskPagerBtns').innerHTML = '';
  else {
    const btns = [];
    btns.push(`<button type="button" class="pg-btn" ${taskPage <= 1 ? 'disabled' : ''} onclick="goTaskPage(${taskPage - 1})" aria-label="上一页">‹</button>`);
    const winStart = Math.max(1, Math.min(taskPage - 2, pages - 4));
    const winEnd = Math.min(pages, winStart + 4);
    if (winStart > 1) btns.push(`<button type="button" class="pg-btn" onclick="goTaskPage(1)">1</button>${winStart > 2 ? '<span class="pg-dots">…</span>' : ''}`);
    for (let p = winStart; p <= winEnd; p++){
      btns.push(`<button type="button" class="pg-btn ${p === taskPage ? 'active' : ''}" onclick="goTaskPage(${p})">${p}</button>`);
    }
    if (winEnd < pages) btns.push(`${winEnd < pages - 1 ? '<span class="pg-dots">…</span>' : ''}<button type="button" class="pg-btn" onclick="goTaskPage(${pages})">${pages}</button>`);
    btns.push(`<button type="button" class="pg-btn" ${taskPage >= pages ? 'disabled' : ''} onclick="goTaskPage(${taskPage + 1})" aria-label="下一页">›</button>`);
    $('taskPagerBtns').innerHTML = btns.join('');
  }

  document.querySelectorAll('[data-task-status]').forEach(b => b.setAttribute('aria-pressed', b.dataset.taskStatus === taskStatus));

  // 每天第一条任务前面插入日期标题，和任务一起按 id 复用
  const rows = [];
  let day = '';
  for (const task of slice){
    const label = taskDay(task.created_at);
    if (label !== day) rows.push({id: 'day:' + label, day: label});
    day = label;
    rows.push(task);
  }
  stSync($('taskBody'), rows, row => row.day ? taskDayHead(row.day) : taskRow(row),
    allTasks.length ? '没有符合筛选条件的任务' : '暂无任务记录');
  // 生成中的任务，详情里的耗时跟着刷新
  slice.filter(isRunning).forEach(task => {
    const cell = $('taskBody').querySelector(`[data-st-task="${CSS.escape(task.id)}"] [data-task-time]`);
    if (cell) cell.innerHTML = taskDuration(task);
  });
}

function taskDay(ts){
  const day = fmtTime(ts).slice(0, 10), now = Date.now() / 1000;
  if (day === fmtTime(now).slice(0, 10)) return '今天';
  if (day === fmtTime(now - 86400).slice(0, 10)) return '昨天';
  return new Date(ts * 1000).toLocaleDateString(LANG, {day: 'numeric', month: 'long', year: 'numeric'});
}
function taskDayHead(label){
  const el = document.createElement('h2');
  el.className = 'task-day';
  el.textContent = label;
  if (!['今天', '昨天'].includes(label)) el.dataset.noI18n = '';
  return el;
}

const taskIcon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${TASK_ICONS[name]}</svg>`;

function taskRow(task){
  const status = _normTaskStatus(task.status), isVideo = task.kind === 'video';
  const media = status === 'succeeded' ? stMediaOf(task) : null;
  const label = accounts.find(a => a.id === task.account)?.label;
  const icon = taskIcon(isVideo ? 'video' : 'image'), tip = isVideo ? '播放视频' : '打开';
  const total = task.total_elapsed ?? task.elapsed;
  const el = document.createElement('article');
  el.className = 'task is-' + status;
  el.innerHTML = `
    ${media ? `<button type="button" class="task-thumb" data-task-act="open" title="${tip}" aria-label="${tip}">${icon}
      <img src="${esc(media.url + (isVideo ? '/thumbnail' : ''))}" loading="lazy" decoding="async" alt="" onerror="taskNoThumb(this, ${isVideo})">
      ${isVideo ? '<span class="play-icon" aria-hidden="true">▶</span>' : ''}</button>`
      : `<div class="task-thumb">${icon}</div>`}
    <div class="task-main">
      <div class="studio-prompt" data-no-i18n>${esc(task.prompt)}</div>
      ${task.error ? `<div class="task-err" data-mt>${esc(task.error)}</div>` : ''}
      <div class="task-meta"><span>${isVideo ? '视频' : '图片'}</span>${[task.size, label, fmtTime(task.created_at).slice(11, 16)]
        .filter(Boolean).map(text => ` · <span data-no-i18n>${esc(text)}</span>`).join('')}</div>
    </div>
    <div class="task-state">
      <span class="led"></span><span>${TASK_STATES[status] || esc(task.status)}</span>
      <span class="task-span"${isRunning(task) ? ' data-st-elapsed' : ''}>${!isRunning(task) && total ? fmtSpan(total) : ''}</span>
      ${status === 'processing' ? '<div class="job-bar"></div>' : ''}
    </div>
    <div class="task-acts">
      <button type="button" class="tile-ic-btn" data-task-act="delete" title="删除" aria-label="删除">${taskIcon('del')}</button>
      <button type="button" class="tile-ic-btn" data-task-act="toggle" title="详情" aria-label="详情" aria-expanded="false">${taskIcon('more')}</button>
    </div>
    <dl class="task-detail">
      <div><dt>任务 ID</dt><dd class="mono" data-no-i18n>${esc(task.id)}</dd></div>
      ${task.account ? `<div><dt>账号</dt><dd data-no-i18n>${esc(label ? `${label} (${task.account})` : task.account)} · #${task.attempt || 1}</dd></div>` : ''}
      <div><dt>创建时间</dt><dd>${fmtTime(task.created_at)}</dd></div>
      <div><dt>耗时</dt><dd data-task-time>${taskDuration(task)}</dd></div>
      ${media ? `<div><dt>结果</dt><dd><a href="${esc(media.url)}" target="_blank">查看结果 ↗</a>${task.result?.bytes ? ' ' + fmtBytes(task.result.bytes) : ''}</dd></div>` : ''}
    </dl>`;
  taskShow(el, taskOpen.has(task.id));
  return el;
}
function taskShow(el, open){
  el.classList.toggle('is-open', open);
  el.querySelector('[data-task-act=toggle]').setAttribute('aria-expanded', open);
}
/* 图片文件已删除时不能再打开；视频只是没有封面，仍可播放 */
function taskNoThumb(img, isVideo){
  const btn = img.parentElement;
  img.remove();
  if (isVideo) return;
  btn.disabled = true;
  btn.title = '文件不存在或已被删除';
}

$('taskBody').addEventListener('click', e => {
  const el = e.target.closest('.task'), task = el && allTasks.find(x => x.id === el.dataset.stTask);
  if (!task) return;
  const act = e.target.closest('[data-task-act]')?.dataset.taskAct;
  if (act === 'open') return showMediaPreview(stMediaOf(task));
  if (act === 'delete') return delTask(task.id);
  // 点整行也能展开；选中文字、点链接时不收起
  if (!act && (e.target.closest('a,.task-detail') || !getSelection().isCollapsed)) return;
  if (!taskOpen.delete(task.id)) taskOpen.add(task.id);
  taskShow(el, taskOpen.has(task.id));
});
$('taskStates').addEventListener('click', e => {
  const btn = e.target.closest('[data-task-status]');
  if (!btn) return;
  taskStatus = btn.dataset.taskStatus;
  onTaskFilterChange();
});

function onTaskFilterChange(){ taskPage = 1; renderTasks(); }
function resetTaskFilters(){
  for (const id of ['taskSearch', 'taskKindFilter', 'taskDateFrom', 'taskDateTo']) $(id).value = '';
  taskStatus = '';
  onTaskFilterChange();
}
function goTaskPage(p){ taskPage = Math.max(1, p); renderTasks(); }
function onTaskPageSizeChange(){
  taskPageSize = Number($('taskPageSize')?.value) || 20;
  taskPage = 1;
  renderTasks();
}

async function loadTasks(){
  try{
    const d = await api('/admin/tasks?limit=200');
    allTasks = d.tasks || [];
    updateTaskStats(allTasks);
    setRunning(allTasks);
    renderTasks();
  }catch(e){
    $('taskBody').innerHTML = `<div class="empty">加载失败：${esc(e.message)}</div>`;
  }
}
async function delTask(id){
  try{ await api('/admin/tasks/' + id, {method:'DELETE'}); loadTasks(); }
  catch(e){ toast('删除失败：' + e.message, 'bad'); }
}
async function clearTasks(){
  if (!confirm('确定清空全部任务记录？（已生成的媒体文件不会被删除）')) return;
  try{
    const r = await api('/admin/tasks/clear', {method:'POST', body: JSON.stringify({keep: 0})});
    toast(`已清空 ${r.removed} 条记录`, 'ok'); loadTasks();
  }catch(e){ toast('清空失败：' + e.message, 'bad'); }
}

setInterval(() => {
  if ($('tab-tasks').classList.contains('active') && !document.hidden && allTasks.some(isRunning)) loadTasks();
}, 3000);
