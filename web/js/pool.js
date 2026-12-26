/* ================= 账号池 ================= */
let accounts = [];
let accFilter = '';               // 状态筛选，空为全部
const accOpen = new Set();        // 已展开详情的账号，刷新列表后保持展开
const accBusy = new Map();        // 正在检测 / 续期 / 查额度的账号 -> 提示文字
const ACC_STATES = {ok: '可用', new: '未检测', bad: '异常', off: '已禁用'};

const accState = a => !a.enabled ? 'off' : a.ok === false || !a.essential_ok ? 'bad' : a.ok ? 'ok' : 'new';

function proxyStatus(account){
  if (!account.proxy) return '';
  const status = account.proxy_status;
  const label = !status?.checked_at ? '代理未测试'
    : status.proxy_reachable === true ? '代理已连通'
    : status.proxy_reachable === false ? '代理未通过' : '代理未确认';
  const title = status?.checked_at ? fmtTime(status.checked_at) : '';
  return '<div class="proxy-summary" title="' + esc(title) + '">' + esc(t(label)) + '</div>';
}

async function loadPool(){
  try{
    accounts = (await api('/admin/accounts')).accounts || [];
    accountsReady = true;
    renderConn();
    $('pAcc').className = 'pill ' + (accounts.length ? 'on' : 'off');
    $('pAcc').innerHTML = `<span class="led"></span>账号 <b>${accounts.length}</b>`;
    renderExpiryWarning();
    glide(renderPool, $('poolBody'));
  }catch(e){
    $('poolBody').innerHTML = `<div class="empty">${authOK === false ? '请先填入 API Key 并点「保存」' : '加载失败：' + esc(e.message)}</div>`;
  }
}

/* 快过期 / 已过期提醒。hatch_vml 只有约 2 天寿命，且不会因为使用而延长，
   所以这里是刚需提醒，不是锦上添花。 */
function renderExpiryWarning(){
  const now = Math.floor(Date.now() / 1000);
  const soon = accounts.filter(a => a.enabled && a.expires_at && a.expires_at - now < 12 * 3600)
    .sort((a, b) => a.expires_at - b.expires_at);
  $('expWarn').hidden = !soon.length;
  if (!soon.length) return;
  const dead = soon.filter(a => a.expires_at <= now).length;
  const names = soon.slice(0, 4).map(a => esc(a.label)).join(LANG === 'zh' ? '、' : ', ') +
                (soon.length > 4 ? ` 等 ${soon.length} 个` : '');
  $('expWarnText').innerHTML = dead
    ? `<b>${dead} 个账号已过期</b>，${soon.length - dead ? `另有 ${soon.length - dead} 个即将过期（${names}）` : names}。` +
      `过期的账号无法生成，请重新登录一次（约 30 秒）。`
    : `<b>${names}</b> 的有效期不足 12 小时。muse.ai 的会话约 2 天到期且不会因使用而延长，` +
      `建议现在重新登录一次，避免生成时突然失败。`;
  $('expWarnBtn').onclick = () => openAddAccount('paste', soon[0].id);
}

function renderPool(){
  for (const b of $('accStates').children){
    const state = b.dataset.accState;
    const n = accounts.filter(a => !state || accState(a) === state).length;
    if (state === 'new') b.hidden = !n;
    if (accFilter === state && b.hidden) accFilter = '';
    b.querySelector('b').textContent = n;
  }
  for (const b of $('accStates').children) b.setAttribute('aria-pressed', b.dataset.accState === accFilter);
  if ($('poolBody').querySelector('.more-menu.open')) return;   // 菜单打开时不换掉它所在的行

  const rows = accounts.filter(a => !accFilter || accState(a) === accFilter)
    .map(a => ({id: a.id, status: accRow(a)}));
  // 只换掉内容变了的那几段，开关才能滑完，焦点也留在原处
  stSync($('poolBody'), rows, (row, el = document.createElement('article')) => {
    row.status.forEach((html, i) => {
      if (el.accParts?.[i] === html) return;
      const part = document.createRange().createContextualFragment(html);
      if (el.children[i]) el.children[i].replaceWith(part); else el.append(part);
    });
    el.accParts = row.status;
    accShow(el, row.id);
    return el;
  }, accounts.length ? '没有符合条件的账号'
    : '<p>还没有账号。添加一个 muse.ai 账号后就能开始生成。</p><button type="button" onclick="openAddAccount()">添加账号</button>');
}

