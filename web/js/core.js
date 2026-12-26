/* ================= 基础 ================= */
const $ = id => document.getElementById(id);
const KEY_STORE = 'muse2api_key';
let KEY = localStorage.getItem(KEY_STORE) || new URLSearchParams(location.search).get('key') || '';
$('key').value = KEY;

/* 登录状态：控制提示条和 Key 输入框高亮 */
let authOK = null;
function setAuth(ok){
  if (authOK === ok) return;
  authOK = ok;
  $('authBanner').classList.toggle('show', !ok);
  $('keyBox').classList.toggle('ok', ok);
  $('keyBox').classList.toggle('miss', !ok);
  $('keyLbl').textContent = ok ? '✓ 已登录' : KEY ? 'API Key 无效' : 'API Key 必填';
  renderConn();
}

/* 侧栏底部的「连接」按钮：把登录、服务、账号状态合成一句话 */
let serviceOK = null, accountsReady = false;
function renderConn(){
  const usable = accountsReady && accounts.some(a => a.enabled);
  const [state, text] = authOK === false ? ['warn', '填写 API Key']
    : serviceOK === false ? ['off', '服务连接失败']
    : !serviceOK || !accountsReady ? ['', '正在连接…']
    : usable ? ['on', '已连接'] : ['warn', '没有可用账号'];
  $('connBtn').className = 'conn ' + state;
  $('connText').textContent = text;
  $('connBtn').title = text;
  $('connBtn').setAttribute('aria-label', text);
}
$('connPanel').addEventListener('toggle', e => { if (e.newState === 'open' && authOK === false) $('key').focus(); });

/* 有任务在生成时，标志灯和页面顶光变成橙色，菜单显示数量 */
const isRunning = task => ['queued', 'processing'].includes(_normTaskStatus(task.status));
function setRunning(tasks){
  const n = tasks.filter(isRunning).length;
  document.body.classList.toggle('is-live', n > 0);
  $('navRun').hidden = !n;
  $('navRun').textContent = n;
}

let keyAttempt = 0;
$('key').addEventListener('input', event => {
  ++keyAttempt; // Ignore pending validation if the user edits the field.
  if (event.inputType === 'insertFromPaste' && event.target.value.trim()) saveKey(false);
});
$('key').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.isComposing) saveKey();
});

async function saveKey(remember = true){
  const candidate = $('key').value.trim();
  const attempt = ++keyAttempt;
  if (!candidate){
    KEY = '';
    localStorage.removeItem(KEY_STORE);
    authOK = null;
    setAuth(false);
    toast('已清除 API Key', 'warn');
    return;
  }
  // Validate before replacing a working key or writing to browser storage.
  try {
    const r = await fetch('/admin/status', {headers:{Authorization:'Bearer ' + candidate}});
    if (attempt !== keyAttempt) return;
    if (r.status === 401){
      $('key').value = KEY;
      return toast('密钥无效，请检查粘贴的内容', 'bad');
    }
    if (!r.ok || typeof (await r.json()).browser_running !== 'boolean') throw new Error();
  } catch (e) {
    if (attempt === keyAttempt) toast('无法验证密钥，请稍后重试', 'warn');
    return;
  }
  if (attempt !== keyAttempt) return;
  KEY = candidate;
  setAuth(true);
  if (remember){
    try {
      localStorage.setItem(KEY_STORE, KEY);
      toast('API Key 已保存到本机浏览器，下次打开自动带上', 'ok');
    } catch (e) { toast('本页已登录，浏览器未能保存密钥', 'warn'); }
  } else {
    toast('已验证，仅本页有效。点击「保存」可记住密钥', 'ok');
  }
  refreshAll();
}

