/* 碧蓝档案 · 学生出场率查询 */
(() => {
  'use strict';

  const state = {
    data: null, q: '', sid: null, raidKey: null, onlyOne: false, lowUse: false, sortBy: null,
    server: false, counts: new Map(), studentIndex: new Map(),
  };

  const $ = (s) => document.querySelector(s);
  const el = (tag, cls, html) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (html != null) n.innerHTML = html;
    return n;
  };
  const I18N = window.BA_I18N || { students: {}, boss: {}, armor: {}, terrain: {} };
  const cnName = (s) => (s && I18N.students[String(s.id)]) || (s && s.name) || '';
  const armorCN = (a) => I18N.armor[a] || a || '';
  const terrainCN = (t) => I18N.terrain[t] || t || '';
  function bossCN(raid) {
    const label = String((raid && raid.label) || '');
    const suf = label.includes(': ') ? label.split(': ').slice(1).join(': ') : label;
    return I18N.boss[suf] || suf || label;
  }
  // 大决战的 S 编号显示成 G，和总力战区分开
  const seasonOf = (r) => (r && r.type === 'GA' && /^S\d+$/.test(r.season) ? 'G' + r.season.slice(1) : (r ? r.season : ''));
  const raidTitle = (raid) => `${raid.type === 'GA' ? '大决战' : '总力战'} ${seasonOf(raid)} ${bossCN(raid)}`;
  const BR_LABEL = { '1-20000名': '1-20000 名', '1-1000名': '1-1000 名', '1-100名': '1-100 名', 'Lunatic难度': 'Lunatic 难度' };
  const BR_SHORT = { '1-20000名': '1-20000', '1-1000名': '1-1000', '1-100名': '1-100', 'Lunatic难度': 'Lunatic' };
  const BR_ORDER = ['1-20000名', 'Lunatic难度', '1-1000名', '1-100名'];
  const BR_NOTE = { '1-20000名': '总分前 20000 名', '1-1000名': '前 1000 名', '1-100名': '前 100 名', 'Lunatic难度': '仅 Lunatic 通关' };
  const STAR_NAMES = ['未开专', 'S1', 'S2', 'S3', 'S4'];

  const fmtDate = (d) => { d = String(d); return d.length === 8 ? `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}` : d; };
  const pct = (v, digits = 2) => `${Number(v).toFixed(digits)}%`;

  /* 头像：一张雪碧图 + 索引，避免几百个小文件请求 */
  function avatarEl(id, cls, size) {
    const av = window.BA_AV;
    const n = av && av.idx ? av.idx[String(id)] : undefined;
    const d = document.createElement('div');
    d.className = cls + ' av';
    d.style.setProperty('--s', size + 'px');
    if (n === undefined) {
      d.classList.add('av-none');
      d.textContent = '?';
    } else {
      d.style.setProperty('--c', n % av.cols);
      d.style.setProperty('--r', Math.floor(n / av.cols));
    }
    return d;
  }

  function initAvatars() {
    const av = window.BA_AV;
    if (!av) return;
    document.documentElement.style.setProperty('--sprite', `url(${av.src})`);
    document.documentElement.style.setProperty('--cols', av.cols);
  }

  function avatarHtml(id, cls, size) {
    const av = window.BA_AV;
    const n = av && av.idx ? av.idx[String(id)] : undefined;
    if (n === undefined) {
      return `<div class="${cls} av av-none" style="--s:${size}px">?</div>`;
    }
    const c = n % av.cols, r = Math.floor(n / av.cols);
    return `<div class="${cls} av" style="--s:${size}px;--c:${c};--r:${r}"></div>`;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  /* ---------- data ---------- */
  function loadData(bust) {
    return new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = 'data.js?t=' + (bust ? Date.now() : (window.BA_BUILD || '1'));
      s.onload = () => (window.BA_DATA ? resolve(window.BA_DATA) : reject(new Error('data.js 内容异常')));
      s.onerror = () => reject(new Error('无法读取 data.js'));
      document.head.appendChild(s);
    });
  }

  function indexData() {
    state.studentIndex = new Map(state.data.students.map((s) => [s.id, s]));
    state.counts = new Map();
    state.avg = new Map();
    for (const s of state.data.students) {
      const list = state.data.stats[String(s.id)] || [];
      const vals = [];
      for (const e of list) {
        const b = e.br.find((x) => x.b === '1-20000名');
        if (b && b.u > 20) vals.push(b.u);
      }
      const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0;
      state.counts.set(s.id, list.length);
      state.avg.set(s.id, { n: vals.length, avg });
    }
    const rank = new Map(state.data.students.map((s, i) => [s.id, i]));
    state.order = state.data.students.slice().sort((a, b) => {
      const A = state.avg.get(a.id) || { avg: 0, n: 0 };
      const B = state.avg.get(b.id) || { avg: 0, n: 0 };
      if (B.avg !== A.avg) return B.avg - A.avg;
      if (B.n !== A.n) return B.n - A.n;
      return rank.get(a.id) - rank.get(b.id);
    });
  }

  /* ---------- header ---------- */
  function renderHeader(meta) {
    meta = meta || state.data.meta;
    $('#db-date').textContent = `数据更新至 ${fmtDate(meta.latestDate)}`;
    // 场次数：大决战同一期的多个护甲只计 1 次
    const all = Object.values(state.data.raids || {});
    const taN = all.filter((r) => r.type !== 'GA').length;
    const gaN = new Set(all.filter((r) => r.type === 'GA').map((r) => r.db)).size;
    const eff = all.length ? taN + gaN : meta.raidCount;
    const countEl = $('#db-count');
    countEl.textContent = `${meta.raidCount} 期 · ${eff} 个场次 · 生成于 ${meta.generatedAt}`;
    countEl.title = `总力战 ${taN} 场 + 大决战 ${gaN} 期（大决战每期 3 个护甲只计 1 次，原始共 ${meta.blockCount} 个护甲场次）`;
  }

  /* ---------- students ---------- */
  function renderStudents() {
    const box = $('#student-list');
    box.innerHTML = '';
    const q = state.q.trim().toLowerCase();
    const list = (state.order || state.data.students)
      .filter((s) => !q || s.name.toLowerCase().includes(q) || cnName(s).includes(q) || String(s.id).includes(q));
    $('#stu-total').textContent = `${list.length} / ${state.data.students.length}`;

    if (!list.length) {
      box.appendChild(el('div', 'hint', '没有匹配的学生'));
      return;
    }
    const frag = document.createDocumentFragment();
    let activeNode = null;
    for (const s of list) {
      const b = el('button', 'stu' + (s.id === state.sid ? ' active' : ''));
      b.dataset.id = s.id;
      const img = avatarEl(s.id, 'stu-av', 32);
      const nm = el('span', 'nm', cnName(s));
      const av = state.avg.get(s.id) || { n: 0, avg: 0 };
      const cnt = el('span', 'cnt' + (av.n ? '' : ' zero'), av.n ? av.avg.toFixed(2) + '%' : '—');
      cnt.title = av.n
        ? `${av.n} 个场次 1-20000 名出场率 > 20%，平均 ${av.avg.toFixed(2)}%`
        : '没有 1-20000 名出场率 > 20% 的场次';
      b.append(img, nm, cnt);
      b.addEventListener('click', () => selectStudent(s.id));
      frag.appendChild(b);
      if (s.id === state.sid) activeNode = b;
    }
    box.appendChild(frag);
    if (activeNode) activeNode.scrollIntoView({ block: 'nearest' });
  }

  /* ---------- raids ---------- */
  function visibleRaids(sid) {
    let list = state.data.stats[String(sid)] || [];
    if (!state.lowUse) list = list.filter((e) => e.br.some((b) => b.u > 20));
    if (state.onlyOne) {
      list = list.filter((e) => {
        const b = e.br.find((x) => x.b === '1-20000名');
        return b && b.u > 20;
      });
    }
    if (state.sortBy) {
      // 只改顺序，不筛行；计数仍按「该分段 > 20% 的期数」算
      list = list.slice().sort((x, y) => {
        const val = (e) => {
          const b = e.br.find((z) => z.b === state.sortBy);
          return b ? b.u : -1;
        };
        return val(y) - val(x);
      });
    }
    return list;
  }

  function bestOf(entry) {
    return entry.br.reduce((a, b) => (b.u > a.u ? b : a), entry.br[0]);
  }

  function renderRaids() {
    const box = $('#raid-list');
    box.innerHTML = '';
    const label = $('#raid-label');
    if (!state.sid) {
      label.textContent = '登场场次';
      box.appendChild(el('div', 'hint', '选一名学生后，这里会列出他的场次'));
      return;
    }
    const list = visibleRaids(state.sid);
    // 计数按「期」去重：同一期大决战的多个护甲只算 1 次
    const periodCount = (arr) => new Set(arr.map((e) => (state.data.raids[e.k] || {}).db || e.k)).size;
    let counted = list;
    if (state.sortBy) {
      const qual = list.filter((e) => {
        const b = e.br.find((x) => x.b === state.sortBy);
        return b && b.u > 20;
      });
      if (qual.length) counted = qual;
    }
    label.textContent = `登场场次 · ${periodCount(counted)}`;
    label.title = '同一期大决战的不同护甲只计 1 期' + (state.sortBy ? '；已按当前排序分段的 > 20% 统计' : '');
    if (!list.length) {
      box.appendChild(el('div', 'hint', state.onlyOne
        ? '该学生没有「1-20000 名 > 20%」的场次<br>（关掉「仅看一档」可查看其他分段达标的场次）'
        : '该学生没有任一分段 > 20% 的场次<br>（点「顶分低使用率展示」可查看百名内零星使用的场次）'));
      return;
    }
    const frag = document.createDocumentFragment();
    // 以当前口径（默认 1-20000 名）找「最高使用率」和「最高分段内自出率」
    const keyB = state.sortBy || '1-20000名';
    const pool = list.map((e) => e.br.find((x) => x.b === keyB)).filter(Boolean);
    const maxU = pool.length ? Math.max(...pool.map((b) => b.u)) : -1;
    const maxO = pool.length ? Math.max(...pool.map((b) => b.o)) : -1;
    for (const e of list) {
      const raid = state.data.raids[e.k];
      const b20 = e.br.find((x) => x.b === '1-20000名');
      const vb = e.br.find((x) => x.b === keyB);
      const best = bestOf(e);
      const hit = vb && vb.u > 20;
      const isMaxU = !!vb && maxU > 0 && vb.u === maxU;
      const isMaxO = !!vb && maxO > 0 && vb.o === maxO;
      const b = el('button', 'raid' + (e.k === state.raidKey ? ' active' : '') + (isMaxU || isMaxO ? ' best' : ''));
      b.dataset.k = e.k;

      const tag = el('span', 'tag' + (raid.type === 'GA' ? ' ga' : ''), raid.type === 'GA' ? '大决战' : '总力战');
      const main = el('span', 'raid-main');
      const armor = raid.armor ? `<span style="color:#a4611c">${armorCN(raid.armor)}</span> · ` : '';
      main.innerHTML = `<span class="raid-title"><b>${seasonOf(raid)}</b> ${escapeHtml(bossCN(raid))}</span>
        <span class="raid-sub">${armor}${escapeHtml(terrainCN(raid.terrain))} · ${fmtDate(raid.date)}</span>`;
      const val = el('span', 'raid-val' + (hit ? '' : ' low'));
      if (state.sortBy && vb) {
        val.innerHTML = `<em>${BR_SHORT[keyB] || ''}</em>${pct(vb.u, 2)}`;
        val.title = `${BR_LABEL[keyB]} 使用率`;
      } else if (b20 && b20.u > 0) {
        val.textContent = pct(b20.u, 2);
      } else {
        val.textContent = `${BR_LABEL[best.b]} ${pct(best.u, 2)}`;
        val.title = `1-20000 名未达 20%，这是最高分段（${BR_LABEL[best.b]}）的表现`;
      }
      const right = el('span', 'raid-right');
      right.append(val);
      if (isMaxU || isMaxO) {
        const chips = el('span', 'best-chips');
        if (isMaxU) chips.append(el('i', 'best-chip', '最高使用率'));
        if (isMaxO) chips.append(el('i', 'best-chip own', '最高自出率'));
        right.append(chips);
      }
      b.append(tag, main, right);
      b.addEventListener('click', () => selectRaid(e.k));
      frag.appendChild(b);
    }
    box.appendChild(frag);
  }

  /* ---------- detail ---------- */
  function selectStudent(sid) {
    state.sid = sid;
    const list = visibleRaids(sid);
    state.raidKey = list.length ? list[0].k : null;
    document.querySelectorAll('.stu').forEach((n) => n.classList.toggle('active', Number(n.dataset.id) === sid));
    renderRaids();
    renderDetail();
    try {
      localStorage.setItem('ba-sid', String(sid));
      if (state.raidKey) localStorage.setItem('ba-raid', state.raidKey);
    } catch (e) { /* ignore */ }
  }

  function selectRaid(k) {
    state.raidKey = k;
    document.querySelectorAll('.raid').forEach((n) => n.classList.toggle('active', n.dataset.k === k));
    renderDetail();
    try { localStorage.setItem('ba-raid', k); } catch (e) { /* ignore */ }
  }

  function nameOf(sid) {
    const s = state.studentIndex.get(Number(sid));
    return s ? cnName(s) : '#' + sid;
  }

  function teamsHtml(teams, meId) {
    if (!teams || !teams.length) return '<div class="ref-none">无</div>';
    const seen = {};
    return teams.map((item, i) => {
      const armor = Array.isArray(item) && item.length === 2 && Array.isArray(item[1]) ? item[0] : '';
      const sids = Array.isArray(item) && item.length === 2 && Array.isArray(item[1]) ? item[1] : item;
      let label;
      if (armor) {
        seen[armor] = (seen[armor] || 0) + 1;
        label = (I18N.armor[armor] || armor) + (seen[armor] > 1 ? ['①', '②', '③'][seen[armor] - 1] || '' : '');
      } else {
        label = `队伍 ${i + 1}`;
      }
      return `<div class="team">
        <span class="tlabel">${label}</span>
        <div class="trow">${sids.map((x) => `<span class="tav-wrap${Number(x) === Number(meId) ? ' me' : ''}" title="${escapeHtml(nameOf(x))}">${avatarHtml(x, 'tav', 44)}</span>`).join('')}</div>
      </div>`;
    }).join('');
  }

  function renderDetail() {
    const box = $('#detail');
    const sid = state.sid;
    const entry = sid && state.raidKey && (state.data.stats[String(sid)] || []).find((e) => e.k === state.raidKey);
    if (!sid || !entry) {
      if (!sid && box.querySelector('.empty-state')) return;
      const stu = sid ? (state.studentIndex.get(Number(sid)) || { name: '#' + sid, id: sid }) : null;
      if (stu) {
        box.innerHTML = `<div class="empty-state">
          ${avatarHtml(stu.id, 'big-avatar', 84).replace('style="', 'style="margin:0 auto 18px;display:block;')}
          <h2>${escapeHtml(cnName(stu))} 没有达标场次</h2>
          <p>在全部 ${state.data.meta.raidCount} 期统计中，这名学生没有任一分段的出场率超过 20%。</p>
        </div>`;
        return;
      }
      box.innerHTML = `<div class="empty-state">
        <div class="empty-art"><div class="ring"></div><div class="dot"></div></div>
        <h2>从左侧选一名学生</h2>
        <p>选中学生后，会列出该学生在 <b>1-20000 名</b> 出场率超过 20% 的全部总力战 / 大决战（大决战按单护甲拆开）。<br>再点任意一场，右侧显示该场次四个分段的使用率、自出占比与开专分布。</p>
      </div>`;
      return;
    }

    const stu = state.studentIndex.get(Number(sid)) || { name: '#' + sid, id: sid };
    const raid = state.data.raids[entry.k];
    // 展示顺序固定：1-20000 → Lunatic → 1-1000 → 1-100
    const brs = entry.br.slice().sort((a, b) => BR_ORDER.indexOf(a.b) - BR_ORDER.indexOf(b.b));
    const b20 = brs.find((x) => x.b === '1-20000名');
    const maxU = Math.max(100, ...brs.map((b) => b.u));
    const chips = [
      `<span class="chip">${raid.type === 'GA' ? '大决战' : '总力战'} ${escapeHtml(seasonOf(raid))}</span>`,
      raid.armor ? `<span class="chip">${escapeHtml(armorCN(raid.armor))}</span>` : '',
      `<span class="chip">${escapeHtml(terrainCN(raid.terrain))}</span>`,
      `<span class="chip">${fmtDate(raid.date)}</span>`,
      b20 ? `<span class="chip hl">1-20000 名 ${pct(b20.u, 2)}</span>` : '',
    ].filter(Boolean).join('');

    let cards = '';
    brs.forEach((b, i) => {
      const zero = !b.n;
      const ownShare = (b.p != null) ? b.p : null;
      const bar = zero ? '' : b.s.map((v, j) => (v > 0 ? `<i class="p${j}" style="width:${v}%" title="${STAR_NAMES[j]} ${v}%"></i>` : '')).join('');
      const legend = STAR_NAMES.map((n, j) => `<div><em>${n}</em><span>${zero ? '—' : (b.s[j] ? b.s[j].toFixed(2) + '%' : '0.00%')}</span></div>`).join('');
      const foot = zero ? '该分段没有出场记录'
        : (b.no != null
          ? `自出 ${b.no.toLocaleString()} · 借取 ${b.ns.toLocaleString()} / ${b.d.toLocaleString()} 名有队伍记录者`
            + (b.dn && b.dn > b.d ? `（分段共 ${b.dn.toLocaleString()} 人）` : '')
          : `使用玩家 ${b.n.toLocaleString()} / ${b.d.toLocaleString()}`);
      cards += `<article class="card a${i}">
        <div class="card-head">
          <span class="br-name">${BR_LABEL[b.b] || b.b}</span>
          <span class="br-note">${BR_NOTE[b.b] || ''}</span>
        </div>
        <div class="kpis">
          <div class="kpi"><b>${zero ? '—' : pct(b.u)}</b><small>总使用率</small></div>
          <div class="kpi"><b>${zero || ownShare == null ? '—' : pct(ownShare, 2)}</b><small>自出占比</small></div>
          <div class="kpi wide">
            <small>分段内自出率</small>
            <b>${zero ? '—' : pct(b.o, 2)}</b>
          </div>
        </div>
        <div class="star-title"><span>开专情况</span><span>${zero ? '无样本' : '合计 ' + b.s.reduce((s2, v) => s2 + (v || 0), 0).toFixed(2) + '%'}</span></div>
        <div class="bar">${bar || '<i style="width:100%;background:#eef2f7"></i>'}</div>
        <div class="legend">${legend}</div>
        <div class="card-foot"><span>${foot}</span></div>
      </article>`;
    });

    const refs = entry.e || {};
    const ra = refs.a, rw = refs.w;

    // 选中排序口径时，统计该学生「该分段 > 20%」的场次平均出场率
    let statHtml = '';
    if (state.sortBy) {
      const list = visibleRaids(state.sid);
      // 计数按「期」去重（同一期大决战的多个护甲算 1 期），平均值仍按全部达标护甲场次算
      const periods = new Set();
      const vals = [];
      for (const e of list) {
        const b = e.br.find((x) => x.b === state.sortBy);
        if (!b || !(b.u > 20)) continue;
        periods.add((state.data.raids[e.k] || {}).db || e.k);
        vals.push(b.u);
      }
      if (vals.length) {
        const avg = vals.reduce((s2, v) => s2 + v, 0) / vals.length;
        const name = state.sortBy === 'Lunatic难度' ? 'Lunatic' : BR_LABEL[state.sortBy];
        const tip = vals.length > periods.size
          ? `${vals.length} 个护甲场次达标，同一期大决战的多个护甲合并为 1 期；平均值仍按这 ${vals.length} 个场次计算`
          : '每期 1 个场次';
        statHtml = `<div class="dh-stat" title="${tip}"><small>${name} · ${periods.size} 期 &gt; 20%</small><b>${pct(avg, 2)}</b></div>`;
      }
    }

    box.innerHTML = `<div class="detail-body">
      <div class="detail-head">
        ${avatarHtml(stu.id, 'big-avatar', 62)}
        <div class="dh-text">
          <div class="dh-name"><h2>${escapeHtml(cnName(stu))}</h2><small>#${stu.id}</small></div>
          <div class="dh-raid">${raid.type === 'GA' ? '大决战' : '总力战'} <b>${escapeHtml(bossCN(raid))}</b> · ${escapeHtml(terrainCN(raid.terrain))} · ${fmtDate(raid.date)}</div>
          <div class="chips">${chips}</div>
        </div>
        ${statHtml}
      </div>
      <div class="cards">${cards}</div>

      <div class="refs">
        <div class="ref-card">
          <div class="ref-head"><span>只借不用 · 最高排名</span><span class="ref-rank">${ra ? '#' + ra.r.toLocaleString() : '无'}</span></div>
          ${ra ? teamsHtml(ra.t, sid) : '<div class="ref-none">无</div>'}
        </div>
        <div class="ref-card">
          <div class="ref-head"><span>不带 ${escapeHtml(cnName(stu))} · 最高排名</span><span class="ref-rank">${rw ? '#' + rw.r.toLocaleString() : '无'}</span></div>
          ${rw ? teamsHtml(rw.t, -1) : '<div class="ref-none">无</div>'}
        </div>
      </div>

      <div class="compare">
        <div class="compare-head">分段出场率对比（同一场次内）</div>
        ${brs.map((b, i) => `<div class="crow">
          <span class="cl">${BR_LABEL[b.b] || b.b}</span>
          <div class="ct"><i class="g${i}" style="width:${Math.max(0, Math.min(100, b.u / maxU * 100))}%"></i></div>
          <span class="cv">${b.n ? b.u.toFixed(2) + '%' : '—'}</span>
        </div>`).join('')}
      </div>
      <div class="detail-note">
        总使用率 =（自出人次 + 借取人次）÷ 该分段「有队伍记录」的玩家数（没抓到队伍的人不计入分母）。同一名玩家既自出过、又借过这名学生会被算两次，所以可以超过 100%。
        自出占比 = 自出人数 ÷ 使用该学生的总人数（去重），即"用她的人里有多少是自己出的"；分段内自出率 = 自出人次 ÷ 同一分母。
        大决战三个护甲彼此完全独立。1-20000 名这一档取的是「三甲总分前 20000 名」的玩家、再看其中各甲的队伍；1-1000 / 1-100 仍然是「该护甲自己的前 1000 / 100 名」。
        未开专 = 3★ / 4★ / 5★ 未解锁专武；S1~S4 = 5★ 且专武等级 1~4。数据：Plana Stats。
      </div>
    </div>`;
  }

  /* ---------- refresh ---------- */
  let toastTimer = null;
  function toast(html, ms = 5200) {
    const t = $('#toast');
    t.innerHTML = html;
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), ms);
  }

  async function probeServer() {
    try {
      const r = await fetch('api/status', { cache: 'no-store' });
      if (!r.ok) return false;
      const j = await r.json();
      state.server = !!(j && j.ok);
      if (state.server && j.meta) renderHeader(j.meta);
      if (state.server && j.upstream && j.upstream.newCount > 0) {
        toast(`上游有 <b>${j.upstream.newCount}</b> 期新数据，点「刷新」即可同步。`, 8000);
      }
      return state.server;
    } catch (e) { return false; }
  }

  async function refresh() {
    const btn = $('#refresh-btn');
    btn.classList.add('busy');
    toast('正在核对最新数据…', 60000);
    try {
      if (!state.server) await probeServer();
      if (state.server) {
        const r = await fetch('api/refresh', { cache: 'no-store' });
        if (!r.ok) throw new Error('HTTP ' + r.status);
        const j = await r.json();
        if (j.added && j.added.length) {
          const names = j.added.map((a) => `${a.season || ''} ${a.label || a.db}`).join('、');
          state.data = await loadData(true);
          indexData();
          renderHeader(j.meta);
          renderStudents();
          renderRaids();
          renderDetail();
          toast(`<span class="ok">✓ 已同步 ${j.added.length} 期新数据</span><br>${escapeHtml(names)}`, 8000);
        } else {
          renderHeader(j.meta);
          toast(`<span class="ok">✓ 已是最新</span>　已比对上游 ${j.checks} 期，没有新数据。<br>数据更新至 <b>${fmtDate(j.meta.latestDate)}</b>（生成于 ${j.meta.generatedAt}）`);
        }
      } else {
        // 静态托管 / 直接打开文件：重新拉一次最新的 data.js
        const before = state.data.meta.generatedAt;
        state.data = await loadData(true);
        indexData();
        renderHeader();
        renderStudents();
        renderRaids();
        renderDetail();
        const after = state.data.meta.generatedAt;
        const hosted = location.protocol === 'http:' || location.protocol === 'https:';
        if (after !== before) {
          toast(`<span class="ok">✓ 已载入新数据</span>　生成于 ${after}（更新至 ${fmtDate(state.data.meta.latestDate)}）`);
        } else if (hosted) {
          toast(`<span class="ok">✓ 已是最新</span>　站点数据更新至 <b>${fmtDate(state.data.meta.latestDate)}</b>（生成于 ${after}）。<br>本站数据由自动任务定时从 Plana Stats 同步。`);
        } else {
          toast(`数据更新至 <b>${fmtDate(state.data.meta.latestDate)}</b>（生成于 ${after}）。<br><span class="warn">当前是本地文件模式，浏览器不允许直接联网核对；想自动更新请双击「启动.bat」。</span>`, 6500);
        }
      }
    } catch (e) {
      toast(`<span class="warn">刷新失败：${escapeHtml(e.message)}</span>`, 5000);
    } finally {
      btn.classList.remove('busy');
    }
  }

  /* ---------- boot ---------- */
  async function boot() {
    try {
      state.data = await loadData(false);
    } catch (e) {
      $('#db-date').textContent = '数据载入失败';
      $('#db-count').textContent = e.message;
      return;
    }
    indexData();
    initAvatars();
    renderHeader();
    renderStudents();
    renderRaids();

    let sid = null, key = null;
    try {
      sid = Number(localStorage.getItem('ba-sid')) || null;
      key = localStorage.getItem('ba-raid');
    } catch (e) { /* ignore */ }
    if (sid && state.studentIndex.has(sid)) {
      state.sid = sid;
      state.raidKey = key;
      const list = visibleRaids(sid);
      if (!list.some((e) => e.k === key)) state.raidKey = list.length ? list[0].k : null;
      document.querySelectorAll('.stu').forEach((n) => n.classList.toggle('active', Number(n.dataset.id) === sid));
      renderRaids();
      renderDetail();
      const act = document.querySelector('.stu.active');
      if (act) act.scrollIntoView({ block: 'nearest' });
    }

    $('#search').addEventListener('input', (ev) => {
      state.q = ev.target.value;
      $('#search-clear').hidden = !state.q;
      renderStudents();
    });
    $('#search-clear').addEventListener('click', () => {
      $('#search').value = '';
      state.q = '';
      $('#search-clear').hidden = true;
      renderStudents();
      $('#search').focus();
    });
    $('#only-one').addEventListener('change', (ev) => {
      state.onlyOne = ev.target.checked;
      renderRaids();
      renderDetail();
    });
    $('#low-use').addEventListener('click', () => {
      state.lowUse = !state.lowUse;
      $('#low-use').classList.toggle('on', state.lowUse);
      renderRaids();
      renderDetail();
    });
    document.querySelectorAll('.sort-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const key = btn.dataset.sort;
        state.sortBy = (state.sortBy === key) ? null : key;
        document.querySelectorAll('.sort-btn').forEach((b2) => b2.classList.toggle('on', b2.dataset.sort === state.sortBy));
        renderRaids();
        renderDetail();
      });
    });
    $('#refresh-btn').addEventListener('click', refresh);
    document.addEventListener('keydown', (e) => {
      if (e.key === '/' && document.activeElement !== $('#search')) {
        e.preventDefault();
        $('#search').focus();
      }
    });
    probeServer();
  }

  document.addEventListener('DOMContentLoaded', boot);
})();