function accShow(el, id){
  const a = accounts.find(x => x.id === id), open = accOpen.has(id);
  el.className = `acc is-${accState(a)}${accBusy.has(id) ? ' is-busy' : ''}${open ? ' is-open' : ''}`;
  el.querySelector('[data-acc-act=toggle]').setAttribute('aria-expanded', open);
  const on = el.querySelector('[data-acc-act=enable]');
  on.checked = a.enabled;
  on.parentElement.title = a.enabled ? '点击禁用' : '点击启用';
}

const accLeft = sec => sec >= 86400 ? `剩 ${Math.floor(sec / 86400)} 天` : `剩 ${Math.max(1, Math.floor(sec / 3600))} 小时`;

/* 登录还剩多久。工作区租约约 2 天一换，由后台自动续，只有快到期还没续上才提示 */
function accLogin(a){
  const now = Date.now() / 1000, lease = a.expires_at;
  if (!lease) return '<b>未知</b><small>未记录有效期</small>';
  if (lease <= now) return '<b class="bad">已过期</b><small>需要重新登录</small>';
  const left = Math.max(lease, a.sess_expires_at || 0) - now;
  const cls = left < 86400 ? 'bad' : left < 3 * 86400 && !a.one_tap_ready ? 'warn' : '';
  const sub = a.sess_expires_at > lease && lease - now < 86400 ? `<small class="warn">工作区${accLeft(lease - now)}</small>`
    : a.one_tap_ready ? '<small>登录，自动续签</small>'
    : a.sess_expires_at ? '<small>登录有效期</small>' : '<small>估算有效期</small>';
  return `<b class="${cls}">${accLeft(left)}</b>${sub}`;
}

function accQuota(a){
  const q = a.quota;
  if (!q?.found) return '<button type="button" class="ghost mini" data-acc-act="quota">查询额度</button>';
  if (q.weekly_used_pct == null) return `<b data-no-i18n>${esc(q.plan || '—')}</b><small>套餐</small>`;
  const pct = Math.min(100, Math.max(0, Number(q.weekly_used_pct) || 0));
  return `<b>本周已用 ${pct}%</b><span class="acc-bar" aria-hidden="true"><i class="${pct < 50 ? '' : pct < 80 ? 'warn' : 'bad'}" style="width:${pct}%"></i></span>`;
}

function accDetail(a){
  const q = a.quota?.found ? a.quota : {}, videos = Number(a.video_24h_count || 0);
  const item = (label, html) => html ? `<div><dt>${label}</dt><dd>${html}</dd></div>` : '';
  const raw = text => text ? `<span data-no-i18n>${esc(text)}</span>` : '';
  const at = ts => ts ? fmtTime(ts) : '';
  return item('账号 ID', `<span class="mono" data-no-i18n>${esc(a.id)}</span>`)
    + item('网络', (a.proxy ? raw(a.proxy.server) : '默认网络') + proxyStatus(a))
    + item('登录到期', at(a.sess_expires_at))
    + item(a.expires_estimated ? '工作区到期（估算）' : '工作区到期', at(a.expires_at))
    + item('One-Tap 免密续签', at(a.onetap_expires_at) || (a.one_tap_ready ? '已就绪' : ''))
    + item('套餐', raw(q.plan))
    + item('周额度重置', raw(q.weekly_reset))
    + item('额外代币', q.extra_left ? raw(q.extra_left) + (q.extra_used_pct == null ? '' : ` · <span>已用 ${Number(q.extra_used_pct)}%</span>`) : '')
    + item('额度更新', q.checked_at ? ago(q.checked_at) : '')
    + item('近 24 小时视频', a.video_24h_count == null ? '' : `<span class="${videos >= 30 ? 'bad' : videos >= 20 ? 'warn' : ''}">${videos} 段视频</span>`
        + (a.video_next_slot_at ? `<div>最早一条将于 ${fmtTime(a.video_next_slot_at)} 滚出24h窗口</div>` : ''))
    + item('Cookie 数量', a.cookie_count)
    + item('冷却原因', a.video_cooldown_left > 0 && a.video_cooldown_reason ? `<span data-mt>${esc(a.video_cooldown_reason)}</span>` : '')
    + item('备注', a.note ? `<span data-mt>${esc(a.note)}</span>` : '');
}

