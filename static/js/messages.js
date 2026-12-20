(function () {
  function qs(sel, root) { return (root || document).querySelector(sel); }

  function getCsrfToken(root) {
    const input = qs('input[name="_csrf_token"]', root || document);
    return input ? input.value : '';
  }

  function uuid() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
      return window.crypto.randomUUID();
    }
    return `msg-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }

  function initThread() {
    const shell = qs('[data-testid="message-thread"]');
    if (!shell) return;

    const conversationId = shell.dataset.conversationId;
    const recipient = shell.dataset.recipient;
    const ownUserId = shell.dataset.userId || '';
    const form = qs('[data-testid="message-composer"]', shell);
    const input = qs('[data-testid="message-input"]', shell);
    const list = qs('[data-testid="message-list"]', shell);
    const typing = qs('[data-testid="typing-status"]', shell);
    const presence = qs('[data-testid="presence-status"]', shell);
    const socketStatus = qs('[data-testid="socket-status"]', shell);
    const draftKey = `message-draft:${conversationId}`;
    const endpointBase = '/messages/api';
    const store = (method, ...args) => { try { return localStorage[method](...args); } catch (_) {} };
    const errorLabel = qs('[data-testid="message-error"]', shell);
    const report = (message) => { if (errorLabel) errorLabel.textContent = message || ''; };
    let retry = null, polling = false, lastRead = 0;

    const state = {
      socket: null,
      connected: false,
      joined: false,
      reconnecting: false,
      fallbackTimer: null,
      typingTimer: null,
      typingStopTimer: null,
      typingActive: false,
    };

    window.__messagesDiagnostics = window.__messagesDiagnostics || {
      newMessageEvents: 0,
      lastNewMessageConversationMatch: null,
      lastRenderResult: '',
      lastRenderedMessageId: '',
    };

    function setSocketStatus(text) {
      if (socketStatus) socketStatus.textContent = text;
    }

    let lastTypingSignal = 0, typingExpiry;
    function displayTyping(active) {
      clearTimeout(typingExpiry);
      const name = shell.querySelector('.chat-person strong').textContent;
      setTyping(active ? name + ' is typing…' : '');
      if (active) typingExpiry = setTimeout(() => setTyping(''), 5000);
    }
    shell.addEventListener('voice-sent', event => reconcileMessage(event.detail));
    function setTyping(text) {
      if (typing) typing.textContent = (text || '').trim();
    }

    function setPresence(payload) {
      if (!presence || !payload || String(payload.user_id) === String(ownUserId)) return;
      if (payload.online) {
        presence.textContent = 'Online';
      } else if (payload.last_seen) {
        presence.textContent = 'Last seen recently';
      } else {
        presence.textContent = 'Offline';
      }
    }

    function escapeText(value) {
      return String(value ?? '');
    }

    function findMessageById(messageId) {
      return messageId ? list.querySelector(`[data-message-id="${CSS.escape(String(messageId))}"]`) : null;
    }

    function findPendingByClientId(clientRequestId) {
      return clientRequestId ? list.querySelector(`[data-client-request-id="${CSS.escape(String(clientRequestId))}"]`) : null;
    }

    function statusLabel(status) {
      const normalized = String(status || 'sent').toLowerCase();
      if (normalized === 'read') return 'Read';
      if (normalized === 'delivered') return 'Delivered';
      if (normalized === 'sent') return 'Sent';
      if (normalized === 'failed') return 'Failed';
      return normalized.charAt(0).toUpperCase() + normalized.slice(1);
    }

    function updateBubbleStatus(node, status) {
      if (!node) return;
      const order = {sent: 1, delivered: 2, read: 3};
      if ((order[node.dataset.deliveryStatus] || 0) > (order[status] || 0)) return;
      node.dataset.deliveryStatus = status;
      const statusEl = node.querySelector('[data-testid="message-status"]');
      if (statusEl) statusEl.textContent = statusLabel(status);
      node.classList.toggle('message-bubble--failed', status === 'failed');
      node.classList.toggle('message-bubble--pending', status === 'pending');
    }

    function messageText(message) {
      if (message.message_type === 'call') return /video call/i.test(message.content) ? 'Video call' : 'Audio call';
      return message.content || '';
    }
    list.scrollTop = list.scrollHeight;
    input?.addEventListener('keydown', event => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && matchMedia('(pointer:fine)').matches) {
        event.preventDefault();
        if (!form.querySelector('[type="submit"]').disabled) form.requestSubmit();
      }
    });
    function buildMessageNode(message, optimistic = false) {
      const article = document.createElement('article');
      article.className = `message-bubble${String(message.sender_id) === String(ownUserId) ? ' message-bubble--outgoing' : ''}${optimistic ? ' message-bubble--pending' : ''}`;
      article.setAttribute('data-testid', 'message-item');
      article.dataset.messageId = message.id || '';
      article.dataset.messageType = message.message_type || 'text';
      article.dataset.clientRequestId = message.client_request_id || '';
      article.dataset.deliveryStatus = message.delivery_status || (optimistic ? 'pending' : 'sent');

      const body = document.createElement('div');
      body.className = 'message-bubble__body';
      if(message.forwarded_from_id){const label=document.createElement('small');label.className='chat-forwarded';label.textContent='↪ Forwarded';body.appendChild(label);}
      const paragraph = document.createElement('p');
      paragraph.textContent = messageText(message);
      if(message.reply_to_id){const quote=document.createElement('button');quote.type='button';quote.className='chat-quote';quote.dataset.quoteId=message.reply_to_id;quote.textContent='↪ Reply to message';body.appendChild(quote);}
      body.appendChild(paragraph);
      article.tabIndex = 0;
      if (message.message_type === 'voice' && message.attachment_url === '/messages/voice/' + message.id) {
        const player = document.createElement('audio');
        player.controls = true;
        player.preload = 'none';
        player.src = message.attachment_url;
        player.setAttribute('aria-label', 'Voice message');
        body.appendChild(player);
      } else if(message.message_type==='video'&&message.attachment_url==='/messages/media/'+message.id){const v=document.createElement('video');v.className='chat-photo';v.controls=true;v.playsInline=true;v.setAttribute("controlslist","nofullscreen");v.preload='none';v.src=message.attachment_url;body.appendChild(v);
      } else if (message.attachment_url) {
        const link = document.createElement('a');
        link.href = message.attachment_url;
        link.target = '_blank';
        link.rel = 'noopener';
        if(message.message_type==='image'&&message.attachment_url==='/messages/media/'+message.id){const img=document.createElement('img');img.className='chat-photo';img.src=message.attachment_url;img.alt='Shared photo';img.loading='lazy';link.appendChild(img);}else link.textContent = message.attachment_name || 'Attachment';
        body.appendChild(link);
      }

      const meta = document.createElement('div');
      meta.className = 'message-bubble__meta';
      const time = document.createElement('span');
      time.textContent = message.created_at ? new Date(message.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';
      meta.appendChild(time);
      if (message.edited_at) {
        const edited = document.createElement('span');
        edited.textContent = 'Edited';
        meta.appendChild(edited);
      }
      const status = document.createElement('span');
      status.dataset.testid = 'message-status';
      status.textContent = statusLabel(message.delivery_status || (optimistic ? 'pending' : 'sent'));
      meta.appendChild(status);
      article.appendChild(body);
      article.appendChild(meta);
      return article;
    }

    function appendOptimisticMessage(clientRequestId, content) {
      const node = buildMessageNode({
        id: '',
        sender_id: ownUserId,
        reply_to_id: form.elements.reply_to_id?.value || null,
        content,
        delivery_status: 'pending',
        client_request_id: clientRequestId,
      }, true);
      node.dataset.clientRequestId = clientRequestId;
      list.appendChild(node);
      list.scrollTop = list.scrollHeight;
      return node;
    }

    function reconcileMessage(message) {
      if (!message || String(message.conversation_id) !== String(conversationId)) return;
      const pending = findPendingByClientId(message.client_request_id);
      const existing = findMessageById(message.id);
      if (pending && existing && pending !== existing) pending.remove();
      const target = existing || pending;
      qs('[data-testid="thread-empty"]', list)?.remove();
      if (target) {
        if (!target.dataset.messageId) {
          target.dataset.messageId = message.id;
        }
        target.dataset.clientRequestId = message.client_request_id || target.dataset.clientRequestId || '';
        const body = target.querySelector('.message-bubble__body p');
        if (body) body.textContent = messageText(message);
        const attachment = target.querySelector('.message-bubble__body a');
        if (attachment && message.attachment_url) {
          attachment.href = message.attachment_url;
          if (!attachment.querySelector('img')) attachment.textContent = message.attachment_name || 'Attachment';
        }
        updateBubbleStatus(target, message.delivery_status || 'sent');
        target.classList.toggle('message-bubble--outgoing', String(message.sender_id) === String(ownUserId));

      } else {
        const follow = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
        list.appendChild(buildMessageNode(message));
        if (follow) list.scrollTop = list.scrollHeight;
      }
      if (String(message.sender_id) !== String(ownUserId) && !message.read_at && message.delivery_status !== 'read') {
        if (document.visibilityState === 'visible') maybeAckRead(message.id);
        else if (!message.delivered_at) maybeAckDelivered(message.id);
      }
    }

    function refreshConversationStatus() {
      if (!state.connected) {
        setSocketStatus('Syncing messages…');
      } else if (state.joined) {
        setSocketStatus('Connected');
      } else {
        setSocketStatus('Connecting…');
      }
    }

    let snapshotTag = null;
    async function syncMessages() {
      if (polling || document.visibilityState === 'hidden') return;
      polling = true;
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 12000);
      try {
        const headers = {'X-Requested-With':'fetch'};
        if (snapshotTag) headers['If-None-Match'] = snapshotTag;
        const response = await fetch(`${endpointBase}/${conversationId}/latest`,
          {cache:'no-store', headers, signal:controller.signal});
        if (response.status === 304) {
          if (!state.joined) setSocketStatus('Connected');
          return;
        }
        if (!response.ok) throw new Error('Sync unavailable');
        const data = await response.json();
        (data.messages || []).forEach(reconcileMessage);
        (data.removed || []).forEach(id => findMessageById(id)?.remove());
        snapshotTag = response.headers.get('ETag');
        if (data.typing || Date.now() - lastTypingSignal > 1800) displayTyping(data.typing);
        if (!state.joined) setSocketStatus('Connected');
      } catch (_) { if (!state.joined) setSocketStatus('Reconnecting…'); }
      finally { clearTimeout(timeout); polling = false; }
    }
    function startFallbackPolling() {
      if (state.fallbackTimer) return;
      let lastCheck = Date.now();
      state.fallbackTimer = window.setInterval(() => {
        const interval = state.socket?.connected ? (state.joined ? 15000 : 3500) : 1500;
        if (Date.now() - lastCheck < interval) return;
        lastCheck = Date.now();
        syncMessages();
      }, 1500);
      window.addEventListener('focus', syncMessages);
    }

    async function post(url, body) {
      const res = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Requested-With': 'fetch',
          'X-CSRF-Token': getCsrfToken(shell),
        },
        body: JSON.stringify(body || {}),
      });
      return res.json();
    }

    function joinRoom() {
      if (!state.socket || !state.socket.connected || state.joined) return;
      state.socket.emit('messaging:join', { conversation_id: conversationId }, (resp) => {
        if (resp && resp.ok) {
          state.joined = true;
          refreshConversationStatus();
        }
      });
    }

    function leaveRoom() {
      if (!state.socket || !state.connected) return;
      state.socket.emit('messaging:leave', { conversation_id: conversationId });
      state.joined = false;
      refreshConversationStatus();
    }

    function ensureSocket() {
      if (!window.io || state.socket) return;
      state.socket = window.io({
        transports: ['websocket'],
        upgrade: false,
        reconnection: true,
        reconnectionDelay: 500,
        reconnectionDelayMax: 5000,
        reconnectionAttempts: 8,
        timeout: 5000,
        forceNew: true,
      });

    ['call:incoming','call:state','connect'].forEach(function (event) {
      state.socket.on(event, function () { window.dispatchEvent(new Event('namvibe:call-change')); });
    });
      state.socket.on('connect', () => {
        state.connected = true;
        state.reconnecting = false;
        startFallbackPolling();
        window.__messagesSocketTransport = state.socket && state.socket.io && state.socket.io.engine && state.socket.io.engine.transport ? state.socket.io.engine.transport.name : '';
        window.__messagesJoined = state.joined ? 'true' : 'false';
        refreshConversationStatus();
        joinRoom();
        if (!state.presenceHeartbeat) {
          state.presenceHeartbeat = window.setInterval(() => {
            if (state.socket && state.socket.connected) {
              state.socket.emit('presence:ping');
            }
          }, 60000);
        }
      });

      state.socket.on('disconnect', () => {
        state.connected = false;
        state.joined = false;
        window.__messagesJoined = 'false';
        if (state.presenceHeartbeat) {
          window.clearInterval(state.presenceHeartbeat);
          state.presenceHeartbeat = null;
        }
        refreshConversationStatus();
        startFallbackPolling();
      });

      state.socket.on('reconnect_attempt', () => {
        state.reconnecting = true;
        refreshConversationStatus();
      });

      state.socket.on('reconnect', () => {
        state.reconnecting = false;
        window.__messagesSocketTransport = state.socket && state.socket.io && state.socket.io.engine && state.socket.io.engine.transport ? state.socket.io.engine.transport.name : '';
        window.__messagesJoined = state.joined ? 'true' : 'false';
        refreshConversationStatus();
        joinRoom();
      });

      state.socket.on('connect_error', () => {
        state.connected = false;
        state.reconnecting = true;
        refreshConversationStatus();
        startFallbackPolling();
      });

      state.socket.on('messaging:joined', (payload) => {
        if (!payload || String(payload.conversation_id) !== String(conversationId)) return;
        state.joined = true;
        window.__messagesJoined = 'true';
        // Let a first send use the just-returned connection before catch-up.
        window.setTimeout(syncMessages, 650);
        refreshConversationStatus();
      });

      state.socket.on('messaging:new_message', (payload) => {
        if (!payload || !payload.message) return;
        window.__messagesDiagnostics.newMessageEvents += 1;
        window.__messagesDiagnostics.lastNewMessageConversationMatch =
          String((payload.message && payload.message.conversation_id) || '') === String(conversationId);
        try {
          reconcileMessage(payload.message);
          window.__messagesDiagnostics.lastRenderResult = 'rendered';
          window.__messagesDiagnostics.lastRenderedMessageId = String(payload.message.id || '');
        } catch (error) {
          window.__messagesDiagnostics.lastRenderResult = 'error';
          console.error('messages:new_message handler failed', {
            name: error && error.name ? error.name : '',
            message: error && error.message ? error.message : '',
          });
        }
      });

      state.socket.on('messaging:message_delivered', (payload) => {
        if (!payload || String(payload.conversation_id) !== String(conversationId)) return;
        const node = findMessageById(payload.message_id);
        if (node) updateBubbleStatus(node, 'delivered');
      });

      state.socket.on('messaging:message_read', (payload) => {
        if (!payload || String(payload.conversation_id) !== String(conversationId)) return;
        const node = findMessageById(payload.until_message_id);
        if (node) updateBubbleStatus(node, 'read');
      });

      state.socket.on('messaging:typing', (payload) => {
        if (!payload || String(payload.conversation_id) !== String(conversationId)) return;
        if (String(payload.user_id) === String(ownUserId)) return;
        lastTypingSignal = Date.now();
        displayTyping(payload.is_typing);
      });

      state.socket.on('messaging:removed', payload => findMessageById(payload.id)?.remove());
      state.socket.on('messaging:presence', (payload) => {
        if (!payload || String(payload.user_id) === String(ownUserId)) return;
        setPresence(payload);
      });
    }

    function maybeAckDelivered(messageId) {
      if (!state.socket || !state.socket.connected) return;
      state.socket.emit('messaging:delivered', {
        conversation_id: conversationId,
        message_id: messageId,
      });
    }

    let readTimer;
    function maybeAckRead(messageId) {
      const id = Number(messageId);
      if (document.visibilityState !== 'visible' || !Number.isSafeInteger(id) || id <= lastRead) return;
      lastRead = id;
      clearTimeout(readTimer);
      readTimer = setTimeout(async () => {
        if (state.socket?.connected && state.joined) {
          const ack = await new Promise(resolve => {
            const timer = setTimeout(() => resolve(null), 5000);
            state.socket.emit('messaging:thread_seen', {
              conversation_id: conversationId, recipient, until_message_id: id
            }, response => { clearTimeout(timer); resolve(response); });
          });
          if (ack?.ok || lastRead > id) return;
        }
        try {
          const result = await post(endpointBase + '/' + conversationId + '/read', {until_message_id:id});
          if (!result.ok && lastRead === id) lastRead = 0;
        } catch (_) { if (lastRead === id) lastRead = 0; }
      }, 180);
    }

    let typingStart, typingSent = false;
    function emitTyping(isTyping) {
      if (!isTyping) {
        clearTimeout(typingStart);
        if (!typingSent) return;
      }
      typingSent = isTyping;
      if (!state.socket?.connected || !state.joined) {
        post(endpointBase + '/' + conversationId + '/typing', {is_typing:isTyping}).catch(() => {});
        return;
      }
      state.socket.emit('messaging:typing', { conversation_id: conversationId, is_typing: isTyping });
    }

    input?.addEventListener('input', () => {
      store("setItem", draftKey, input.value);
      if (state.typingTimer) clearTimeout(state.typingTimer);
      if ((!state.typingActive || Date.now() - (state.typingPulse || 0) > 2000) && input.value.trim()) {
        state.typingPulse = Date.now();
        state.typingActive = true;
        typingStart = setTimeout(() => emitTyping(true), 250);
      }
      state.typingTimer = window.setTimeout(() => {
        state.typingActive = false;
        emitTyping(false);
      }, 2400);
    });

    input?.addEventListener('blur', () => {
      state.typingActive = false;
      emitTyping(false);
    });

    window.addEventListener('beforeunload', () => {
      state.typingActive = false;
      emitTyping(false);
      leaveRoom();
    });

    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') {
        const lastMessage = list.querySelector('[data-testid="message-item"]:last-child');
        const lastMessageId = lastMessage ? lastMessage.dataset.messageId : '';
        syncMessages();
        if (lastMessageId && !lastMessage.classList.contains('message-bubble--outgoing')) maybeAckRead(lastMessageId);
      }
    });

    async function sendText(body) {
      const socket = state.socket;
      if (socket?.connected && state.joined) {
        window.__messagesLastSendMode = 'socket';
        const ack = await new Promise(resolve => {
          const timer = setTimeout(() => resolve(null), 3000);
          socket.emit('messaging:thread_text', body, response => {
            clearTimeout(timer);
            resolve(response);
          });
        });
        if (ack && !ack.retry_http) return ack;
      }
      // Reuse the same request key if a reply was lost after commit.
      window.__messagesLastSendMode = 'http';
      return post(endpointBase + '/send', body);
    }

    form?.addEventListener('submit', async (event) => {
      event.preventDefault();
      const content = input.value.trim();
      if (!content) return;

      state.typingActive = false;
      emitTyping(false);

      const clientRequestId = retry && retry.content === content ? retry.id : uuid();
      const optimistic = findPendingByClientId(clientRequestId) || appendOptimisticMessage(clientRequestId, content);
      updateBubbleStatus(optimistic, 'pending');
      qs('[data-testid="thread-empty"]', list)?.remove();
      input.value = '';
      store('removeItem', draftKey);
      report('');
      const button = qs('[data-testid="message-send"]', form);
      button.disabled = true;
      try {
        const result = await sendText({
          conversation_id: conversationId,
          recipient, content, idempotency_key: clientRequestId, message_type: 'text', reply_to_id: form.elements.reply_to_id?.value || null,
        });
        if (!result.ok || !result.message) throw new Error(result.error || 'Message could not be sent.');
        reconcileMessage(result.message);
        form.querySelector("#chat-reply-cancel")?.click();
        retry = null;
      } catch (error) {
        updateBubbleStatus(optimistic, 'failed');
        retry = {content, id:clientRequestId};
        report(error.message || 'Could not send. Please try again.');
        if (!input.value) { input.value = content; store('setItem', draftKey, content); }
      } finally { button.disabled = false; }

    });

    document.querySelectorAll('[data-action="call"]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const callType = btn.dataset.callType || 'voice';
        btn.disabled = true;
        try {
          const res = await fetch('/api/calls/create', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': getCsrfToken(shell) },
            body: JSON.stringify({ callee_id: Number(shell.dataset.recipientId || 0), call_type: callType }),
          });
          const data = await res.json();
          if (data.ok && data.call_id) {
            window.location.href = `/calls/active/${data.call_id}`;
          } else {
            alert(data.error || 'Unable to start call.');
            btn.disabled = false;
          }
        } catch (error) {
          alert('Unable to start call.');
          btn.disabled = false;
        }
      });
    });

    document.querySelectorAll('[data-action="archive"], [data-action="mute"], [data-action="pin"]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const verb = btn.dataset.action;
        btn.disabled = true;
        try {
          const result = await post(`${endpointBase}/conversation/${conversationId}/${verb}`, verb === 'mute' ? { minutes: 60 } : {});
          if (result && result.ok) {
            window.location.reload();
          } else {
            alert(result && result.error ? result.error : 'Action failed.');
            btn.disabled = false;
          }
        } catch (error) {
          alert('Action failed.');
          btn.disabled = false;
        }
      });
    });

    const saved = store("getItem", draftKey);
    if (saved && !input.value.trim()) {
      input.value = saved;
    }

    startFallbackPolling();
    ensureSocket();
    if (state.socket) {
      state.socket.connect();
    } else {
      startFallbackPolling();
      refreshConversationStatus();
    }
    refreshConversationStatus();
  }

  function initInbox() {
    const newChat = qs('.new-chat');
    if (newChat && location.hash === '#friend-contacts') newChat.open = true;
    const box = qs('[data-testid="conversation-list"]');
    if (!box) return;
    const search = qs('[data-testid="conversation-search"]');
    search?.addEventListener('input', () => {
      if (search.value.length === 0) return;
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { initThread(); initInbox(); }, { once: true });
  } else {
    initThread();
    initInbox();
  }
})();
