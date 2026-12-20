(function () {
  'use strict';

  var APP = window.NAMVIBE_APP || {};

  var header     = document.getElementById('siteHeader');
  var navBar     = document.getElementById('navBar');
  var hamburger  = document.getElementById('hamburgerBtn');
  var drawer     = document.getElementById('mobileDrawer');
  var overlay    = document.getElementById('drawerOverlay');
  var drawerClose= document.getElementById('drawerClose');
  var drawerLinks= document.getElementById('drawerLinks');
  var avatarBtn  = document.getElementById('navAvatarBtn');
  var avatarDrop = document.getElementById('avatarDropdown');
  var toastBox   = document.getElementById('toastContainer');
  var searchBtn  = document.getElementById('searchBtn');
  var searchOverlay = document.getElementById('searchOverlay');
  var searchInput  = document.getElementById('searchInput');
  var searchClose  = document.getElementById('searchClose');
  var notifBtn   = document.getElementById('notifBtn');
  var notifPanel = document.getElementById('notifPanel');
  var notifClose = document.getElementById('notifClose');
  var notifMarkAllRead = document.getElementById('notifMarkAllRead');
  var themeToggle = document.getElementById('themeToggleDropdown');
  var swipeStack = document.getElementById('swipeStack');

  var lastScrollY = 0;
  var ticking = false;
  var focusTrapEl = null;
  var focusableEls = [];
  var swipeIndex = 0;

  // -------------------------------------------------------
  // Toast
  // -------------------------------------------------------
  function showToast(msg, type) {
    if (!toastBox || !msg) return;
    var el = document.createElement('div');
    el.className = 'toast toast-' + (type || 'info');
    el.textContent = msg;
    el.setAttribute('role', 'alert');
    toastBox.appendChild(el);
    setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 4200);
  }

  function initFlash() {
    if (window.__FLASH__ && Array.isArray(window.__FLASH__)) {
      window.__FLASH__.forEach(function (pair) { showToast(pair[1], pair[0]); });
    }
  }

  // -------------------------------------------------------
  // Dark mode
  // -------------------------------------------------------
  function initTheme() {
    var saved = localStorage.getItem('namvibe-theme');
    if (saved === 'dark') {
      document.documentElement.setAttribute('data-theme', 'dark');
    } else if (saved === 'light') {
      document.documentElement.removeAttribute('data-theme');
    } else if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {
      document.documentElement.setAttribute('data-theme', 'dark');
    }
  }

  function toggleTheme() {
    var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    if (isDark) {
      document.documentElement.removeAttribute('data-theme');
      localStorage.setItem('namvibe-theme', 'light');
    } else {
      document.documentElement.setAttribute('data-theme', 'dark');
      localStorage.setItem('namvibe-theme', 'dark');
    }
  }

  // -------------------------------------------------------
  // Scroll: condense nav
  // -------------------------------------------------------
  function onScroll() {
    lastScrollY = window.scrollY;
    if (!ticking) {
      requestAnimationFrame(function () {
        if (lastScrollY > 40) {
          document.body.classList.add('nav-scrolled');
        } else {
          document.body.classList.remove('nav-scrolled');
        }
        ticking = false;
      });
      ticking = true;
    }
  }

  // -------------------------------------------------------
  // Drawer
  // -------------------------------------------------------
  function openDrawer() {
    if (!drawer || !overlay) return;
    drawer.classList.add('open');
    drawer.inert = false;
    drawer.setAttribute('aria-hidden', 'false');
    overlay.classList.add('visible');
    overlay.setAttribute('aria-hidden', 'false');
    hamburger.setAttribute('aria-expanded', 'true');
    hamburger.setAttribute('aria-label', 'Close menu');
    document.body.classList.add('drawer-open');
    trapFocus(drawer);
    var first = getFocusable(drawer)[0];
    if (first) first.focus();
  }

  function closeDrawer() {
    if (!drawer || !overlay) return;
    drawer.classList.remove('open');
    drawer.inert = true;
    drawer.setAttribute('aria-hidden', 'true');
    overlay.classList.remove('visible');
    overlay.setAttribute('aria-hidden', 'true');
    hamburger.setAttribute('aria-expanded', 'false');
    hamburger.setAttribute('aria-label', 'Open menu');
    document.body.classList.remove('drawer-open');
    releaseFocus();
    hamburger.focus();
  }

  function toggleDrawer() {
    if (drawer && drawer.classList.contains('open')) closeDrawer();
    else openDrawer();
  }

  // -------------------------------------------------------
  // Focus trap
  // -------------------------------------------------------
  function getFocusable(container) {
    return Array.prototype.slice.call(container.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'));
  }

  function trapFocus(el) {
    focusTrapEl = el;
    focusableEls = getFocusable(el);
    document.addEventListener('keydown', handleTrapKeydown);
  }

  function releaseFocus() {
    focusTrapEl = null;
    focusableEls = [];
    document.removeEventListener('keydown', handleTrapKeydown);
  }

  function handleTrapKeydown(e) {
    if (e.key === 'Escape' || e.keyCode === 27) { e.preventDefault(); closeDrawer(); return; }
    if (e.key !== 'Tab' || !focusTrapEl) return;
    var first = focusableEls[0], last = focusableEls[focusableEls.length - 1];
    if (!first || !last) return;
    if (e.shiftKey) { if (document.activeElement === first) { e.preventDefault(); last.focus(); } }
    else { if (document.activeElement === last) { e.preventDefault(); first.focus(); } }
  }

  // -------------------------------------------------------
  // Avatar dropdown
  // -------------------------------------------------------
  function toggleAvatar() {
    if (!avatarDrop) return;
    var isOpen = avatarDrop.classList.contains('open');
    avatarDrop.classList.toggle('open');
    if (avatarBtn) avatarBtn.setAttribute('aria-expanded', !isOpen ? 'true' : 'false');
  }

  function closeAvatar() {
    if (avatarDrop) { avatarDrop.classList.remove('open'); if (avatarBtn) avatarBtn.setAttribute('aria-expanded', 'false'); }
  }

  // -------------------------------------------------------
  // Search overlay
  // -------------------------------------------------------
  function openSearch() {
    if (!searchOverlay) {
      var memberSearch = document.querySelector('[data-friend-search] input');
      if (memberSearch) {
        if (drawer && drawer.contains(memberSearch) && !drawer.classList.contains('open')) toggleDrawer();
        memberSearch.scrollIntoView({block:'center', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
        memberSearch.focus({preventScroll:true});
      } else {
        window.location.assign('/feed');
      }
      return;
    }
    searchOverlay.classList.add('visible');
    searchOverlay.setAttribute('aria-hidden', 'false');
    if (searchInput) searchInput.focus();
  }

  function closeSearch() {
    if (!searchOverlay) return;
    searchOverlay.classList.remove('visible');
    searchOverlay.setAttribute('aria-hidden', 'true');
    if (searchInput) searchInput.value = '';
  }

  // -------------------------------------------------------
  // CSRF
  // -------------------------------------------------------
  function getCSRF() {
    if (window.NAMVIBE_APP && window.NAMVIBE_APP.CSRF_TOKEN) return window.NAMVIBE_APP.CSRF_TOKEN;
    var m = document.querySelector('meta[name="csrf-token"]');
    if (m) return m.getAttribute('content');
    var inp = document.querySelector('input[name="_csrf_token"]');
    if (inp) return inp.value;
    return '';
  }

  // -------------------------------------------------------
  // Member actions (like / pass / super-like)
  // -------------------------------------------------------
  function memberAction(action, targetId, done) {
    if (!targetId) { if (done) done(); return; }
    var csrf = getCSRF();
    var endpoint = '/matches/action/' + (action === 'pass' ? 'pass' : 'like');
    fetch(endpoint, {
      method: 'POST',
      headers: {
        'X-CSRF-Token': csrf,
        'Content-Type': 'application/x-www-form-urlencoded',
        'Accept': 'application/json'
      },
      body: new URLSearchParams({ target_id: targetId })
    })
      .then(function (r) { return r.json().then(function (j) { return { status: r.status, body: j }; }); })
      .then(function (res) {
        if (res.body && res.body.match_created) {
          showToast('It\u2019s a match! 💘', 'success');
        } else if (action === 'super') {
          showToast('Super Like sent!', 'success');
        } else if (action === 'like') {
          showToast('Liked!', 'success');
        } else {
          showToast('Passed', 'info');
        }
        if (done) done();
      })
      .catch(function () {
        showToast('Action failed. Please try again.', 'error');
        if (done) done();
      });
  }

  function initMemberActions() {
    document.querySelectorAll('.member-action').forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (btn.disabled) return;
        btn.disabled = true;
        var action = btn.getAttribute('data-action') || 'like';
        var target = btn.getAttribute('data-target-id');
        memberAction(action, target, function () { btn.disabled = false; });
      });
    });
  }

  const activityList = document.getElementById('notifListBody');
  const activityStatus = document.getElementById('activityStatus');
  const older = document.getElementById('activityMore');
  const noticeSearch = document.getElementById('nvNoticeSearch');
  const filters = document.getElementById('activityFilters');
  let activityRequest = 0, activityFilter = 'all', activityRows = [], searchDelay;
  let lastCount, lastId, lastSnapshot = '', pendingActivity = false;
  function setCount(count) {
    const badge = document.getElementById('notifBadge');
    if (!badge) return;
    lastCount = count;
    badge.textContent = count > 99 ? '99+' : String(count);
    badge.style.display = count ? '' : 'none';
    notifBtn.setAttribute('aria-label', count ? 'Notifications (' + count + ' unread)' : 'Notifications');
    notifMarkAllRead.disabled = !count;
    const label = document.getElementById('nvUnread');
    if (label) label.textContent = count ? count+' unread' : '';
  }
  function resetNotices() {
    clearTimeout(searchDelay);
    activityRequest++;
    activityRows = [];
    lastSnapshot = '';
    older.hidden = true;
    activityList.replaceChildren();
    activityStatus.textContent = 'Looking for notifications…';
  }
  if (notifPanel) {
    noticeSearch?.addEventListener('input', () => {
      resetNotices();
      searchDelay = setTimeout(() => fetchNotifs(), 280);
    });
    filters?.addEventListener('click', e => {
      const button = e.target.closest('[data-activity-filter]');
      if (!button) return;
      activityFilter = button.dataset.activityFilter;
      filters.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed', String(b===button)));
      resetNotices();
      fetchNotifs();
    });
    window.addEventListener('namvibe:activity-count', ({detail}) => {
      if (pendingActivity) return;
      const changed = detail.unread !== lastCount || detail.latest !== lastId;
      lastId = detail.latest;
      setCount(detail.unread);
      if (changed && notifPanel.open) fetchNotifs(false,true);
    });
    older.onclick = () => fetchNotifs(true);
    notifPanel.addEventListener('click', e => {
      if (!e.target.closest('.activity-menu')) activityList.querySelectorAll('.activity-menu[open]').forEach(m=>m.open=false);
      if (e.target !== notifPanel) return;
      const box = notifPanel.getBoundingClientRect();
      if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) closeNotifs();
    });
  }

  async function fetchNotifs(append=false, live=false) {
    const request = ++activityRequest;
    const params = new URLSearchParams({limit:30,category:activityFilter});
    const term = noticeSearch?.value.trim();
    if (term) params.set('q',term);
    if (append && activityRows.length) params.set('before',activityRows.at(-1).id);
    older.disabled = true;
    try {
      const response = await fetch('/api/notifications?' + params, {cache:'no-store'});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (request !== activityRequest) return;
      setCount(data.unread);
      let rows = data.notifications;
      let hasMore = data.has_more;
      if (append) rows = activityRows.concat(rows);
      if (live && activityRows.length > 30 && data.has_more) {
        const boundary = activityRows.findIndex(n=>n.id===rows.at(-1).id);
        if (boundary>=0) {
          rows = rows.concat(activityRows.slice(boundary+1));
          hasMore = !older.hidden;
        }
      }
      older.hidden = !hasMore;
      activityRows = [...new Map(rows.map(n=>[n.id,n])).values()];
      const snapshot = JSON.stringify(activityRows);
      if (snapshot !== lastSnapshot) renderNotifs(activityRows);
      lastSnapshot = snapshot;
      activityStatus.textContent = activityRows.length ? '' : term ? 'No matching notifications.' :
        activityFilter==='unread' ? 'You’re all caught up.' : 'No notifications here yet.';
    } catch {
      if (request !== activityRequest) return;
      activityStatus.textContent = 'Couldn’t load notifications. ';
      const retry = document.createElement('button');
      retry.textContent = 'Try again';
      retry.onclick = () => fetchNotifs(append);
      activityStatus.append(retry);
    } finally { if (request === activityRequest) older.disabled = false; }
  }

  function renderNotifs(rows) {
    activityList.replaceChildren();
    const today = new Date(), yesterday = new Date();
    yesterday.setDate(today.getDate() - 1);
    let group;
    for (const n of rows) {
      const date = new Date(n.created_at).toDateString();
      const label = date === today.toDateString() ? 'Today' : date === yesterday.toDateString() ? 'Yesterday' : 'Earlier';
      if (label !== group) {
        const heading = document.createElement('h3');
        heading.textContent = group = label;
        activityList.append(heading);
      }
      const item = document.createElement('article');
      item.dataset.noticeId = n.id;
      item.className = 'activity-row' + (n.is_read ? '' : ' is-new');
      const kind = /call/.test(n.type) ? 'call' : /message|comment|reply|mention/.test(n.type) ? 'message' : /like|reaction|match/.test(n.type) ? 'like' : /friend|follow/.test(n.type) ? 'follow' : n.type;
      const icon = document.createElement('span');
      icon.className = 'activity-icon';
      icon.dataset.kind = kind === 'call' && n.type === 'missed_call' ? 'missed-call' : kind;
      icon.setAttribute('aria-hidden','true');
      icon.innerHTML = kind === 'call' && n.call_type === 'video' ? '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="2" y="6" width="14" height="12" rx="2"/><path d="m16 10 6-4v12l-6-4"/></svg>' : kind === 'call' ? '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8"><path d="m5 3 3-1 3 5-2 2a14 14 0 0 0 6 6l2-2 5 3-1 3c-.4 2-2 3-4 2C10 19 5 14 3 7c-.5-2 0-3 2-4Z"/></svg>' : notifIcon(kind);
      const identity = document.createElement('span');
      identity.className = 'activity-identity';
      const name = n.actor_first_name || n.actor_username || '';
      if (name) {
        const initial = document.createElement('span');
        initial.className = 'activity-initial';
        initial.textContent = Array.from(name.trim())[0]?.toUpperCase() || 'N';
        identity.append(initial);
      }
      identity.append(icon);
      item.append(identity);
      const body = document.createElement('div');
      body.className = 'activity-copy';
      const link = safeNotificationLink(n.type === 'friend_request' ? '/profile/connections?tab=requests' : n.link_url, n.actor_username);
      const title = document.createElement(link ? 'a' : 'strong');
      title.textContent = n.type === 'message' && name ? name + ' · New message' :
        kind === 'call' && name ? name + ' · ' + n.title : n.title;
      if (link) {
        title.href = link;
        title.onclick = () => { if (!n.is_read) mutateActivity(n.id + '/read', 'POST', true); };
      }
      body.append(title);
      if (kind !== "call" && n.message && n.message !== n.title) {
        const preview = document.createElement('p');
        preview.textContent = n.message;
        body.append(preview);
      }
      const meta = document.createElement('small');
      const stamp = document.createElement('time');
      stamp.dateTime = n.created_at;
      stamp.title = new Date(n.created_at).toLocaleString();
      stamp.textContent = timeAgo(n.created_at);
      meta.append(stamp);
      body.append(meta);
      item.append(body);
      const menu = document.createElement('details');
      menu.className = 'activity-menu';
      const summary = document.createElement('summary');
      summary.textContent = '⋯';
      summary.setAttribute('aria-label','Notification options');
      menu.append(summary);
      menu.addEventListener('toggle', () => {
        if (menu.open) {
          activityList.querySelectorAll('.activity-menu[open]').forEach(other=>{if(other!==menu) other.open=false;});
          const bounds = notifPanel.getBoundingClientRect(), anchor = summary.getBoundingClientRect();
          const header = notifPanel.querySelector('.activity-topbar')?.getBoundingClientRect();
          menu.classList.toggle('menu-up', bounds.bottom - anchor.bottom < 108 && anchor.top - (header?.bottom || bounds.top) >= 108);
        }
      });
      const actions = document.createElement('div');
      actions.className = 'activity-actions';
      const action = (label, path, method, glyph) => {
        const button = document.createElement('button');
        button.title = label;
        button.setAttribute('aria-label',label);
        button.innerHTML = '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="' + glyph + '"/></svg>';
        button.append(document.createTextNode(label));
        button.onclick = () => { menu.open=false; mutateActivity(path, method); };
        actions.append(button);
      };
      if (!n.is_read) action('Mark as read', n.id + '/read', 'POST', 'm5 12 4 4 10-10');
      action('Delete notification', n.id, 'DELETE', 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 10v7m4-7v7');
      menu.append(actions);
      item.append(menu);
      activityList.append(item);
    }
  }

  function safeNotificationLink(link, actor) {
    if (typeof link === 'string' && link.startsWith('/')) {
      try {
        const target = new URL(link, location.origin);
        if (target.origin === location.origin) return target.href;
      } catch {}
    }
    return actor ? '/profile/@' + encodeURIComponent(actor) : '';
  }

  async function mutateActivity(path, method, navigating) {
    if (pendingActivity && !navigating) return;
    pendingActivity = true;
    activityRequest++;
    notifPanel.setAttribute('aria-busy','true');
    try {
      const response = await fetch('/api/notifications/' + path, {method, keepalive: !!navigating, headers:{'X-CSRF-Token':getCSRF()}});
      if (!response.ok || !(await response.json()).ok) throw Error();
      if (!navigating) {
        const all = path==='read-all', id = Number(String(path).split('/')[0]);
        const changed = activityRows.find(n=>n.id===id);
        setCount(all ? 0 : Math.max(0,(lastCount||0)-(changed && !changed.is_read ? 1 : 0)));
        for (const row of activityRows) if (all || row.id===id) row.is_read=true;
        activityRows = activityRows.filter(row=>!(method==='DELETE' && row.id===id) &&
          !(activityFilter==='unread' && row.is_read));
        renderNotifs(activityRows);
        lastSnapshot=JSON.stringify(activityRows);
        await fetchNotifs(false,true);
      }
    } catch { activityStatus.textContent = 'Couldn’t update this notification. Please try again.'; }
    finally {
      pendingActivity=false;
      notifPanel.removeAttribute('aria-busy');
      window.dispatchEvent(new Event('namvibe:notice-sync'));
    }
  }
  function markAllRead() { mutateActivity('read-all', 'POST'); }

  function notifIcon(type) {
    var icons = {
      follow: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="8.5" cy="7" r="4"/><line x1="20" y1="8" x2="20" y2="14"/><line x1="23" y1="11" x2="17" y2="11"/></svg>',
      like: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/></svg>',
      match: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>',
      message: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>',
      wave: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M7 17.3a8 8 0 0 1 0-10.6"/><path d="M11 21.3a14 14 0 0 1 0-18.6"/><path d="M15 17.3a8 8 0 0 1 0-10.6"/><path d="M19 21.3a14 14 0 0 1 0-18.6"/></svg>',
      system: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>',
    };
    return icons[type] || icons.system;
  }

  function timeAgo(ts) {
    if (!ts) return '';
    var d = new Date(ts);
    if (isNaN(d.getTime())) return '';
    var now = new Date();
    var sec = Math.floor((now - d) / 1000);
    if (sec < 60) return 'just now';
    if (sec < 3600) return Math.floor(sec / 60) + 'm ago';
    if (sec < 86400) return Math.floor(sec / 3600) + 'h ago';
    if (sec < 172800) return 'yesterday';
    return Math.floor(sec / 86400) + 'd ago';
  }

  function escHtml(str) {
    if (!str) return '';
    var div = document.createElement('div');
    div.appendChild(document.createTextNode(str));
    return div.innerHTML;
  }

  function openNotifs() {
    if (!notifPanel || notifPanel.open) return;
    notifPanel.showModal();
    if (!lastSnapshot) activityStatus.textContent = 'Loading notifications…';
    fetchNotifs();
  }

  function closeNotifs() {
    if (notifPanel?.open) notifPanel.close();
  }

  // -------------------------------------------------------
  // Poll voting
  // -------------------------------------------------------
  function initPolls() {
    var btns = document.querySelectorAll('.poll-option');
    btns.forEach(function (btn) {
      btn.addEventListener('click', function () {
        var card = btn.closest('.poll-card');
        if (!card) return;
        var opts = card.querySelectorAll('.poll-option');
        opts.forEach(function (o) { o.classList.remove('voted'); });
        btn.classList.add('voted');
        showToast('Thanks for voting!', 'success');
      });
    });
  }

  // -------------------------------------------------------
  // Filter chips
  // -------------------------------------------------------
  function initFilters() {
    document.querySelectorAll('.filter-chip').forEach(function (chip) {
      chip.addEventListener('click', function () {
        var row = chip.parentElement;
        if (!row) return;
        row.querySelectorAll('.filter-chip').forEach(function (c) { c.classList.remove('active'); });
        chip.classList.add('active');
      });
    });
  }

  // -------------------------------------------------------
  // Swipe cards
  // -------------------------------------------------------
  function initSwipe() {
    if (!swipeStack) return;
    var cards = Array.prototype.slice.call(swipeStack.querySelectorAll('.swipe-card'));
    if (!cards.length) return;
    swipeIndex = 0;
    var busy = false;
    cards.forEach(function (card, i) { card.style.zIndex = cards.length - i; if (i > 0) card.style.display = 'none'; });

    function currentCard() { return cards[swipeIndex] || null; }

    function advance() {
      swipeIndex++;
      var next = currentCard();
      if (next) { next.style.display = 'flex'; }
      else {
        var actions = document.querySelector('.swipe-actions');
        if (actions) actions.style.display = 'none';
        var empty = document.createElement('div');
        empty.className = 'empty-state swipe-empty';
        empty.innerHTML = '<div class="empty-icon">💘</div><h3 class="empty-title">You\u2019re all caught up</h3><p class="empty-text">Check back soon for new people to vibe with.</p>';
        var stack = document.getElementById('swipeStack');
        if (stack) { stack.style.height = 'auto'; stack.innerHTML = ''; stack.appendChild(empty); }
      }
      busy = false;
    }

    function doSwipe(action, card) {
      if (busy || !card) return;
      busy = true;
      if (action === 'like') card.classList.add('swiping-right');
      else if (action === 'super') card.classList.add('swiping-right');
      else card.classList.add('swiping-left');
      var target = card.getAttribute('data-id');
      setTimeout(function () { card.style.display = 'none'; memberAction(action, target, advance); }, 320);
    }

    document.querySelectorAll('.swipe-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var action = btn.getAttribute('data-action');
        if (action === 'super') action = 'like';
        doSwipe(action, currentCard());
      });
    });

    var startX = 0, currentX = 0, isDragging = false;
    var activeCard = null;

    function bindDrag(card) {
      activeCard = card;
      card.addEventListener('mousedown', function (e) {
        if (busy) return;
        isDragging = true; startX = e.clientX; card.style.transition = 'none';
      });
      card.addEventListener('touchstart', function (e) {
        if (busy) return;
        isDragging = true; startX = e.touches[0].clientX; card.style.transition = 'none';
      }, { passive: true });
      card.addEventListener('mousemove', function (e) { onMove(e.clientX); });
      card.addEventListener('touchmove', function (e) { onMove(e.touches[0].clientX); }, { passive: true });
      card.addEventListener('mouseup', onEnd);
      card.addEventListener('mouseleave', onEnd);
      card.addEventListener('touchend', onEnd);
    }

    function onMove(x) {
      if (!isDragging || !activeCard) return;
      currentX = x - startX;
      activeCard.style.transform = 'translateX(' + currentX + 'px) rotate(' + (currentX * 0.05) + 'deg)';
    }

    function onEnd() {
      if (!isDragging || !activeCard) return;
      isDragging = false;
      var card = activeCard;
      activeCard = null;
      card.style.transition = 'transform 0.3s ease, opacity 0.3s ease';
      if (Math.abs(currentX) > 100) {
        doSwipe(currentX > 0 ? 'like' : 'pass', card);
      } else {
        card.style.transform = '';
      }
      currentX = 0;
    }

    bindDrag(cards[0]);
  }

  // -------------------------------------------------------
  // Init
  // -------------------------------------------------------
  function replaceBrokenPostAvatar(img) {
    if (!img.matches('img.post-card__avatar') || !img.parentElement) return;
    var fallback = document.createElement('div');
    fallback.className = 'post-card__avatar-placeholder';
    fallback.setAttribute('aria-hidden', 'true');
    var name = img.parentElement.querySelector('.post-card__name');
    fallback.textContent = (name && name.textContent.trim().charAt(0).toUpperCase()) || '?';
    img.replaceWith(fallback);
  }

  function init() {
    initTheme();
    document.addEventListener('error', function (event) {
      if (event.target instanceof HTMLImageElement) replaceBrokenPostAvatar(event.target);
    }, true);
    document.querySelectorAll('img.post-card__avatar').forEach(function (img) {
      if (img.complete && img.naturalWidth === 0) replaceBrokenPostAvatar(img);
    });
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();

    if (hamburger) hamburger.addEventListener('click', toggleDrawer);
    if (overlay) overlay.addEventListener('click', closeDrawer);
    if (drawerClose) drawerClose.addEventListener('click', closeDrawer);
    if (drawerLinks) drawerLinks.addEventListener('click', function (e) { if (e.target.tagName === 'A' || e.target.tagName === 'BUTTON') closeDrawer(); });

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' || e.keyCode === 27) {
        if (drawer && drawer.classList.contains('open')) closeDrawer();
        closeAvatar();
        closeSearch();
        closeNotifs();
      }
    });

    if (avatarBtn) avatarBtn.addEventListener('click', function (e) { e.stopPropagation(); toggleAvatar(); });
    document.addEventListener('click', function (e) {
      if (avatarDrop && avatarDrop.classList.contains('open') && !avatarDrop.contains(e.target) && e.target !== avatarBtn) closeAvatar();
    });

    if (searchBtn) searchBtn.addEventListener('click', openSearch);
    if (searchClose) searchClose.addEventListener('click', closeSearch);
    if (searchOverlay) searchOverlay.addEventListener('click', function (e) { if (e.target === searchOverlay) closeSearch(); });

    if (notifBtn) notifBtn.addEventListener('click', openNotifs);
    if (notifClose) notifClose.addEventListener('click', closeNotifs);
    if (notifMarkAllRead) notifMarkAllRead.addEventListener('click', markAllRead);

    if (themeToggle) themeToggle.addEventListener('click', toggleTheme);

    initPolls();
    initFilters();
    initMemberActions();
    initSwipe();
    initFlash();


  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

})();