/* 一行里从左到右的每一段 */
function accRow(a){
  const state = accState(a), busy = accBusy.get(a.id);
  const problem = !a.enabled ? '' : !a.essential_ok ? '缺少核心 cookie，无法生成' : a.ok === false ? a.note : '';
  const menu = (act, label, cls = '') => `<button type="button" role="menuitem" class="${cls}" data-acc-act="${act}">${label}</button>`;
  return [`<span class="acc-lamp" aria-hidden="true"></span>`,
    `<div class="acc-main">
      <div class="acc-name" data-no-i18n>${esc(a.label)}</div>
      <div class="acc-meta"><span class="acc-state">${busy ? `<span class="spin"></span>${busy}` : ACC_STATES[state]}</span>
        · ${a.last_used ? `<span title="${fmtTime(a.last_used)}"><span>最后使用</span> <span>${ago(a.last_used)}</span></span>` : '<span>还没用过</span>'}
        ${a.proxy ? `· <span data-no-i18n>${esc(a.proxy.server)}</span>` : ''}</div>
      ${problem ? `<div class="acc-note bad" data-mt>${esc(problem)}</div>` : ''}
      ${a.enabled && a.video_cooldown_left > 0 ? `<div class="acc-note warn">视频自动冷却至 ${fmtTime(a.video_cooldown_until)}（期间自动跳过该号发视频，图片/对话不受影响）</div>` : ''}
    </div>`,
    `<div class="acc-login">${accLogin(a)}</div>`,
    `<div class="acc-quota">${accQuota(a)}</div>`,
    `<div class="acc-acts">
      <label class="switch"><input type="checkbox" aria-label="启用" data-acc-act="enable"><span class="slider"></span></label>
      <button type="button" class="ghost mini" data-acc-act="test">测试</button>
      <div class="more-wrap">
        <button type="button" class="tile-ic-btn more-trigger" data-acc-act="menu" title="更多操作" aria-label="更多操作" aria-haspopup="menu" aria-expanded="false"><svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button>
        <div class="more-menu" role="menu">
          ${menu('renew', '续期登录')}${menu('quota', '刷新额度')}${menu('proxy', '代理')}${menu('rename', '改名')}${menu('cookie', '更新Cookie')}
          ${a.video_cooldown_left > 0 ? menu('uncool', '解除视频冷却') : ''}
          <div class="menu-sep"></div>
          ${menu('delete', '删除', 'danger-item')}
        </div>
      </div>
      <button type="button" class="tile-ic-btn" data-acc-act="toggle" title="详情" aria-label="详情" aria-expanded="false">${taskIcon('more')}</button>
    </div>`,
    `<dl class="task-detail">${accDetail(a)}</dl>`];
}

$('accStates').addEventListener('click', e => {
  const b = e.target.closest('[data-acc-state]');
  if (!b) return;
  accFilter = b.dataset.accState;
  renderPool();
  swapIn($('poolBody'));
});
$('poolBody').addEventListener('change', e => {
  if (e.target.dataset.accAct === 'enable') toggleAcc(e.target.closest('.acc').dataset.stTask, e.target.checked);
});
$('poolBody').addEventListener('click', e => {
  const el = e.target.closest('.acc'), a = el && accounts.find(x => x.id === el.dataset.stTask);
  if (!a) return;
  const btn = e.target.closest('[data-acc-act]'), act = btn?.dataset.accAct;
  if (act === 'menu'){ e.stopPropagation(); return toggleRowMenu(btn); }
  closeRowMenus();
  const run = {
    test: testAcc, renew: keepaliveOne, quota: queryQuota, proxy: openProxy, rename: renameAcc,
    cookie: id => openAddAccount('paste', id), uncool: clearCooldown, delete: delAcc,
  }[act];
  if (run) return run(a.id);
  // 点整行也能展开；开关、选中文字、点详情里的内容时不收起
  if (act !== 'toggle' && (e.target.closest('.switch,.more-menu,.task-detail') || !getSelection().isCollapsed)) return;
  if (!accOpen.delete(a.id)) accOpen.add(a.id);
  glide(() => accShow(el, a.id), $('poolBody'));
});

