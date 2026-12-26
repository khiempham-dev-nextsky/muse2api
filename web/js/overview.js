/* ================= 总览 ================= */
let overview = null;
let ovProgress = null;            // 正在全部重新检测：{done, total}
const OV_STATES = {ok: ['on', '可用'], new: ['', '未检测'], bad: ['off', '异常'], off: ['', '已禁用']};
const OV_PROXIES = {live: ['on', '已连通'], dead: ['off', '连不上'], unknown: ['', '还没测试'], none: ['', '默认网络']};

const ovNum = n => new Intl.NumberFormat(LANG).format(n);
const ovTokens = n => new Intl.NumberFormat(LANG, {notation: 'compact', compactDisplay: 'long', maximumFractionDigits: 1}).format(n);
const ovDate = (date, time) => new Intl.DateTimeFormat(LANG, {day: '2-digit', month: '2-digit', ...time}).format(date).replace('-', '/');
const ovDay = day => ovDate(new Date(day + 'T12:00'));
const ovTime = ts => ovDate(new Date(ts * 1000), {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
const ovPct = pct => Math.round(pct);
/* 内容没变就不动，提示和选中的文字不会被每次刷新打断 */
function ovPut(el, html){
  if (el.ovHtml === html) return;
  el.innerHTML = el.ovHtml = html;
  $('ovTip').hidden = true;
}

async function loadOverview(){
  try{
    overview = await api('/admin/overview');
    renderOverview();
  }catch(e){
    if (overview) return;         // 保留上一次读到的内容，下次刷新再试
    $('ovEmpty').textContent = authOK === false ? '请先填入 API Key 并点「保存」' : '加载失败：' + e.message;
  }
}

function renderOverview(){
  if (!overview) return;
  const {accounts: rows, totals, made, days, cost} = overview;
  $('ovEmpty').hidden = !!rows.length;
  $('ovPool').hidden = $('ovList').hidden = $('ovCheck').hidden = !rows.length;
  ovPut($('ovEmpty'), '<p>还没有账号。添加一个 muse.ai 账号后就能开始生成。</p><button type="button" onclick="openAddAccount()">添加账号</button>');
  $('ovCheck').disabled = !!ovProgress || !totals.enabled;
  $('ovCheck').textContent = ovProgress ? `正在检测 ${ovProgress.done}/${ovProgress.total}` : '全部重新检测';
  $('ovSub').textContent = totals.quota_at ? `额度读取于 ${ago(totals.quota_at)}` : '剩余额度、账号、代理和已生成的数量。';

  $('ovVideos').textContent = ovNum(totals.videos_left);
  $('ovImages').textContent = ovNum(totals.images_left);
  $('ovCost').textContent = `这是估算：muse.ai 只显示本周额度用了百分之几。按实际用量，一段约 10 秒的视频约占 ${ovNum(cost.video)}%，一张图片约占 ${ovNum(cost.image)}%。`;
  $('ovUnknown').textContent = totals.quota_unknown ? `有 ${totals.quota_unknown} 个账号还没读到额度，没有算进来。` : '';
  $('ovCells').classList.toggle('is-many', rows.length > 24);
  ovPut($('ovCells'), rows.filter(a => a.state !== 'off').map(a => {
    const known = a.left_pct != null && a.state !== 'bad', pct = known ? ovPct(a.left_pct) : 0;
    const tip = `<b data-no-i18n>${esc(a.label)}</b><span>${known ? `本周还剩 ${pct}%` : a.state === 'bad' ? '异常' : '还没读到额度'}</span>`;
    return `<i class="${a.busy ? 'is-live ' : ''}${known ? '' : 'is-none'}" data-tip="${esc(tip)}"><b class="${ovLevel(pct)}" style="height:${pct}%"></b></i>`;
  }).join(''));

  const stat = (label, value, sub, bad) => `<div><dt>${label}</dt><dd><b data-no-i18n>${value}</b><small class="${bad ? 'bad' : ''}">${sub}</small></dd></div>`;
  ovPut($('ovStats'), [
    stat('可用账号', `${totals.ok}/${totals.enabled}`, totals.bad ? `${totals.bad} 个异常` : totals.new ? `${totals.new} 个未检测` : '全部正常', totals.bad),
    stat('连通的代理', `${totals.proxies_live}/${totals.proxies}`, !totals.proxies ? '没有账号使用代理' : totals.proxies_dead ? `${totals.proxies_dead} 个连不上`
      : totals.proxies_live < totals.proxies ? `${totals.proxies - totals.proxies_live} 个还没测试` : '全部正常', totals.proxies_dead),
    stat('本周剩余额度', totals.left_pct == null ? '—' : ovPct(totals.left_pct) + '%', `${totals.quota_accounts} 个账号平均`),
    stat('额外 token', ovTokens(totals.extra_tokens), '不会过期，没有算进估算'),
  ].join(''));

  ovPut($('ovMade'), ovChart('图片', made.image, days, 'image', '张图片') + ovChart('视频', made.video, days, 'video', '段视频'));
  ovPut($('ovDays'), `<caption>最近 14 天每天生成的数量</caption><tr><th>日期</th><th>图片</th><th>视频</th></tr>`
    + days.map(d => `<tr><td data-no-i18n>${ovDay(d.day)}</td><td data-no-i18n>${d.image}</td><td data-no-i18n>${d.video}</td></tr>`).join(''));
  ovPut($('ovRows'), rows.map(ovRow).join(''));
}

const ovLevel = left => left > 50 ? '' : left > 20 ? 'warn' : 'bad';
const ovState = ([cls, text]) => `<span class="ov-state ${cls}"><span class="led"></span><span>${text}</span></span>`;
const ovUntil = ts => {
  const left = ts - Date.now() / 1000;
  return left >= 86400 ? `${Math.floor(left / 86400)} 天后重置` : `${Math.max(1, Math.ceil(left / 3600))} 小时后重置`;
};

/* 一种作品一张图：数量差很多，不能共用一条纵轴 */
function ovChart(name, total, days, kind, unit){
  const top = Math.max(...days.map(d => d[kind])), peak = days.findLastIndex(d => d[kind] === top);
  const figure = (label, n) => `<div><dt>${label}</dt><dd data-no-i18n>${ovNum(n)}</dd></div>`;
  return `<section class="ov-kind"><h3>${name}</h3>
    <dl>${figure('今天', total.today)}${figure('近 7 天', total.week)}${figure('全部', total.all)}</dl>
    <div class="ov-chart" aria-hidden="true">${days.map((d, i) => {
      const tip = `<b data-no-i18n>${ovDay(d.day)}</b><span>${ovNum(d[kind])} ${unit}</span>`;
      return `<span data-tip="${esc(tip)}">${top && i === peak ? `<em data-no-i18n>${ovNum(top)}</em>` : ''}<i style="height:${top ? d[kind] / top * 100 : 0}%"></i></span>`;
    }).join('')}</div>
    <div class="ov-axis" aria-hidden="true"><span data-no-i18n>${ovDay(days[0].day)}</span><span>今天</span></div></section>`;
}

function ovRow(a){
  const checking = accBusy.has(a.id), {proxy} = a;
  const quota = a.left_pct == null ? '<span class="ov-dim">还没读到</span>'
    : `<b>剩 ${ovPct(a.left_pct)}%</b><span class="acc-bar" aria-hidden="true"><i class="${ovLevel(a.left_pct)}" style="width:${ovPct(a.left_pct)}%"></i></span>`
      + (a.reset_at ? `<small title="${fmtTime(a.reset_at)}">${ovUntil(a.reset_at)}</small>` : '');
  const room = a.left_pct == null || ['bad', 'off'].includes(a.state) ? '<span class="ov-dim" data-no-i18n>—</span>'
    : a.video_paused_until ? `<span>${ovNum(a.images_left)} 张图片</span><small class="warn">视频暂停到 ${ovTime(a.video_paused_until)}</small>`
    : `<span>${ovNum(a.videos_left)} 段视频</span><small>或 ${ovNum(a.images_left)} 张图片</small>`;
  const status = checking ? '<span class="ov-state"><span class="spin"></span>正在检测…</span>'
    : a.busy ? ovState(['is-live', '运行中']) : ovState(OV_STATES[a.state]);
  const cell = (label, html) => `<td data-label="${esc(t(label))}">${html}</td>`;
  return `<tr class="is-${a.state}"><th scope="row"><button type="button" onclick="ovOpen('${esc(a.id)}')" title="在账号池中查看" data-no-i18n>${esc(a.label)}</button></th>`
    + cell('状态', status + (a.note && !checking ? `<small class="bad" data-mt>${esc(a.note)}</small>` : ''))
    + cell('本周额度', quota) + cell('还能生成', room)
    + cell('已生成', `<span>${ovNum(a.made.image)} 张图片</span><small>${ovNum(a.made.video)} 段视频</small>`)
    + cell('代理', ovState(OV_PROXIES[proxy.state]) + (proxy.server ? `<small class="mono" data-no-i18n title="${esc(proxy.ip ? 'IP ' + proxy.ip : '')}">${esc(proxy.server.replace(/^http:\/\//, ''))}</small>` : ''))
    + '</tr>';
}

function ovOpen(id){
  accFilter = '';
  accOpen.add(id);
  goTab('pool');
  renderPool();
  document.querySelector(`#poolBody [data-st-task="${CSS.escape(id)}"]`)?.scrollIntoView({block: 'center'});
}

/* 逐个真实检测：先测代理，连得上再打开 muse.ai 读登录状态和额度；同时最多 3 个 */
async function ovCheckAll(){
  const queue = overview.accounts.filter(a => a.state !== 'off' && !accBusy.has(a.id));
  if (ovProgress || !queue.length) return;
  ovProgress = {done: 0, total: queue.length};
  const lane = async () => {
    for (let a; a = queue.shift();){
      accBusy.set(a.id, '正在检测…');
      renderOverview();
      try{
        const route = a.proxy.state === 'none' || await api(`/admin/accounts/${a.id}/proxy/test`, {method: 'POST'});
        if (route === true || route.proxy_reachable) await api(`/admin/accounts/${a.id}/test`, {method: 'POST'});
      }catch(e){ /* 正在生成的账号会被拒绝；其他结果都写在账号状态里 */ }
      accBusy.delete(a.id);
      ovProgress.done++;
      await loadOverview();
    }
  };
  await Promise.all([lane(), lane(), lane()]);
  ovProgress = null;
  loadPool();
  await loadOverview();
  const {ok, enabled} = overview.totals;
  toast(`检测完成：${ok}/${enabled} 个账号可用`, ok === enabled ? 'ok' : 'warn');
}

/* 指着柱子或格子时显示具体数字 */
$('tab-overview').addEventListener('pointerover', e => {
  const mark = e.target.closest('[data-tip]'), tip = $('ovTip');
  tip.hidden = !mark;
  if (!mark) return;
  tip.innerHTML = mark.dataset.tip;
  const r = mark.getBoundingClientRect();
  tip.style.left = Math.min(innerWidth - tip.offsetWidth - 8, Math.max(8, r.left + r.width / 2 - tip.offsetWidth / 2)) + 'px';
  tip.style.top = Math.max(8, r.top - tip.offsetHeight - 8) + 'px';
});
$('tab-overview').addEventListener('pointerleave', () => { $('ovTip').hidden = true; });
