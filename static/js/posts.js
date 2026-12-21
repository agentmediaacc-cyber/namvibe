/* Posts & Feed JavaScript */

(function () {
  'use strict';

  var currentTab = 'discover';
  var loading = false;
  var hasMore = true;
  var offset = 0;

  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : ((window.NAMVIBE_APP && window.NAMVIBE_APP.CSRF_TOKEN) || window.csrfToken || '');
  }

  function api(url, method, body, cb) {
    var opts = {
      method: method || 'GET',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() }
    };
    if (body) opts.body = JSON.stringify(body);
    fetch(url, opts)
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (data) {
          data._ok = r.ok;
          return data;
        });
      })
      .then(function (data) { if (cb) cb(data); })
      .catch(function () { if (cb) cb({ ok: false, _ok: false, error: 'network_error' }); });
  }

  /* Tab switching */
  var tabs = document.querySelectorAll('.feed__tab');
  tabs.forEach(function (tab) {
    tab.addEventListener('click', function () {
      tabs.forEach(function (t) { t.classList.remove('feed__tab--active'); });
      tab.classList.add('feed__tab--active');
      currentTab = tab.getAttribute('data-tab');
      offset = 0;
      hasMore = true;
      document.getElementById('feed-posts').innerHTML = '';
      loadFeed();
    });
  });

  function loadFeed() {
    if (loading || !hasMore) return;
    loading = true;
    var loader = document.getElementById('feed-loader');
    if (loader) loader.style.display = 'block';

    var url = '/api/posts/' + currentTab + '?limit=10&offset=' + offset;
    api(url, 'GET', null, function (data) {
      loading = false;
      if (loader) loader.style.display = 'none';
      var posts = data.posts || [];
      if (posts.length < 10) hasMore = false;
      offset += posts.length;
      var container = document.getElementById('feed-posts');
      posts.forEach(function (post) {
        var el = buildPostCard(post);
        container.appendChild(el);
      });
    });
  }

  function buildPostCard(post) {
    var div = document.createElement('div');
    div.className = 'post-card';
    div.setAttribute('data-post-id', post.id);
    div.setAttribute('data-testid', 'post-card');

    var name = post.first_name || post.username || 'User';
    var avatarHtml = post.avatar
      ? '<img src="' + escapeHtml(post.avatar) + '" alt="" class="post-card__avatar">'
      : '<div class="post-card__avatar-placeholder">' + escapeHtml(name.charAt(0)) + '</div>';

    var contentHtml = post.content_html || escapeHtml(post.content) || '';
    var timeHtml = post.created_at ? new Date(post.created_at).toLocaleDateString() : '';

    div.innerHTML =
      '<div class="post-card__header">' +
        '<a href="/profile/@' + escapeHtml(post.username) + '" class="post-card__user">' +
          avatarHtml +
          '<div class="post-card__user-info">' +
            '<span class="post-card__name">' + escapeHtml(name) + '</span>' +
            '<span class="post-card__username">@' + escapeHtml(post.username) + '</span>' +
          '</div>' +
        '</a>' +
        '<span class="post-card__time">' + timeHtml + '</span>' +
      '</div>' +
      '<div class="post-card__body">' +
        '<a href="/posts/' + post.id + '" class="post-card__link">' +
          '<div class="post-card__content">' + contentHtml + '</div>' +
        '</a>' +
      '</div>' +
      '<div class="post-card__stats">' +
        '<span>' + (post.like_count || 0) + ' likes</span>' +
        '<span>' + (post.comment_count || 0) + ' comments</span>' +
      '</div>' +
      '<div class="post-card__actions">' +
        '<button class="post-action' + (post.viewer_liked ? ' post-action--active' : '') + '" onclick="window.toggleLike(' + post.id + ')" data-testid="card-like" aria-label="Like post"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0l-1 1-1-1a5.5 5.5 0 1 0-7.8 7.8l1 1L12 21l7.8-7.6a5.5 5.5 0 0 0 1-8.8z"/></svg></button>' +
        '<a href="/posts/' + post.id + '" class="post-action" data-testid="card-comment" aria-label="Comment on post"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 11.5a8.4 8.4 0 0 1-9 8.5 9 9 0 0 1-4-.9L3 21l1.9-5A9 9 0 1 1 21 11.5z"/></svg></a>' +
        '<button class="post-action' + (post.viewer_saved ? ' post-action--active' : '') + '" onclick="window.toggleSave(' + post.id + ')" data-testid="card-save" aria-label="Save post"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4h12v17l-6-4-6 4z"/></svg></button>' +
        '<button class="post-action" onclick="window.sharePost(' + post.id + ')" data-testid="card-share" aria-label="Share post"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8.7 10.5 6.6-4m-6.6 7 6.6 4"/></svg></button>' +
      '</div>';
    if (post.media && post.media.length) {
      var gallery = document.createElement('div');
      gallery.className = 'post-card__media';
      post.media.forEach(function (item) {
        var video = item.media_type === 'video';
        var element = document.createElement(video ? 'video' : 'img');
        element.className = video ? 'post-card__video' : 'post-card__img';
        element.src = item.media_url || item.storage_path; if(!video && item.id) element.dataset.nvPhotoId=item.id;
        if (video) { element.controls = true; element.playsInline = true; element.setAttribute('controlslist','nofullscreen'); element.preload = 'metadata'; }
        else { element.loading = 'lazy'; element.alt = ''; }
        gallery.appendChild(element);
      });
      div.querySelector('.post-card__body').appendChild(gallery);
    }
    return div;
  }

  function escapeHtml(text) {
    if (!text) return '';
    var d = document.createElement('div');
    d.appendChild(document.createTextNode(text));
    return d.innerHTML;
  }

  /* The social homepage has its own stream and pagination. */
  if (document.getElementById('feed-posts')) window.addEventListener('scroll', function () {
    if (window.innerHeight + window.scrollY >= document.body.offsetHeight - 400) {
      loadFeed();
    }
  });

  /* Like */
  var likePending = {};
  window.toggleLike = function (postId) {
    if (likePending[postId]) return;
    var cards = document.querySelectorAll('[data-post-id="' + postId + '"]');
    var wasLiked = cards.length > 0 && cards[0].querySelector('.post-action--active[onclick*="toggleLike"]');
    var wasLikedBool = !!wasLiked;
    var nextLiked = !wasLikedBool;
    var url = wasLikedBool ? '/api/posts/' + postId + '/unlike' : '/api/posts/' + postId + '/like';
    likePending[postId] = true;
    cards.forEach(function (card) {
      var button = card.querySelector('[onclick*="toggleLike"]');
      if (button) {
        button.classList.toggle('post-action--active', nextLiked);
        button.setAttribute('aria-pressed', nextLiked ? 'true' : 'false');
        button.disabled = true;
      }
      updatePostStat(card, 'likes', nextLiked ? 1 : -1);
    });
    api(url, 'POST', null, function (data) {
      likePending[postId] = false;
      if (!data._ok) {
        cards.forEach(function (card) {
          var button = card.querySelector('[onclick*="toggleLike"]');
          if (button) {
            button.classList.toggle('post-action--active', wasLikedBool);
            button.setAttribute('aria-pressed', wasLikedBool ? 'true' : 'false');
            button.disabled = false;
          }
          updatePostStat(card, 'likes', nextLiked ? -1 : 1);
        });
        return;
      }
      cards.forEach(function (card) {
        var button = card.querySelector('[onclick*="toggleLike"]');
        if (button) button.disabled = false;
      });
    });
  };

  /* Save */
  window.toggleSave = function (postId) {
    var cards = document.querySelectorAll('[data-post-id="' + postId + '"]');
    var wasSaved = cards.length > 0 && cards[0].querySelector('.post-action--active[onclick*="toggleSave"]');
    var url = wasSaved ? '/api/posts/' + postId + '/unsave' : '/api/posts/' + postId + '/save';
    api(url, 'POST', null, function (data) {
      if (!data._ok) return;
      cards.forEach(function (card) {
        var button = card.querySelector('[onclick*="toggleSave"]');
        if (button) { button.classList.toggle('post-action--active', !wasSaved); button.setAttribute('aria-pressed', !wasSaved ? 'true' : 'false'); }
      });
    });
  };

  function updatePostStat(card, label, delta) {
    var stat = Array.prototype.slice.call(card.querySelectorAll('.post-card__stats span')).find(function (node) {
      return label === 'likes' ? /\blikes?\b/i.test(node.textContent) : node.textContent.includes(label);
    });
    if (!stat) return;
    var match = stat.textContent.match(/(\d+)/);
    if (match) {
      const total = Math.max(0, parseInt(match[1], 10) + delta);
      stat.textContent = total + ' ' + (total === 1 && label === 'likes' ? 'like' : label);
    }
  }

  /* React */
  window.react = function (postId, reaction) {
    api('/api/posts/' + postId + '/react', 'POST', { reaction: reaction }, function () {
      location.reload();
    });
  };

  /* Share modal */
  var requestKey = function (kind, id) {
    if (window.crypto && window.crypto.randomUUID) return kind + ':' + window.crypto.randomUUID();
    return kind + ':' + id + ':' + Date.now() + ':' + Math.random().toString(36).slice(2);
  };

  window.sharePost = function (postId) {
    var modal = document.getElementById('share-modal');
    if (modal) {
      modal.setAttribute('data-post-id', postId);
      modal.style.display = 'flex';
      var close = modal.querySelector('.modal__close');
      if (close) close.focus();
      return;
    }
    var url = window.location.origin + '/posts/' + postId;
    if (navigator.share) navigator.share({ title: 'NamVibe post', url: url }).catch(function () {});
    else if (navigator.clipboard) navigator.clipboard.writeText(url);
  };

  window.closeShareModal = function () {
    var modal = document.getElementById('share-modal');
    if (modal) modal.style.display = 'none';
  };

  document.addEventListener('click', function (event) {
    if (event.target && event.target.hasAttribute('data-close-share')) window.closeShareModal();
  });

  window.shareToFeed = function () {
    var modal = document.getElementById('share-modal');
    var postId = modal ? modal.getAttribute('data-post-id') : null;
    if (postId) {
      api('/api/posts/' + postId + '/share', 'POST', { shared_to: 'feed', idempotency_key: requestKey('share', postId) }, function (data) {
        if (!data._ok) return;
        closeShareModal();
      });
    }
  };

  window.shareToStory = function () {
    var modal = document.getElementById('share-modal');
    var postId = modal ? modal.getAttribute('data-post-id') : null;
    if (postId) {
      api('/api/posts/' + postId + '/share', 'POST', { shared_to: 'story', idempotency_key: requestKey('share', postId) }, function () {
        closeShareModal();
      });
    }
  };

  window.copyPostLink = function () {
    var modal = document.getElementById('share-modal');
    var postId = modal ? modal.getAttribute('data-post-id') : null;
    if (postId) {
      var url = window.location.origin + '/posts/' + postId;
      if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(function () {
          closeShareModal();
          alert('Link copied!');
        });
      } else {
        closeShareModal();
        prompt('Copy link:', url);
      }
    }
  };

  /* Detail page comment */
  window.addComment = function (postId) {
    var input = document.getElementById('comment-input');
    if (!input || !input.value.trim()) return;
    var button = document.querySelector('[data-testid="comment-submit"]');
    if (button && button.disabled) return;
    var key = requestKey('comment', postId);
    var content = input.value.trim();
    if (button) button.disabled = true;
    api('/api/posts/' + postId + '/comments', 'POST', { content: content, idempotency_key: key }, function (data) {
      if (button) button.disabled = false;
      if (data.ok) {
        if (data.comment_id) appendCommentFromId(postId, data.comment_id);
        input.value = '';
      }
      else alert(data.error || 'Failed to comment');
    });
  };

  function appendCommentFromId(postId, commentId) {
    var list = document.getElementById('comments-list');
    if (!list || list.querySelector('[data-comment-id="' + commentId + '"]')) return;
    fetch('/api/posts/' + postId + '/comments?limit=50', {credentials: 'same-origin'})
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var comment = (data.comments || []).find(function (item) { return String(item.id) === String(commentId); });
        if (!comment || list.querySelector('[data-comment-id="' + comment.id + '"]')) return;
        var empty = list.querySelector('.post-detail__no-comments');
        if (empty) empty.remove();
        var node = document.createElement('div');
        node.className = 'comment'; node.setAttribute('data-comment-id', comment.id);
        node.setAttribute('data-testid', 'comment');
        var name = comment.first_name || comment.username || 'Member';
        node.innerHTML = '<div class="comment__avatar">' + (comment.avatar ? '<img src="' + escapeHtml(comment.avatar) + '" alt="" class="comment__avatar-img">' : '<div class="comment__avatar-placeholder">' + escapeHtml(name.charAt(0)) + '</div>') + '</div>' +
          '<div class="comment__body"><div class="comment__header"><a href="/profile/@' + escapeHtml(comment.username || '') + '" class="comment__username">' + escapeHtml(name) + '</a></div><div class="comment__text">' + (comment.content_html || escapeHtml(comment.content || '')) + '</div></div>';
        list.appendChild(node);
      }).catch(function () {});
  }

  function initPostRealtime() {
    var section = document.getElementById('comments-section');
    if (!section || !window.io) return;
    var postId = section.getAttribute('data-post-id');
    var socket = window.io({transports: ['websocket', 'polling']});
    socket.on('connect', function () { socket.emit('posts:join', {post_id: postId}); socket.emit('notifications:join'); });
    socket.on('comment_created', function (event) {
      if (String(event.post_id) === String(postId)) appendCommentFromId(postId, event.comment_id);
    });
    socket.on('reaction_changed', function (event) {
      if (String(event.post_id) !== String(postId)) return;
      document.querySelectorAll('[data-post-id="' + postId + '"]').forEach(function (card) {
        updatePostStat(card, 'likes', Number(event.delta || 0));
      });
    });
  }
  initPostRealtime();

  window.focusComment = function (postId) {
    var input = document.getElementById('comment-input');
    if (input) input.focus();
  };

  window.likeComment = function (commentId) {
    var btns = document.querySelectorAll('[onclick*="likeComment(' + commentId + ')"]');
    var wasLiked = btns.length > 0 && btns[0].classList.contains('comment__action--active');
    var url = wasLiked ? '/api/comments/' + commentId + '/unlike' : '/api/comments/' + commentId + '/like';
    api(url, 'POST', null, function () {
      location.reload();
    });
  };

  window.replyTo = function (commentId) {
    var input = document.getElementById('comment-input');
    if (input) {
      input.focus();
      input.setAttribute('data-reply-to', commentId);
    }
  };

  /* Poll vote */
  window.votePoll = function (postId, optionId) {
    api('/api/posts/' + postId + '/polls/vote', 'POST', { option_id: optionId }, function (data) {
      if (data.ok) location.reload();
      else alert(data.error || 'Vote failed');
    });
  };

  /* Composer */
  window.submitPost = async function () {
    var content = document.getElementById('composer-content');
    if (!content) return;
    var data = {
      content: content.value,
      visibility: document.getElementById('composer-visibility') ? document.getElementById('composer-visibility').value : 'public',
      is_nsfw: document.getElementById('composer-nsfw') ? document.getElementById('composer-nsfw').checked : false,
    };

    /* Poll data */
    var pollSection = document.getElementById('poll-section');
    if (pollSection && pollSection.style.display !== 'none') {
      var question = document.getElementById('poll-question');
      var options = document.querySelectorAll('.composer__poll-option');
      if (question && question.value.trim()) {
        data.poll_data = {
          question: question.value,
          options: [],
          is_multiple_choice: document.getElementById('poll-multiple') ? document.getElementById('poll-multiple').checked : false
        };
        options.forEach(function (opt) {
          if (opt.value.trim()) data.poll_data.options.push(opt.value.trim());
        });
      }
    }

    var attachments = window.postAttachments;
    if (attachments && !await attachments.prepare(data)) return;
    api('/api/posts/create', 'POST', data, function (result) {
      if (result.ok) {
        window.location.href = '/posts/' + result.post_id;
      } else {
        if (attachments) attachments.failed(result.error);
        else alert(result.error || 'Failed to create post');
      }
    });
  };

  window.saveDraft = function () {
    var content = document.getElementById('composer-content');
    if (!content) return;
    var data = {
      content: content.value,
      visibility: document.getElementById('composer-visibility') ? document.getElementById('composer-visibility').value : 'public'
    };
    api('/api/posts/draft', 'POST', data, function (result) {
      if (result.ok) {
        alert('Draft saved!');
      } else {
        alert(result.error || 'Failed to save draft');
      }
    });
  };

  window.editPost = function (postId) {
    var content = document.getElementById('composer-content');
    if (!content) return;
    var data = {
      content: content.value,
      visibility: document.getElementById('composer-visibility') ? document.getElementById('composer-visibility').value : 'public',
      is_nsfw: document.getElementById('composer-nsfw') ? document.getElementById('composer-nsfw').checked : false
    };
    api('/api/posts/' + postId + '/edit', 'POST', data, function (result) {
      if (result.ok) {
        window.location.href = '/posts/' + postId;
      } else {
        alert(result.error || 'Failed to edit post');
      }
    });
  };

  window.togglePoll = function () {
    var section = document.getElementById('poll-section');
    if (section) {
      section.style.display = section.style.display === 'none' ? 'block' : 'none';
    }
  };

  window.addPollOption = function () {
    var container = document.getElementById('poll-options');
    if (!container) return;
    var count = container.querySelectorAll('.composer__poll-option').length;
    if (count >= 10) return;
    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'composer__input composer__poll-option';
    input.placeholder = 'Option ' + (count + 1);
    container.appendChild(input);
  };

  /* Author-only deletion uses the existing authenticated, CSRF-protected API. */
  document.querySelectorAll('[data-delete-post]').forEach(function (button) {
    button.addEventListener('click', function () {
      if (button.disabled || !window.confirm('Delete this post? It will be removed from your profile and feed.')) return;
      var status = document.getElementById('postDeleteStatus');
      button.disabled = true;
      if (status) { status.hidden = false; status.textContent = 'Deleting post…'; }
      api('/api/posts/' + encodeURIComponent(button.getAttribute('data-delete-post')) + '/delete', 'POST', {}, function (result) {
        if (result.ok && result._ok) {
          window.location.href = '/profile#posts';
          return;
        }
        button.disabled = false;
        if (status) status.textContent = 'Unable to delete the post. Please try again.';
      });
    });
  });

  document.addEventListener('change', function(e) {
    var field=e.target.closest('[data-owner-setting]'); if(!field)return;
    var card=field.closest('[data-post-id]'), status=card.querySelector('[data-owner-status]');
    var key=field.dataset.ownerSetting, value=field.type==='checkbox'?field.checked:field.value;
    var body={};body[key]=value;field.disabled=true;status.textContent='Saving…';
    api('/api/posts/'+card.dataset.postId+'/edit','POST',body,function(result){
      field.disabled=false;
      if(result.ok&&result._ok){status.textContent='Saved'; if(key==='visibility'||key==='allow_sharing'){location.reload();}}
      else {status.textContent='Not saved. Reloading…';location.reload();}
    });
  });
  document.addEventListener('click',function(e){
    var button=e.target.closest('[data-owner-delete]');if(!button)return;
    if(!confirm('Delete this post? It will be removed from your profile and feed.'))return;
    var card=button.closest('[data-post-id]'),status=card.querySelector('[data-owner-status]');
    button.disabled=true;status.textContent='Deleting…';
    api('/api/posts/'+card.dataset.postId+'/delete','POST',{},function(result){
      if(result.ok&&result._ok)card.remove();else{button.disabled=false;status.textContent='Unable to delete. Try again.';}
    });
  });
})();