function closeRowMenus(){
  document.querySelectorAll('.more-menu.open').forEach(m => m.classList.remove('open'));
  document.querySelectorAll('.more-trigger[aria-expanded="true"]').forEach(b => b.setAttribute('aria-expanded', 'false'));
}
function toggleRowMenu(btn){
  const menu = btn.nextElementSibling;
  const wasOpen = menu.classList.contains('open');
  closeRowMenus();
  if (wasOpen) return;
  btn.closest('.acc').getAnimations().forEach(a => a.finish());   // 行还在移动时，菜单会跟着错位
  menu.classList.add('open');
  btn.setAttribute('aria-expanded', 'true');
  const r = btn.getBoundingClientRect();
  const left = Math.max(8, r.right - menu.offsetWidth);
  const up = r.bottom + 6 + menu.offsetHeight > window.innerHeight - 8;
  menu.style.left = left + 'px';
  menu.style.top = (up ? Math.max(8, r.top - menu.offsetHeight - 6) : r.bottom + 6) + 'px';
  menu.style.transformOrigin = up ? '100% 100%' : '100% 0';
}
document.addEventListener('click', closeRowMenus);
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeRowMenus(); });
window.addEventListener('scroll', closeRowMenus, true);

/* ================= 添加账号 / 更新 Cookie ================= */
/* opt 是方式（web / ext / paste / cli）；给了 id 就是替换该账号的 cookie */
function openAddAccount(opt = logins.available ? 'web' : 'ext', id = ''){
  clearAccForm();
  loadLogins();
  $('accTarget').innerHTML = '<option value="">新账号</option>'
    + accounts.map(a => `<option value="${esc(a.id)}" data-no-i18n>${esc(a.label)}</option>`).join('');
  $('accTarget').value = id;
  $('accTargetBox').hidden = !accounts.length;
  if (realKey){
    fillExtFields($('inBase').value);
    fillCmds($('inBase').value);
  }
  updateAccTarget();
  setCookieOpt(opt);
  $('accDialog').showModal();
  $('accDialog').scrollTop = 0;
  if (opt === 'paste') $('newCookie').focus();
}
function setCookieOpt(opt){
  document.querySelectorAll('[data-copt]').forEach(b => b.setAttribute('aria-selected', b.dataset.copt === opt));
  document.querySelectorAll('[data-copt-panel]').forEach(p => p.classList.toggle('active', p.dataset.coptPanel === opt));
}
function updateAccTarget(){
  const existing = !!$('accTarget').value;
  $('accNewOnly').hidden = existing;
  $('accSubmit').textContent = existing ? '更新Cookie' : '导入账号';
}
$('accTarget').addEventListener('change', updateAccTarget);
$('accForm').addEventListener('submit', e => { e.preventDefault(); addAccount(); });
function clearAccForm(){
  $('accForm').reset();
  $('accError').textContent = '';
}
/* close 事件可能迟到：窗口已经重新打开时不能清掉新填的内容 */
$('accDialog').addEventListener('close', () => {
  if ($('accDialog').open) return;
  clearAccForm();
  if (!logins.running) loginRecent = false;
});

/* ================= 直接登录：在这台电脑上开登录窗口 ================= */
let logins = {available: false, running: false, accounts: []};
let loginTimer = 0, loginLines = [], loginRecent = false;   // loginRecent：这批的结果还没看过
const LOGIN_STATES = {queued: '还没打开', open: '等待登录', todo: '还差一步', done: '已导入', failed: '未成功', stopped: '已停止'};

