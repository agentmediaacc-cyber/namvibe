(function () {
  'use strict';

  /* --------------------------------------------------------
     NamVibe Profile JS
     Section navigation, sticky header, mobile bar,
     smooth scroll, modal management.
     -------------------------------------------------------- */

  var prefersReduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ---- Section Navigation (IntersectionObserver) ---- */
  function initSectionNav() {
    var tabs = document.querySelectorAll('.profile-nav__tab');
    var sections = document.querySelectorAll('[data-section][id]');
    if (!tabs.length || !sections.length) return;

    if (document.body.classList.contains('profile-social')) {
      var tablist = tabs[0].closest('.profile-nav__inner');
      if (tablist) tablist.setAttribute('role', 'tablist');
      tabs.forEach(function (tab, index) {
        tab.id = tab.id || 'profileTab' + index;
        tab.setAttribute('role', 'tab');
        tab.setAttribute('aria-controls', tab.getAttribute('href').slice(1));
      });
      function selectSection(hash) {
        var target = null;
        try { target = document.getElementById(decodeURIComponent(hash.slice(1))); } catch (error) {}
        var parent = target && target.closest('[data-section][id]');
        var panelHash = parent ? '#' + parent.id : hash;
        var selected = Array.from(tabs).find(function (tab) { return tab.getAttribute('href') === panelHash; }) ||
          Array.from(tabs).find(function (tab) { return tab.classList.contains('active'); }) || tabs[0];
        tabs.forEach(function (tab) {
          var active = tab === selected;
          tab.classList.toggle('active', active);
          tab.setAttribute('aria-selected', String(active));
          tab.tabIndex = active ? 0 : -1;
          if (active) tab.setAttribute('aria-current', 'true'); else tab.removeAttribute('aria-current');
        });
        sections.forEach(function (section) {
          var tab = Array.from(tabs).find(function (item) { return item.getAttribute('href') === '#' + section.id; });
          if (!tab) return;
          section.hidden = tab !== selected;
          section.setAttribute('role', 'tabpanel');
          section.setAttribute('aria-labelledby', tab.id);
          section.tabIndex = 0;
        });
        scrollTabIntoView(selected);
      }
      tabs.forEach(function (tab, index) {
        tab.addEventListener('click', function (event) {
          event.preventDefault();
          history.replaceState(null, '', tab.getAttribute('href'));
          selectSection(tab.getAttribute('href'));
        });
        tab.addEventListener('keydown', function (event) {
          var next = index;
          if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
          else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
          else if (event.key === 'Home') next = 0;
          else if (event.key === 'End') next = tabs.length - 1;
          else return;
          event.preventDefault();
          tabs[next].click();
          tabs[next].focus({ preventScroll: true });
        });
      });
      window.addEventListener('hashchange', function () { selectSection(location.hash); });
      selectSection(location.hash);
      return;
    }
    var activeTab = null;
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          var id = entry.target.getAttribute('data-section');
          tabs.forEach(function (tab) {
            var isActive = tab.getAttribute('href') === '#' + id;
            tab.classList.toggle('active', isActive);
            if (isActive) activeTab = tab;
          });
          scrollTabIntoView(activeTab);
        }
      });
    }, { rootMargin: '-80px 0px -60% 0px', threshold: 0 });

    sections.forEach(function (s) { observer.observe(s); });
  }

  function scrollTabIntoView(tab) {
    if (!tab) return;
    var nav = tab.closest('.profile-nav__inner');
    if (!nav) return;
    var tabRect = tab.getBoundingClientRect();
    var navRect = nav.getBoundingClientRect();
    if (tabRect.left < navRect.left || tabRect.right > navRect.right) {
      tab.scrollIntoView({ behavior: prefersReduced ? 'auto' : 'smooth', inline: 'center', block: 'nearest' });
    }
  }

  /* ---- Sticky Navigation ---- */
  function initStickyNav() {
    var nav = document.querySelector('.profile-nav');
    if (!nav) return;
    var sentinel = document.querySelector('.profile-nav-sentinel');
    if (!sentinel) return;

    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        nav.classList.toggle('sticky', !entry.isIntersecting);
      });
    }, { threshold: 0 });
    observer.observe(sentinel);
  }

  /* ---- Smooth Scroll for Nav Tabs ---- */
  function initSmoothScroll() {
    if (document.body.classList.contains('profile-social')) return;
    document.querySelectorAll('.profile-nav__tab').forEach(function (tab) {
      tab.addEventListener('click', function (e) {
        var href = tab.getAttribute('href');
        if (!href || !href.startsWith('#')) return;
        var target = document.querySelector(href);
        if (!target) return;
        e.preventDefault();
        var offset = navHeight() + 16;
        var top = target.getBoundingClientRect().top + window.pageYOffset - offset;
        window.scrollTo({ top: top, behavior: prefersReduced ? 'auto' : 'smooth' });
        history.replaceState(null, '', href);
      });
    });
  }

  function navHeight() {
    var nav = document.querySelector('.profile-nav');
    return nav ? nav.offsetHeight : 56;
  }

  /* ---- Mobile Bottom Bar ---- */
  function initMobileBar() {
    var bar = document.querySelector('.mobile-bar');
    if (!bar) return;
    var lastScroll = window.pageYOffset;
    var ticking = false;

    window.addEventListener('scroll', function () {
      if (!ticking) {
        window.requestAnimationFrame(function () {
          var current = window.pageYOffset;
          if (current > 200) {
            bar.classList.add('mobile-bar--visible');
            if (current > lastScroll && current > 300) {
              bar.classList.add('mobile-bar--hidden');
            } else {
              bar.classList.remove('mobile-bar--hidden');
            }
          } else {
            bar.classList.remove('mobile-bar--visible');
            bar.classList.remove('mobile-bar--hidden');
          }
          lastScroll = current;
          ticking = false;
        });
        ticking = true;
      }
    }, { passive: true });
  }

  /* ---- Action Sheet (More menu) ---- */
  function initActionSheet() {
    var triggers = document.querySelectorAll('[data-action-sheet]');
    var sheet = document.querySelector('.action-sheet');
    var backdrop = sheet ? sheet.querySelector('.action-sheet__backdrop') : null;
    var content = sheet ? sheet.querySelector('.action-sheet__content') : null;
    if (!sheet || !content) return;

    function open() { sheet.classList.add('active'); document.body.style.overflow = 'hidden'; }
    function close() { sheet.classList.remove('active'); document.body.style.overflow = ''; }

    triggers.forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        open();
      });
    });
    if (backdrop) backdrop.addEventListener('click', close);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && sheet.classList.contains('active')) close();
    });
    content.querySelectorAll('.action-sheet__item').forEach(function (item) {
      item.addEventListener('click', close);
    });
  }

  /* ---- Modals ---- */
  function initModals() {
    var lastQrTrigger = null;

    function modalFocusables(modal) {
      return Array.from(modal.querySelectorAll('button:not([disabled]), a[href], input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'))
        .filter(function (element) { return element.getClientRects().length > 0; });
    }

    function getFocusable(modal) {
      var close = modal.querySelector('[data-testid="qr-modal-close"], [data-qr-modal-close]');
      return close && close.getClientRects().length ? close : modalFocusables(modal)[0];
    }

    function openModal(modal, trigger) {
      if (!modal) return;
      lastQrTrigger = trigger || document.activeElement;
      modal.hidden = false;
      modal.setAttribute('aria-hidden', 'false');
      modal.classList.add('active');
      modal.classList.add('open');
      document.documentElement.classList.add('qr-modal-open');
      document.body.classList.add('qr-modal-open');
      var firstFocusable = getFocusable(modal);
      if (firstFocusable && firstFocusable.focus) {
        window.requestAnimationFrame(function () {
          firstFocusable.focus();
        });
      }
    }

    function closeModal(modal) {
      if (!modal) return;
      modal.hidden = true;
      modal.setAttribute('aria-hidden', 'true');
      modal.classList.remove('active');
      modal.classList.remove('open');
      document.documentElement.classList.remove('qr-modal-open');
      document.body.classList.remove('qr-modal-open');
      if (lastQrTrigger && typeof lastQrTrigger.focus === 'function') {
        lastQrTrigger.focus();
      }
      lastQrTrigger = null;
    }

    document.querySelectorAll('[data-modal-open]').forEach(function (trigger) {
      trigger.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        var parentDetails = trigger.closest('details');
        if (parentDetails) parentDetails.open = false;
        var id = trigger.getAttribute('data-modal-open');
        var modal = document.getElementById(id);
        if (modal) openModal(modal, parentDetails ? parentDetails.querySelector('summary') : trigger);
      });
    });

    document.querySelectorAll('[data-modal-close]').forEach(function (closer) {
      closer.addEventListener('click', function (e) {
        e.preventDefault();
        var modal = closer.closest('.modal');
        if (modal) closeModal(modal);
      });
    });

    document.querySelectorAll('.modal__backdrop, [data-qr-modal-backdrop]').forEach(function (backdrop) {
      backdrop.addEventListener('click', function () {
        var modal = backdrop.closest('.modal');
        if (modal) closeModal(modal);
      });
    });

    document.addEventListener('keydown', function (e) {
      var openModalEl = document.querySelector('.modal.active:not([hidden])');
      if (!openModalEl) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        closeModal(openModalEl);
      } else if (e.key === 'Tab') {
        var items = modalFocusables(openModalEl);
        if (!items.length) return;
        var first = items[0], last = items[items.length - 1];
        if (!openModalEl.contains(document.activeElement)) {
          e.preventDefault(); first.focus();
        } else if (e.shiftKey && document.activeElement === first) {
          e.preventDefault(); last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault(); first.focus();
        }
      }
    });
  }

  function openModal(modal) {
    modal.classList.add('active');
    document.body.style.overflow = 'hidden';
    var firstFocusable = modal.querySelector('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
    if (firstFocusable) firstFocusable.focus();
  }

  function closeModal(modal) {
    modal.classList.remove('active');
    document.body.style.overflow = '';
  }

  /* ---- Dark Mode Toggle ---- */
  function initThemeToggle() {
    var toggle = document.querySelector('[data-theme-toggle]');
    if (!toggle) return;
    toggle.addEventListener('click', function () {
      var current = document.documentElement.getAttribute('data-theme');
      var next = current === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      try { localStorage.setItem('nv-theme', next); } catch (e) {}
    });
  }

  function loadSavedTheme() {
    try {
      var saved = localStorage.getItem('nv-theme');
      if (saved) {
        document.documentElement.setAttribute('data-theme', saved);
      } else if (window.matchMedia('(prefers-color-scheme: dark)').matches) {
        document.documentElement.setAttribute('data-theme', 'dark');
      }
    } catch (e) {}
  }

  /* ---- Copy URL to clipboard ---- */
  function initCopyUrl() {
    document.querySelectorAll('[data-copy-url]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        var url = this.getAttribute('data-copy-url');
        var original = this.innerHTML;
        function showCopied() {
          btn.textContent = 'Copied!';
          setTimeout(function () { btn.innerHTML = original; }, 2000);
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(url).then(showCopied).catch(function () { window.prompt('Copy your profile link', url); });
        } else {
          var ta = document.createElement('textarea');
          ta.value = url;
          ta.style.position = 'fixed';
          ta.style.left = '-9999px';
          document.body.appendChild(ta);
          ta.select();
          var copied = false;
          try { copied = document.execCommand('copy'); } catch (e) {}
          document.body.removeChild(ta);
          if (copied) showCopied();
          else window.prompt('Copy your profile link', url);
        }
      });
    });
  }

  function initFriendActions() {
    document.querySelectorAll('[data-friend-action]').forEach(function (button) {
      button.addEventListener('click', function () {
        var action = button.getAttribute('data-friend-action');
        var target = button.getAttribute('data-friend-target');
        var request = button.getAttribute('data-friend-request');
        var body = action === 'request' ? { receiver_id: Number(target) } :
          action === 'remove' ? { friend_id: Number(target) } :
          { request_id: Number(request) };
        var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
        button.disabled = true;
        fetch('/api/friends/' + action, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
          body: JSON.stringify(body)
        }).then(function (response) { return response.json(); }).then(function (data) {
          if (data.ok) window.location.reload();
          else throw new Error(data.error || 'Action failed');
        }).catch(function (error) {
          button.disabled = false;
          window.alert(error.message || 'Unable to update friendship.');
        });
      });
    });
  }

  /* ---- Member command center ---- */
  function initCommandCenter() {
    var panel = document.querySelector('[data-command-center]');
    var triggers = document.querySelectorAll('[data-command-center-open]');
    var backdrop = document.querySelector('[data-command-center-backdrop]');
    var closeButton = panel ? panel.querySelector('[data-command-center-close]') : null;
    if (!panel || !triggers.length || !backdrop || !closeButton) return;
    var lastFocus = null;

    function setOpenState(isOpen, restoreFocus) {
      panel.hidden = !isOpen;
      backdrop.hidden = !isOpen;
      panel.classList.toggle('is-open', isOpen);
      backdrop.classList.toggle('is-open', isOpen);
      panel.setAttribute('aria-hidden', String(!isOpen));
      backdrop.setAttribute('aria-hidden', String(!isOpen));
      triggers.forEach(function (trigger) { trigger.setAttribute('aria-expanded', String(isOpen)); });
      document.body.classList.toggle('profile-command-open', isOpen);
      if (!isOpen && restoreFocus && lastFocus && lastFocus.focus) lastFocus.focus();
    }

    function closeMenu() {
      setOpenState(false, true);
      if (location.hash === '#setup-menu') history.replaceState(null, '', location.pathname + location.search);
    }

    function openMenu(source) {
      lastFocus = source || triggers[0];
      setOpenState(true, false);
      var first = panel.querySelector('.profile-command__close, a[href], button');
      if (first && first.focus) window.requestAnimationFrame(function () { first.focus(); });
    }

    function toggleMenu(source) {
      if (panel.hidden) openMenu(source);
      else closeMenu();
    }

    // Normalize state once without moving focus. HTML is already closed by default.
    setOpenState(false, false);
    if (location.hash === '#setup-menu') openMenu();
    window.addEventListener('hashchange', function () {
      if (location.hash === '#setup-menu') openMenu();
    });
    triggers.forEach(function (trigger) {
      trigger.addEventListener('click', function (event) {
        event.preventDefault();
        toggleMenu(trigger);
      });
    });
    closeButton.addEventListener('click', function (event) {
      event.preventDefault();
      closeMenu();
    });
    backdrop.addEventListener('click', function (event) {
      if (event.target === backdrop) closeMenu();
    });
    panel.querySelectorAll('a[href]').forEach(function (link) {
      link.addEventListener('click', closeMenu);
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !panel.hidden) {
        event.preventDefault();
        closeMenu();
      }
      if (event.key !== 'Tab' || panel.hidden) return;
      var focusable = Array.from(panel.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])')).filter(function (element) { return element.getClientRects().length > 0; });
      if (!focusable.length) return;
      var first = focusable[0];
      var last = focusable[focusable.length - 1];
      if (!panel.contains(document.activeElement)) {
        event.preventDefault();
        first.focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
  }

  function initConnectionActions() {
    document.querySelectorAll('[data-connection-action]').forEach(function (button) {
      button.addEventListener('click', function () {
        var action = button.getAttribute('data-connection-action');
        var endpoint = action === 'remove-friend' ? 'remove' : action;
        var body = action === 'remove-friend' ? { friend_id: Number(button.getAttribute('data-friend-id')) } :
          { request_id: Number(button.getAttribute('data-request-id')) };
        var token = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
        button.disabled = true;
        fetch('/api/friends/' + endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRF-Token': token },
          body: JSON.stringify(body)
        }).then(function (response) { return response.json().then(function (data) { return { ok: response.ok, data: data }; }); }).then(function (result) {
          if (!result.ok || !result.data.ok) throw new Error(result.data.error || 'Unable to update connection.');
          window.location.reload();
        }).catch(function (error) { button.disabled = false; window.alert(error.message); });
      });
    });
  }

  /* ---- Gallery Lightbox (photos) ---- */
  function initGalleryLightbox() {
    var grids = document.querySelectorAll('.gallery-grid');
    if (!grids.length) return;

    var lightbox = document.getElementById('galleryLightbox');
    if (!lightbox) {
      lightbox = document.createElement('div');
      lightbox.id = 'galleryLightbox';
      lightbox.className = 'gallery-lightbox';
      lightbox.setAttribute('role', 'dialog');
      lightbox.setAttribute('aria-modal', 'true');
      lightbox.setAttribute('aria-label', 'Photo viewer');
      lightbox.innerHTML =
        '<button type="button" class="gallery-lightbox__close" data-lb-close aria-label="Close photo viewer">&times;</button>' +
        '<button type="button" class="gallery-lightbox__nav gallery-lightbox__nav--prev" data-lb-prev aria-label="Previous photo">&#8249;</button>' +
        '<button type="button" class="gallery-lightbox__nav gallery-lightbox__nav--next" data-lb-next aria-label="Next photo">&#8250;</button>' +
        '<figure class="gallery-lightbox__figure">' +
          '<img class="gallery-lightbox__img" alt="">' +
          '<figcaption class="gallery-lightbox__caption"></figcaption>' +
        '</figure>';
      document.body.appendChild(lightbox);
    }

    var imgEl = lightbox.querySelector('.gallery-lightbox__img');
    var capEl = lightbox.querySelector('.gallery-lightbox__caption');
    var items = [];
    var index = 0;
    var lastFocus = null;

    function openAt(item) {
      items = Array.prototype.slice.call(item.parentNode.querySelectorAll('.gallery-item'))
        .filter(function (gi) { return gi.querySelector('img'); });
      index = Math.max(0, items.indexOf(item));
      lastFocus = item;
      render();
      lightbox.classList.add('active');
      lightbox.setAttribute('aria-hidden', 'false');
      document.body.style.overflow = 'hidden';
      var closeBtn = lightbox.querySelector('.gallery-lightbox__close');
      if (closeBtn && closeBtn.focus) {
        window.requestAnimationFrame(function () { closeBtn.focus(); });
      }
    }

    function render() {
      var gi = items[index];
      if (!gi) return;
      var img = gi.querySelector('img');
      imgEl.src = img.dataset.fullSrc || img.currentSrc || img.src;
      imgEl.alt = img.alt || 'Photo';
      var cap = gi.querySelector('.gallery-caption');
      capEl.textContent = cap ? cap.textContent.trim() : '';
      capEl.style.display = capEl.textContent ? '' : 'none';
    }

    function close() {
      lightbox.classList.remove('active');
      lightbox.setAttribute('aria-hidden', 'true');
      document.body.style.overflow = '';
      imgEl.removeAttribute('src');
      if (lastFocus && lastFocus.focus) lastFocus.focus();
    }

    function step(offset) {
      if (!items.length) return;
      index = (index + offset + items.length) % items.length;
      render();
    }

    grids.forEach(function (grid) {
      grid.querySelectorAll('.gallery-item').forEach(function (item) {
        if (!item.querySelector('img')) return;
        item.setAttribute('tabindex', '0');
        item.setAttribute('role', 'button');
        item.setAttribute('aria-label', 'View photo');
        item.addEventListener('click', function (e) {
          if (e.target.closest('button, a')) return;
          openAt(item);
        });
        item.addEventListener('keydown', function (e) {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            openAt(item);
          }
        });
      });
    });

    lightbox.addEventListener('click', function (e) {
      if (e.target === lightbox) close();
    });
    var closeBtn = lightbox.querySelector('[data-lb-close]');
    if (closeBtn) closeBtn.addEventListener('click', close);
    var prevBtn = lightbox.querySelector('[data-lb-prev]');
    if (prevBtn) prevBtn.addEventListener('click', function (e) { e.stopPropagation(); step(-1); });
    var nextBtn = lightbox.querySelector('[data-lb-next]');
    if (nextBtn) nextBtn.addEventListener('click', function (e) { e.stopPropagation(); step(1); });

    document.addEventListener('keydown', function (e) {
      if (!lightbox.classList.contains('active')) return;
      if (e.key === 'Escape') { e.preventDefault(); close(); }
      else if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
    });
  }

  /* ---- Init ---- */
  document.addEventListener('DOMContentLoaded', function () {
    loadSavedTheme();
    initSectionNav();
    initStickyNav();
    initSmoothScroll();
    initMobileBar();
    initActionSheet();
    initCommandCenter();
    initConnectionActions();
    initModals();
    initThemeToggle();
    initCopyUrl();
    initFriendActions();
    initGalleryLightbox();
  });
})();
