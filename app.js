const $ = id => document.getElementById(id);
const esc = text => String(text == null ? '' : text).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeURL = value => { try { const u = new URL(value); return u.protocol === 'https:' ? u.href : '#'; } catch { return '#'; } };
const topicName = t => [t.name, t.nameEn].filter(Boolean).join(' · ');
let topics = [], catalog, current, entry;
let sourceReport = null;
let categoryConfig = null;
let categorySelects = [];
const safeImageURL = value => /^assets\/publisher\/[a-f0-9]{32}\.(png|jpg|gif|webp)$/.test(value || '') ? new URL(value,document.baseURI).href : safeURL(value);
const imageAccessRestricted = p => ['access_restricted','host_deferred'].includes(p.publisherImageStatus);
const figureLabel = p => (p.figure || {}).provider === 'publisher' ? '摘要图 · 出版社' : ((p.figure || {}).provider === 'publisher-rss' ? p.figure.kind+' · 出版社' : ((p.figure || {}).provider === 'pmc-cloud' ? '摘要图 · PMC' : ((p.figure || {}).kind || (imageAccessRestricted(p) ? '原图获取受限 · 文献封面' : '文献封面'))));
const publisherStatus = s => ({found:'已配上出版社摘要图',host_deferred:'站点访问受限，未逐篇读取',access_restricted:'访问受限',no_graphic_detected:'本次未检测到摘要图',doi_not_verified:'页面 DOI 未能核对',doi_mismatch:'页面 DOI 不符',image_unavailable:'图片地址暂不可用',request_failed:'网络请求失败',http_error:'页面请求失败'}[s] || s);
function automaticCoverage(r) {
  const a = r.automaticGraphics;
  if (!a) return '';
  return '<section id="automatic-coverage"><h3>自动配图采集</h3><p>'+esc(a.cachedFigures)+' 张已按 DOI 核对的配图 · 最近运行 '+esc(a.updated.slice(0,10))+'</p><p>自动读取出版社官方 RSS 和 PMC/NLM 开放全文。图形摘要、期刊目录图、正文插图分别标注；来源没有提供可读取的图片时保留封面。</p><p>本轮补图 '+esc(a.addedImages)+' 篇 · 升级为图形摘要 '+esc(a.upgradedToAbstract)+' 篇</p></section>';
}
function publisherCoverage(r) {
  if (!r.publisher) return '';
  return `<section id="publisher-coverage"><h3>出版社摘要图</h3><p>${r.publisher.publisherGraphics} 篇已配图 · 最近检查 ${esc(r.publisher.updated.slice(0,10))}</p><p>访问受限不代表文章没有摘要图；未检测到也可能是页面结构暂不支持。</p><ul>${Object.entries(r.publisher.statuses).map(([s,n])=>`<li>${esc(publisherStatus(s))}：${n}</li>`).join('')}</ul><details><summary>逐篇查看出版社检查结果</summary><ul>${(r.publisherAttempts||[]).map(p=>`<li><a href="${esc(safeURL(p.source))}" target="_blank" rel="noopener">${esc(p.doi)}</a> · ${esc(publisherStatus(p.status))}</li>`).join('')}</ul></details></section>`;
}
function crossrefCoverage(r) {
  const c = r.crossref;
  if (!c || !c.summary) return '';
  return `<section id="crossref-coverage"><h3>Crossref 补充</h3><p>最近补充 ${esc(c.summary.addedPapers)} 篇 · 缓存 ${esc(c.summary.cachedPapers)} 篇 · 成功查询 ${esc(c.summary.successfulQueries)} 个主题</p><p>只补充标题或摘要出现主题词的期刊论文；Europe PMC 已有记录优先保留。</p></section>`;
}
const metadataLabel = p => p.metadataSource === 'crossref' ? 'Crossref' : 'Europe PMC';
const publicationDate = p => p.publicationDate || p.year || '';
const dateSortKey = p => (publicationDate(p) + '-01-01').slice(0, 10);
const dateSourceLabel = p => p.dateSource === 'online' ? '在线发表' : '发表日期';
function dateMarkup(p) {
  const date = publicationDate(p);
  if (!date) return '<span class="date-precision">发表日期未提供</span>';
  const precision = date.length === 4 ? '仅提供年份' : (date.length === 7 ? '未提供具体日' : '');
  return `<span>${dateSourceLabel(p)}</span> <time datetime="${esc(date)}">${esc(date)}</time>${precision ? ` <span class="date-precision">${precision}</span>` : ''}`;
}
function cover(p) {
  return `<div class="paper-cover"><div class="cover-journal">${esc(p.journal || 'RESEARCH PAPER')}</div><div class="cover-year">${esc(p.year)}</div><div class="cover-title">${esc(p.title)}</div><div class="cover-note">文献封面 · 非原文图片</div></div>`;
}
function visual(p) {
  return `<div class="visual ${p.figure ? '' : 'no-image'}">${p.figure ? `<img loading="lazy" src="${esc(safeImageURL(p.figure.url))}" alt="${esc(figureLabel(p))}"><div class="image-fallback" hidden>${cover(p)}</div>` : cover(p)}<span class="tag">${esc(figureLabel(p))}</span></div>`;
}
function categoryLabel(dim, id) {
  if (categoryConfig && id === categoryConfig.unknownId) return categoryConfig.unknownLabel || id;
  var found = null;
  (dim.categories || []).forEach(function(c) { if (c.id === id) found = c.label; });
  return found || id;
}
function categoryTags(p) {
  if (!p.categories || !categoryConfig) return '';
  var parts = [];
  categoryConfig.dimensions.forEach(function(dim) {
    (p.categories[dim.id] || []).forEach(function(id) {
      var label = categoryLabel(dim, id);
      if (label) parts.push(label);
    });
  });
  return parts.length ? '<div class="category-tags">' + parts.map(function(n) { return '<span class="category-tag">' + esc(n) + '</span>'; }).join('') + '</div>' : '';
}
function topicDimensions() {
  if (!categoryConfig || !Array.isArray(categoryConfig.dimensions)) return [];
  if (!current || current.id === 'all') return [];
  var byId = {};
  categoryConfig.dimensions.forEach(function(dim) { byId[dim.id] = dim; });
  var ids = categoryConfig.topics && categoryConfig.topics[current.id];
  if (!Array.isArray(ids)) return categoryConfig.dimensions;
  return ids.map(function(id) { return byId[id]; }).filter(Boolean);
}
function buildCategoryFilters() {
  var box = $('cat-filters');
  if (!box || !categoryConfig || !Array.isArray(categoryConfig.dimensions)) return;
  box.innerHTML = '';
  categorySelects = [];
  topicDimensions().forEach(function(dim) {
    var select = document.createElement('select');
    select.id = 'cat-' + dim.id;
    select.setAttribute('aria-label', dim.label);
    var html = '<option value="">' + esc(dim.label) + '</option>';
    (dim.categories || []).forEach(function(c) {
      html += '<option value="' + esc(c.id) + '">' + esc(c.label) + '</option>';
    });
    if (categoryConfig.unknownId) html += '<option value="' + esc(categoryConfig.unknownId) + '">' + esc(categoryConfig.unknownLabel || '未明确') + '</option>';
    select.innerHTML = html;
    select.addEventListener('input', render);
    categorySelects.push(select);
    box.appendChild(select);
  });
}
function categoryMatch(p) {
  if (!categoryConfig || !current || current.id === 'all') return true;
  var cats = p.categories || {};
  var dims = topicDimensions();
  for (var i = 0; i < dims.length; i++) {
    var dim = dims[i];
    var select = $('cat-' + dim.id);
    var value = select ? select.value : '';
    if (value && (cats[dim.id] || []).indexOf(value) === -1) return false;
  }
  return true;
}
function topicTags(p) {
  const names = (p.topics || []).map(id => { const t = topics.find(x => x.id === id); return t ? t.name : id; });
  return names.length ? `<div class="topic-tags">${names.map(n => `<span class="topic-tag">${esc(n)}</span>`).join('')}</div>` : '';
}
function nav() {
  const term = $('topic-search').value.toLowerCase();
  $('topics').innerHTML = topics.filter(t => topicName(t).toLowerCase().includes(term)).map(t => `<button class="${t.id === (current && current.id) ? 'active' : ''}" data-id="${esc(t.id)}"><span class="avatar">${t.name.slice(0, 1)}</span>${esc(topicName(t))}<span class="count">${catalog && catalog.topics[t.id] ? catalog.topics[t.id].paperCount : '—'}</span></button>`).join('');
  $('topics').querySelectorAll('button').forEach(b => b.onclick = () => select(b.dataset.id));
}
const entryCache = Object.create(null);
let selectionVersion = 0;
let bootVersion = 0;
function setControlsDisabled(disabled) {
  ['paper-search','year','sort','only-images','only-abstracts','sources','export'].forEach(id => { $(id).disabled = disabled; });
  categorySelects.forEach(function(select) { select.disabled = disabled; });
}
function clearLoadError() {
  $('load-error').hidden = true;
  $('load-error-message').textContent = '';
}
function showLoadError(message) {
  $('load-error-message').textContent = message;
  $('load-error').hidden = false;
  $('retry-load').disabled = false;
  $('result-count').textContent = '论文暂时未能载入';
  $('status').textContent = message;
  $('papers').innerHTML = '';
  setControlsDisabled(true);
  document.documentElement.setAttribute('data-gallery-state', 'error');
}
function requestJSON(url, timeout = 20000) {
  return new Promise((resolve, reject) => {
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (error) reject(error); else resolve(value);
    };
    const timer = setTimeout(() => {
      const error = new Error('Request timed out'); error.code = 'timeout';
      finish(error);
      if (controller) controller.abort();
    }, timeout);
    try {
      fetch(url, controller ? {signal:controller.signal} : {}).then(response => {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
      }).then(value => finish(null, value), error => finish(error));
    } catch (error) { finish(error); }
  });
}
function topicHeading() {
  $('name').textContent = topicName(current); $('breadcrumb').textContent = topicName(current);
  $('description').textContent = current.description || '';
}
async function select(id) {
  const version = ++selectionVersion;
  current = topics.find(t => t.id === id) || topics[0];
  if (!current) return;
  const topic = current;
  history.replaceState(null, '', '#' + topic.id);
  entry = null;
  topicHeading(); nav(); clearLoadError(); setControlsDisabled(true);
  $('paper-search').value = ''; $('year').value = ''; $('only-images').checked = false;
  $('only-abstracts').checked = false;
  if (categoryConfig) buildCategoryFilters();
  setControlsDisabled(true);
  var catBox = $('cat-filters');
  if (catBox) catBox.hidden = !(categoryConfig && current.id !== 'all' && topicDimensions().length);
  $('loaded').textContent = '—'; $('total').textContent = '—'; $('figures').textContent = '—';
  $('updated').textContent = '';
  $('papers').innerHTML = '';
  $('result-count').textContent = '正在读取 ' + topicName(topic) + ' 的论文…';
  $('status').textContent = '';
  document.documentElement.setAttribute('data-gallery-state', 'loading');
  if (!catalog) return;
  try {
    const item = catalog.topics[topic.id];
    const expected = 'data/topics/' + topic.id + '.json';
    if (!item || item.file !== expected) throw new Error('Missing topic index');
    const data = entryCache[topic.id] || await requestJSON(item.file);
    if (version !== selectionVersion) return;
    if (!data || !Array.isArray(data.papers)) throw new Error('Invalid topic data');
    entryCache[topic.id] = data;
    entry = data;
    $('status').textContent = entry.complete ? '已载入快照中的主题匹配记录。' : '当前显示已核实主题的部分记录，后续数据同步将补充。';
    setControlsDisabled(false); years(); render();
    document.documentElement.setAttribute('data-gallery-state', 'ready');
  } catch (error) {
    if (version === selectionVersion) showLoadError(error.code === 'timeout' ? '加载超时，请检查网络后点击“重新加载”。' : '论文数据未能载入，请点击“重新加载”再试一次。');
  }
}
async function boot() {
  const version = ++bootVersion;
  ++selectionVersion;
  entry = null; catalog = null; clearLoadError(); setControlsDisabled(true);
  $('result-count').textContent = '正在读取主题名单…';
  document.documentElement.setAttribute('data-gallery-state', 'loading');
  try {
    const data = await requestJSON('topics.json');
    if (version !== bootVersion) return;
    if (!Array.isArray(data) || !data.length || data.some(t => !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(t.id) || !(t.query || '').trim())) throw new Error('Invalid topics');
    const all = {id:'all', name:'全部主题', nameEn:'All Topics', description:'四个主题的合并去重列表。'};
    topics = [all].concat(data); $('topic-count').textContent = data.length;
    current = topics.find(t => t.id === location.hash.slice(1)) || topics[0];
    topicHeading(); nav();
    requestJSON('categories.json').then(function(config) {
      if (config && Array.isArray(config.dimensions)) {
        categoryConfig = config;
        buildCategoryFilters();
        if (current && current.id !== 'all') $('cat-filters').hidden = false;
      }
    }, function() {});
    const index = await requestJSON('data/catalog-index.json');
    if (version !== bootVersion) return;
    if (!index || !index.topics || typeof index.topics !== 'object') throw new Error('Invalid catalog index');
    catalog = index;
    await select(current.id);
  } catch (error) {
    if (version === bootVersion) showLoadError(error.code === 'timeout' ? '加载超时，请检查网络后点击“重新加载”。' : '加载未完成，请点击“重新加载”。若仍失败，请刷新页面再试。');
  }
}