async function loadLogins(){
  clearTimeout(loginTimer);
  try{ showLogins(await api('/admin/login-windows')); }catch(e){ /* 下一次再读 */ }
  if (logins.running) loginTimer = setTimeout(loadLogins, 1500);
}
function showLogins(next){
  const done = s => s.accounts.filter(a => a.state === 'done').length;
  const before = logins, saved = done(next);
  logins = next;
  if (next.running) loginRecent = true;
  /* 能直接登录时就不需要命令行脚本 */
  $('coptTabWeb').hidden = !next.available;
  $('coptTabCli').hidden = next.available;
  document.querySelector('#coptTabExt small').hidden = next.available;
  $('loginForm').hidden = next.running;
  $('loginStop').hidden = !next.running;
  $('loginStop').disabled = next.stopping;
  $('loginProgress').hidden = !loginRecent;
  $('loginNote').textContent = next.stopping ? '正在关闭窗口…'
    : next.running ? '请在弹出的窗口里登录 muse.ai。看到聊天界面后等几秒，会自动导入并关闭窗口。如果要求安全验证，请先做完。不要点退出登录。'
    : `已导入 ${saved} 个，未导入 ${next.accounts.length - saved} 个`;
  $('loginList').innerHTML = next.accounts.map(a => `<li class="is-${a.state}">
      <b data-no-i18n>${esc(a.label)}</b><span class="mono" data-no-i18n>${esc(a.proxy)}</span>
      <span class="login-state">${LOGIN_STATES[a.state]}</span>${['todo', 'failed'].includes(a.state) ? `<p>${esc(a.text)}</p>` : ''}</li>`).join('');
  if (before.running && saved > done(before)) loadPool();
  if (before.running && !next.running) finishLogins(saved);
}
/* 全部成功就回到账号列表；否则只留下没成功的，改好后可以再登录一次 */
function finishLogins(saved){
  const left = logins.accounts.map((a, i) => a.state === 'done' ? -1 : i).filter(i => i >= 0);
  $('loginProxies').value = !left.length ? ''
    : loginLines.length === logins.accounts.length ? left.map(i => loginLines[i]).join('\n') : String(left.length);
  countLogins();
  if (left.length) toast(`已导入 ${saved} 个，未导入 ${left.length} 个`, 'warn');
  else toast(`成功导入 ${saved} 个账号`, 'ok');
  if (!left.length && $('accDialog').open && $('coptWeb').classList.contains('active')){
    $('accDialog').close();
    accFilter = '';
    goTab('pool');
  }
}
const readLogins = () => $('loginProxies').value.split('\n').map(line => line.trim()).filter(Boolean);
function countLogins(){
  const lines = readLogins();
  $('loginStart').textContent = `登录 ${lines.length === 1 && /^\d{1,4}$/.test(lines[0]) ? +lines[0] : lines.length || 1} 个账号`;
}
$('loginProxies').addEventListener('input', () => { $('loginError').textContent = ''; countLogins(); });
$('loginForm').addEventListener('submit', async e => {
  e.preventDefault();
  loginLines = readLogins();
  $('loginError').textContent = '';
  $('loginStart').disabled = true;
  try{
    showLogins(await api('/admin/login-windows', {method:'POST', body: JSON.stringify({accounts: loginLines.join('\n'), lang: LANG})}));
    loadLogins();
  }catch(err){
    $('loginError').textContent = err.message;
  }finally{
    $('loginStart').disabled = false;
  }
});
async function stopLogins(){
  $('loginStop').disabled = true;
  try{ showLogins(await api('/admin/login-windows', {method:'DELETE'})); }
  catch(e){ toast(e.message, 'bad'); }
  loadLogins();
}

async function addAccount(){
  const id = $('accTarget').value, raw = $('newCookie').value.trim();
  $('accError').textContent = raw ? '' : '请先粘贴 Cookie';
  if (!raw) return $('newCookie').focus();
  $('accSubmit').disabled = true;
  try{
    if (id){
      const r = await api(`/admin/accounts/${id}/cookies`, {method:'POST', body: JSON.stringify({cookie_header: raw})});
      toast(`Cookie 已更新（${r.cookie_count} 条）`, 'ok');
    }else{
      const batch = raw.split('\n').filter(line => line.trim()).length > 1;
      const r = await api('/admin/accounts', {method:'POST', body: JSON.stringify(batch ? {batch: raw} : {label: $('newLabel').value.trim(), cookie_header: raw})});
      if (r.warning) toast(r.warning, 'warn');
      else toast(`成功导入 ${r.count} 个账号`, 'ok');
    }
    $('accDialog').close();
    accFilter = '';
    goTab('pool');
  }catch(e){
    $('accError').textContent = '导入失败：' + e.message;
  }finally{
    $('accSubmit').disabled = false;
    loadPool();                                   // 失败时也重新读取，避免显示旧的账号数量
  }
}

/* ================= 单个账号的操作 ================= */
/* 打开浏览器的操作要等十几秒：期间行内显示进度，不能重复点 */
async function accRun(id, text, failed, fn){
  if (accBusy.has(id)) return;
  accBusy.set(id, text);
  renderPool();
  try{ await fn(); }
  catch(e){ toast(failed + e.message, 'bad'); }
  finally{ accBusy.delete(id); loadPool(); }
}

const testAcc = id => accRun(id, '正在检测…', '测试失败：', async () => {
  const r = await api(`/admin/accounts/${id}/test`, {method:'POST'});
  const quotaStatus = r.quota_error ? `；额度读取失败：${r.quota_error}` : r.quota ? `；额度已刷新：${r.quota.weekly_used_pct ?? '?'}%` : '';
  toast((r.ok ? '✓ ' : '✗ ') + r.message + quotaStatus, r.ok && !r.quota_error ? 'ok' : 'warn');
});