/* 出错的提示停留更久；指针停在上面时不消失，点一下关闭；连续相同的提示只留一条 */
function toast(msg, kind = ''){
  const box = $('toasts'), same = [...box.children].find(el => el.toastKey === kind + msg);
  if (same) return same.toastStay();
  const d = document.createElement('div');
  d.className = 'toast ' + kind;
  d.dataset.mt = '';
  d.textContent = msg;
  d.toastKey = kind + msg;
  let timer = 0;
  const close = () => {
    clearTimeout(timer);
    d.toastKey = '';
    d.classList.add('is-leaving');
    setTimeout(() => glide(() => d.remove(), box), 140);
  };
  d.toastStay = (ms = kind === 'bad' ? 7000 : 3600) => { clearTimeout(timer); timer = setTimeout(close, ms); };
  d.toastStay();
  d.addEventListener('pointerenter', () => clearTimeout(timer));
  d.addEventListener('pointerleave', () => { if (d.toastKey) d.toastStay(1500); });
  d.addEventListener('click', close);
  glide(() => {
    box.append(d);
    box.togglePopover(false);           // 重新打开才会排在弹窗上面
    box.togglePopover(true);
  }, box);
}

async function api(path, opts){
  opts = opts || {};
  opts.headers = Object.assign({'Content-Type':'application/json'}, opts.headers || {});
  const requestKey = KEY;
  const checksAuth = ['/admin/status', '/admin/accounts', '/admin/apikey'].includes(path);
  if (requestKey) opts.headers['Authorization'] = 'Bearer ' + requestKey;
  const r = await fetch(path, opts);
  const txt = await r.text();
  let data; try { data = JSON.parse(txt); } catch(e){ data = null; }
  // Public update checks, proxy errors and responses for previous keys cannot prove login.
  if (checksAuth && requestKey === KEY){
    if (r.status === 401) setAuth(false);
    else if (r.ok && data) setAuth(true);
  }
  if (r.status === 401){
    throw new Error('API Key 未填写或填写错误');
  }
  if (!r.ok) {
    let msg = '';
    if (data) {
      if (typeof data.detail === 'string') msg = data.detail;
      else if (Array.isArray(data.detail)) msg = data.detail.map(e => (e.msg || 'Invalid value').replace(/^Value error, /, '')).join('; ');
      else if (typeof data.message === 'string') msg = data.message;
      else if (data.error) msg = typeof data.error === 'string' ? data.error : (data.error.message || JSON.stringify(data.error));
    }
    if (!msg && txt) {
      const statusHints = {
        400: '请求参数有误 (HTTP 400)，请检查输入内容',
        403: '服务器拒绝了该请求 (HTTP 403)，请确认登录状态与访问权限',
        404: '接口不存在 (HTTP 404)，可能是版本不匹配，请刷新页面或更新服务端',
        409: '账号或任务正在使用中，请稍后重试 (HTTP 409)',
        405: '服务端不支持该请求方式 (HTTP 405)，请刷新页面或更新服务端',
        413: '提交内容过大 (HTTP 413)，请减少本次提交的数据量后重试',
        429: '请求过于频繁 (HTTP 429)，请稍等片刻后重试',
        500: '服务端内部错误 (HTTP 500)，请稍后重试或查看服务器日志',
        502: '服务返回网关错误 (HTTP 502)，请稍后重试；持续失败请查看服务器日志',
        503: '服务暂时不可用 (HTTP 503)，可能正在重启或过载，请稍后重试',
        504: '网关超时 (HTTP 504)，上游处理时间过长，请稍后重试或调整反代超时设置',
      };
      msg = statusHints[r.status] || ('服务返回了无法解析的响应 (HTTP ' + r.status + ')，请稍后重试或查看服务器日志');
    }
    throw new Error(msg || ('HTTP ' + r.status));
  }
  return data;
}