function years() {
  const selected = $('year').value;
  $('year').innerHTML = '<option value="">全部年份</option>' + [...new Set(entry.papers.map(p => p.year))].filter(Boolean).sort().reverse().map(y => `<option>${esc(y)}</option>`).join('');
  $('year').value = selected;
}
function filtered() {
  if (!entry) return [];
  const term = $('paper-search').value.toLowerCase();
  return entry.papers.filter(p => (!term || `${p.title} ${p.abstract} ${p.journal}`.toLowerCase().includes(term)) && (!$('year').value || p.year === $('year').value) && (!$('only-images').checked || p.figure) && (!$('only-abstracts').checked || ['摘要图','期刊目录图'].includes((p.figure || {}).kind)) && categoryMatch(p))
    .sort((a,b) => {
      if ($('sort').value === 'cited' && b.citations !== a.citations) return b.citations - a.citations;
      if (!publicationDate(a) || !publicationDate(b)) return Number(!publicationDate(a)) - Number(!publicationDate(b));
      const dates = dateSortKey(a).localeCompare(dateSortKey(b));
      return ($('sort').value === 'old' ? dates : -dates) || a.id.localeCompare(b.id);
    });
}
function render() {
  if (!entry) return;
  const papers = filtered();
  $('loaded').textContent = entry.papers.length;
  $('total').textContent = entry.total == null ? '—' : entry.total;
  $('figures').textContent = entry.papers.filter(p=>p.figure).length;
  $('result-count').textContent = `${papers.length} 篇当前可见 · 筛选仅作用于已载入论文`;
  $('updated').textContent = entry.updated ? '数据快照 ' + entry.updated.slice(0,10) : '实时检索';
  $('papers').innerHTML = papers.map(p => `<button class="card" data-id="${esc(p.id)}">${visual(p)}<div class="body"><div class="paper-date">${dateMarkup(p)}</div><div class="meta">${esc(p.journal || '期刊未提供')}</div><h3>${esc(p.title)}</h3><div class="authors">${esc(p.authors)}</div>${topicTags(p)}${categoryTags(p)}<div class="card-bottom"><span>${p.citations} 次引用 ${p.oa ? '· 开放获取' : ''}</span><span>阅读论文 ↗</span></div></div></button>`).join('') || '<div class="empty">没有符合条件的论文。可以调整筛选条件，或等待数据更新。</div>';
  $('papers').querySelectorAll('.card').forEach(b => b.onclick = () => detail(entry.papers.find(p=>p.id===b.dataset.id)));
  $('papers').querySelectorAll('img').forEach(img => img.onerror = () => { img.hidden = true; img.parentElement.querySelector('.image-fallback').hidden = false; img.parentElement.classList.add('no-image'); img.parentElement.querySelector('.tag').textContent = '原图暂不可用 · 文献封面'; });
}
function openDetail() {
  const dialog = $('detail');
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else { dialog.setAttribute('open', ''); dialog.classList.add('legacy-modal'); }
}
function closeDetail() {
  const dialog = $('detail');
  if (typeof dialog.close === 'function') dialog.close();
  else { dialog.removeAttribute('open'); dialog.classList.remove('legacy-modal'); }
}
function detail(p) {
  $('detail-content').innerHTML = `<p class="eyebrow">${esc(p.journal)}</p><h2>${esc(p.title)}</h2><div class="paper-date">${dateMarkup(p)}</div>${p.onlinePublicationDate && p.printPublicationDate ? `<p class="caption">期刊出版日期：<time datetime="${esc(p.printPublicationDate)}">${esc(p.printPublicationDate)}</time>${p.printPublicationDate.length < 10 ? '（来源未提供具体日）' : ''}</p>` : ''}<p class="caption authors">${esc(p.authors)}</p>${topicTags(p)}${categoryTags(p)}${p.figure ? `<img src="${esc(safeImageURL(p.figure.url))}" alt="${esc(p.figure.kind)}"><p class="caption">${esc(p.figure.kind)} · ${esc(p.figure.caption)}<br><a target="_blank" rel="noopener" href="${esc(safeURL(p.figure.source))}">图片来源 ↗</a>${esc(p.license || p.figure.license || "")}</p>` : ''}<h3>摘要</h3><p>${esc(p.abstract || '数据源未提供摘要，请访问原文。')}</p><a target="_blank" rel="noopener" href="${esc(safeURL(p.metadataURL || p.url))}">${esc(metadataLabel(p))} ↗</a>${p.doi ? `<a target="_blank" rel="noopener" href="https://doi.org/${encodeURIComponent(p.doi)}">出版社原文 ↗</a>` : ''}`;
  openDetail();
  const detailImage = $('detail-content').querySelector('img');
  if (detailImage) detailImage.onerror = () => { detailImage.hidden = true; detailImage.insertAdjacentHTML('afterend', cover(p)); };
  else $('detail-content').querySelector('.authors').insertAdjacentHTML('afterend', cover(p));
}
$('sources').onclick = async () => {
  try {
    if (!sourceReport) sourceReport = await requestJSON('data/source-report.json');
    $('detail-content').innerHTML='<h2>来源与图片覆盖</h2><p>按主题词收录：标题或摘要出现主题词的论文进入目录；Crossref 只补充 Europe PMC 尚未收录的近期论文。课题组配图和正文插图不等同于摘要图。</p>';
    $('detail-content').insertAdjacentHTML('beforeend', crossrefCoverage(sourceReport)+publisherCoverage(sourceReport)+automaticCoverage(sourceReport));
    openDetail();
  } catch { $('status').textContent='来源信息暂未载入，请稍后再试。'; }
};
$('topic-search').oninput = nav;
['paper-search','year','sort','only-images','only-abstracts'].forEach(id => $(id).addEventListener('input',render));
$('close').onclick = () => closeDetail();
$('detail').onclick = e => { if(e.target === $('detail')) closeDetail(); };
$('export').onclick = () => {
  if (!entry) return;
  const blob = new Blob([JSON.stringify({topic:current,query:entry.query,exported:new Date().toISOString(),papers:filtered()},null,2)],{type:'application/json'});
  const url = URL.createObjectURL(blob), a = document.createElement('a'); a.href = url; a.download = current.id+'.json'; a.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
};
$('retry-load').onclick = () => catalog && current ? select(current.id) : boot();
const startup = boot();