const keepaliveOne = id => accRun(id, '正在续期…', '保活失败：', async () => {
  const r = await api(`/admin/accounts/${id}/keepalive`, {method:'POST'});
  toast(r.ok ? `✓ 账号保活成功，新到期时间已更新` : `✗ 保活失败: ${r.error||'未知错误'}`, r.ok ? 'ok' : 'bad');
});

const queryQuota = id => accRun(id, '查询中…', '额度查询失败：', async () => {
  const q = await api(`/admin/accounts/${id}/quota`, {method:'POST'});
  if (!q.found) return toast('设置面板里没有读到额度数据（可能是页面结构变了）', 'warn');
  const extra = q.extra_left ? `，额外剩 ${q.extra_left}` : '';
  toast(`额度：${q.plan || '?'}，周用量已用 ${q.weekly_used_pct ?? '?'}%${extra}`, 'ok');
});

async function keepaliveAll(){
  const btn = $('btnKeepaliveAll');
  btn.disabled = true;
  btn.textContent = '正在续期…';
  try{
    const r = await api('/admin/accounts/keepalive?force=true', {method:'POST'});
    if (r.status === 'busy') toast('保活任务正在后台运行中，请稍候查看', 'warn');
    else toast(`✓ 成功保活 ${r.refreshed_count || 0} 个账号，跳过 ${r.skipped_count || 0} 个`, 'ok');
    loadPool();
  }catch(e){ toast('保活执行失败：' + e.message, 'bad'); }
  finally{ btn.disabled = false; btn.textContent = '立即续期全部'; }
}

async function clearCooldown(id){
  try{
    await api(`/admin/accounts/${id}/clear-cooldown`, {method:'POST'});
    toast('已解除该账号的视频冷却', 'ok');
  }catch(e){ toast('解除冷却失败：' + e.message, 'bad'); }
  loadPool();
}

/* 开关立即生效；失败时重新读取，恢复原状 */
async function toggleAcc(id, enabled){
  accounts.find(a => a.id === id).enabled = enabled;
  glide(renderPool, $('poolBody'));      // 正在筛选时，这一行可能会离开列表
  try{
    await api(`/admin/accounts/${id}`, {method:'PATCH', body: JSON.stringify({enabled})});
    toast(enabled ? '已启用' : '已禁用', 'ok');
  }catch(e){ toast('操作失败：' + e.message, 'bad'); }
  loadPool();
}

async function renameAcc(id){
  const label = await ask({title: '账号改名', ok: '保存', value: accounts.find(a => a.id === id).label});
  if (!label) return;
  try{
    await api(`/admin/accounts/${id}`, {method:'PATCH', body: JSON.stringify({label})});
    toast('标签已更新', 'ok');
  }catch(e){ toast('改名失败：' + e.message, 'bad'); }
  loadPool();
}

async function delAcc(id){
  const {label} = accounts.find(a => a.id === id);
  if (!await ask({title: `删除账号「${label}」？`, text: '账号的 Cookie 会一起删除，以后要用需要重新添加。', ok: '删除', danger: true})) return;
  try{
    await leaveWhile([$('poolBody').querySelector(`[data-st-task="${CSS.escape(id)}"]`)], api(`/admin/accounts/${id}`, {method:'DELETE'}));
    toast('已删除', 'ok');
  }catch(e){ toast('删除失败：' + e.message, 'bad'); }
  loadPool();
}