function esc(s){
  return String(s == null ? '' : s).replace(/[&<>"']/g, c =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function fmtBytes(n){
  if (!n && n !== 0) return '—';
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n/1024).toFixed(1) + ' KB';
  return (n/1048576).toFixed(2) + ' MB';
}
function fmtTime(ts){
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  const p = n => String(n).padStart(2,'0');
  return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
/* 42 -> "42s"，222 -> "3m 42s" */
function fmtSpan(seconds){
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? s + 's' : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`;
}
/* 分页按钮；只有一页时不显示。go 是跳转函数名 */
function pagerButtons(page, pages, go){
  if (pages <= 1) return '';
  const btn = (p, text, attrs = '') => `<button type="button" class="pg-btn" onclick="${go}(${p})" ${attrs}>${text}</button>`;
  const step = (p, text, label) => btn(p, text, `aria-label="${label}" ${p < 1 || p > pages ? 'disabled' : ''}`);
  const dots = '<span class="pg-dots">…</span>';
  const first = Math.max(1, Math.min(page - 2, pages - 4)), last = Math.min(pages, first + 4);
  let html = step(page - 1, '‹', '上一页');
  if (first > 1) html += btn(1, 1) + (first > 2 ? dots : '');
  for (let p = first; p <= last; p++) html += btn(p, p, p === page ? 'aria-current="page"' : '');
  if (last < pages) html += (last < pages - 1 ? dots : '') + btn(pages, pages);
  return html + step(page + 1, '›', '下一页');
}
function ago(ts){
  if (!ts) return '从未';
  const s = Math.max(0, Math.floor(Date.now()/1000) - ts);
  if (s < 60) return s + ' 秒前';
  if (s < 3600) return Math.floor(s/60) + ' 分钟前';
  if (s < 86400) return Math.floor(s/3600) + ' 小时前';
  return Math.floor(s/86400) + ' 天前';
}

/* ================= 页签 ================= */
function goTab(name){
  const b = document.querySelector(`nav.tabs button[data-t="${name}"]`);
  if (b) b.click();
}
document.querySelectorAll('nav.tabs button').forEach(b => {
  b.onclick = () => {
    closeMediaPreview();
    document.querySelectorAll('nav.tabs button').forEach(x => x.classList.remove('active'));
    document.querySelectorAll('.tab').forEach(x => x.classList.remove('active'));
    b.classList.add('active');
    b.scrollIntoView({block:'nearest', inline:'center'});   // 窄屏时菜单可横向滚动
    $('tab-' + b.dataset.t).classList.add('active');
    scrollTo(0, 0);
    tocSpy();
    if (b.dataset.t === 'overview') loadOverview();
    if (b.dataset.t === 'studio') loadStudio();
    if (b.dataset.t === 'canvas') loadCanvas();
    if (b.dataset.t === 'canvas' || b.dataset.t === 'settings') plannerLoad();
    if (b.dataset.t === 'tasks') loadTasks();
    if (b.dataset.t === 'media') loadMedia();
  };
});

/* ================= 页内目录 ================= */
let tocY = -1;                    // 点击目录后停留的位置；页面再滚动才重新判断
function tocMark(link){
  const toc = link.parentElement;
  for (const a of toc.children) a === link ? a.setAttribute('aria-current', 'true') : a.removeAttribute('aria-current');
  toc.scrollTo({left: link.offsetLeft - (toc.clientWidth - link.offsetWidth) / 2});   // 窄屏时目录横向排列
}
function tocSpy(){
  const toc = document.querySelector('.tab.active .toc');
  if (!toc || scrollY === tocY) return;
  tocY = -1;
  const links = [...toc.children], atEnd = scrollY + innerHeight >= document.documentElement.scrollHeight - 2;
  tocMark(!scrollY ? links[0] : atEnd ? links.at(-1)
    : links.findLast(a => $(a.hash.slice(1)).getBoundingClientRect().top <= 180) || links[0]);
}
/* 打开某一节，需要时先切换页面 */
function goSection(id){
  const section = $(id), tab = section.closest('.tab');
  if (!tab.classList.contains('active')) goTab(tab.id.slice(4));
  section.scrollIntoView();
  section.focus({preventScroll: true});
  tocY = scrollY;
  tocMark(tab.querySelector(`.toc a[href="#${id}"]`));
}
addEventListener('scroll', tocSpy, {passive: true});
document.addEventListener('click', e => {
  const link = e.target.closest('a[href^="#"]');
  if (link){ e.preventDefault(); goSection(link.hash.slice(1)); }
});

/* ================= 接入信息 / API Key ================= */
let realKey = '';
let keyShown = false;

/* 设置页的 BASE URL，以及文档示例里的服务地址 */
function showBase(url){
  $('inBase').value = url;
  document.querySelectorAll('[data-base]').forEach(el => { el.textContent = url.replace(/\/v1$/, ''); });
}
showBase(location.origin + '/v1');

async function loadApikey(){
  try{
    const d = await api('/admin/apikey');
    realKey = d.api_key || '';
    showBase(d.base_url || (location.origin + '/v1'));
    renderKey();
    fillExtFields(d.base_url);
    fillCmds(d.base_url);
  }catch(e){
    showBase(location.origin + '/v1');
    fillExtFields(location.origin);
    for (const id of ['cmdMany', 'cmdText']) $(id).textContent = '（先填入 API Key，这里会生成完整命令）';
  }
}

function maskKey(k){
  if (!k) return '';
  return k.length <= 14 ? k : k.slice(0, 8) + '••••••••••••••' + k.slice(-4);
}
function renderKey(){
  $('inKey').value = keyShown ? realKey : maskKey(realKey);
  $('keyEye').textContent = keyShown ? '隐藏' : '显示';
}
function toggleKey(){ keyShown = !keyShown; renderKey(); }

/* 本机脚本的两条命令；macOS / Linux 上通常只有 python3 */
function fillCmds(baseUrl){
  const root = (baseUrl || location.origin).replace(/\/v1\/?$/, '').replace(/\/+$/, '');
  const python = /Win/.test(navigator.platform) ? 'python' : 'python3';
  const cmd = `${python} get_muse_cookie.py --base ${root} --key ${realKey || '你的API_KEY'} --lang ${LANG}`;
  $('cmdMany').textContent = cmd + ' --many';
  $('cmdText').textContent = cmd + ' --label muse-01';
}

async function copyText(v){
  if (!v) return toast('没有可复制的内容', 'warn');
  try{
    await navigator.clipboard.writeText(v);
    toast('已复制到剪贴板', 'ok');
  }catch(e){
    const ta = document.createElement('textarea');   // 非 https 时的兜底
    ta.value = v; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); toast('已复制到剪贴板', 'ok'); }
    catch(_){ toast('复制失败，请手动选中复制', 'warn'); }
    ta.remove();
  }
}
async function copyEl(id){ await copyText($(id).value); }
async function copyKey(){ await copyText(realKey); }
async function cp(btn){ await copyText(btn.closest('.code').querySelector('pre').textContent); }
async function copyCmd(id){ await copyText($(id).textContent); }
async function copyExKey(){ await copyText($('exKey').value); }

/* 扩展方案：把 BASE URL / API Key 填进页面上的复制框 */
function fillExtFields(baseUrl){
  const root = (baseUrl || location.origin)
    .replace(/\/v1\/?$/i, '').replace(/\/+$/, '');
  if ($('exBase')) $('exBase').value = root;
  if ($('exKey')) $('exKey').value = realKey || '';
}
async function loadExtFiles(){
  const el = $('extFiles');
  if (!el) return;
  el.textContent = '读取中…';
  try{
    const d = await api('/admin/extension/files');
    const files = d.files || [];
    el.innerHTML = files.length
      ? `包含 ${files.length} 个文件：` + files.map(f => `<code>${esc(f)}</code>`).join('、')
      : '（扩展目录为空，请检查部署）';
  }catch(e){
    el.textContent = '读取失败：' + e.message;
  }
}

async function rotateKey(){
  if (!await ask({title: '重新生成 API Key？', text: '旧 Key 会立即失效，已经接入的项目必须同步更新，否则会报 401。', ok: '重新生成', danger: true})) return;
  try{
    const d = await api('/admin/apikey/rotate', {method:'POST'});
    realKey = d.api_key;
    ++keyAttempt;
    KEY = d.api_key;
    localStorage.setItem(KEY_STORE, KEY);
    $('key').value = KEY;
    keyShown = true; renderKey();
    fillCmds($('inBase').value);
    toast('已生成新 Key 并立即生效，本页已自动更新', 'ok');
  }catch(e){ toast('生成失败：' + e.message, 'bad'); }
}