/* ================= 账号代理 ================= */
let proxyAccountId = null;
let proxyBusy = false;
function updateProxyMode(){
  const enabled = $('proxyMode').value === 'proxy';
  $('proxyFields').hidden = !enabled;
  for (const id of ['proxyServer', 'proxyUsername', 'proxyPassword']) $(id).disabled = !enabled || proxyBusy;
  $('proxyServer').required = enabled;
  $('proxyMode').disabled = proxyBusy;
  $('proxySave').disabled = proxyBusy;
  const saved = accounts.find(a => a.id === proxyAccountId)?.proxy;
  $('proxyRemove').disabled = proxyBusy || !saved;
  $('proxyTest').disabled = proxyBusy || !enabled || !$('proxyServer').value.trim();
}
function proxyHasChanges(){
  const saved = accounts.find(a => a.id === proxyAccountId)?.proxy;
  if ($('proxyMode').value !== (saved ? 'proxy' : 'default')) return true;
  return !!saved && ($('proxyServer').value.trim() !== saved.server
    || $('proxyUsername').value !== (saved.username || '') || !!$('proxyPassword').value);
}
function openProxy(id){
  const account = accounts.find(a => a.id === id);
  if (!account) return;
  proxyAccountId = id;
  proxyBusy = false;
  $('proxyForm').reset();
  $('proxyMode').value = account.proxy ? 'proxy' : 'default';
  $('proxyServer').value = account.proxy?.server || '';
  $('proxyUsername').value = account.proxy?.username || '';
  $('proxyError').textContent = '';
  $('proxyResult').textContent = '';
  updateProxyMode();
  $('proxyDialog').showModal();
  $(account.proxy ? 'proxyServer' : 'proxyMode').focus();
}
$('proxyDialog').addEventListener('close', () => {
  if ($('proxyDialog').open) return;              // 迟到的事件，窗口已重新打开
  $('proxyForm').reset();
  proxyAccountId = null;
  proxyBusy = false;
});
$('proxyMode').addEventListener('change', updateProxyMode);
$('proxyForm').addEventListener('input', () => {
  $('proxyResult').textContent = '';
  $('proxyError').textContent = '';
  updateProxyMode();
});
async function saveProxy(remove){
  const id = proxyAccountId;
  if (!id || proxyBusy) return;
  let proxy = null;
  if (!remove && $('proxyMode').value === 'proxy'){
    proxy = {server: $('proxyServer').value.trim(), username: $('proxyUsername').value};
    if ($('proxyPassword').value) proxy.password = $('proxyPassword').value;
  }
  proxyBusy = true;
  updateProxyMode();
  $('proxyError').textContent = '';
  $('proxyResult').textContent = '';
  try{
    await api('/admin/accounts/' + encodeURIComponent(id), {method:'PATCH', body:JSON.stringify({proxy})});
    if (proxyAccountId === id) $('proxyDialog').close();
    toast(proxy ? '代理已保存，下次请求生效' : '代理已移除，恢复默认网络', 'ok');
    await loadPool();
  }catch(e){
    if (proxyAccountId === id) $('proxyError').textContent = e.message;
  }finally{
    if (proxyAccountId === id) { proxyBusy = false; updateProxyMode(); }
  }
}
async function testProxy(){
  const id = proxyAccountId;
  if (!id || proxyBusy) return;
  $('proxyError').textContent = '';
  if (!$('proxyServer').value.trim()) {
    $('proxyError').textContent = '请输入代理链接';
    return;
  }
  const proxy = {server: $('proxyServer').value.trim(), username: $('proxyUsername').value};
  if ($('proxyPassword').value) proxy.password = $('proxyPassword').value;
  proxyBusy = true;
  updateProxyMode();
  $('proxyResult').textContent = '正在通过当前输入的代理检测出口与 Muse 会话…';
  try{
    const r = await api('/admin/accounts/' + encodeURIComponent(id) + '/proxy/test', {method:'POST', body:JSON.stringify({proxy})});
    const label = value => value === true ? '已确认' : value === false ? '未通过' : '未确认';
    const lines = ['代理连通：' + label(r.proxy_reachable)];
    if (r.exit_ip) lines.push('出口 IP：' + r.exit_ip);
    if ('session_ok' in r) lines.push('Muse 会话：' + label(r.session_ok));
    if (r.workspace_status) lines.push('工作区状态：' + r.workspace_status);
    if (r.message) lines.push(r.message);
    if (proxyAccountId === id) {
      $('proxyResult').textContent = lines.join('\n');
      $('proxyResult').style.color = r.ok ? 'var(--ok)' : 'var(--warn)';
    }
    await loadPool();
  }catch(e){
    if (proxyAccountId === id) {
      $('proxyResult').textContent = '';
      $('proxyError').textContent = e.message;
    }
  }finally{
    if (proxyAccountId === id) { proxyBusy = false; updateProxyMode(); }
  }
}
$('proxyForm').addEventListener('submit', event => { event.preventDefault(); saveProxy(false); });
$('proxyRemove').addEventListener('click', () => saveProxy(true));
$('proxyTest').addEventListener('click', testProxy);
