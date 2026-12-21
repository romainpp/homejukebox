/* HomeJukebox — frontend logic (vanilla JS, no build step) */
'use strict';

// ---------------------------------------------------------------------------
// API helper
// ---------------------------------------------------------------------------

const API = {
  async get(path) {
    const res = await fetch(path);
    return API._parse(res);
  },
  async post(path, body) {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    });
    return API._parse(res);
  },
  async _parse(res) {
    let data = null;
    try { data = await res.json(); } catch (e) { /* non-JSON */ }
    if (!res.ok) {
      const detail = data && data.detail ? data.detail : `HTTP ${res.status}`;
      throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
    }
    return data;
  },
};

// ---------------------------------------------------------------------------
// Global state
// ---------------------------------------------------------------------------

const state = {
  nowPlaying: null,
  queue: [],
  queueTotal: 0,
  volume: 30,
  muted: false,
  connected: false,
  room: null,
  pollTimer: null,
  seekDragging: false,
  volumeDragging: false,
  // Browse state
  browseStack: [],       // [{ categoryId, parentId, title }]
  browseData: null,      // current browse result
  browseStart: 0,
  // Search state
  searchTimer: null,
};

// ---------------------------------------------------------------------------
// DOM helpers
// ---------------------------------------------------------------------------

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

function el(tag, className, text) {
  const e = document.createElement(tag);
  if (className) e.className = className;
  if (text !== undefined) e.textContent = text;
  return e;
}

function showToast(message, type = '') {
  const toast = $('#toast');
  toast.textContent = message;
  toast.className = `toast ${type}`;
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.add('hidden'), 3000);
}

function confirmDialog(message) {
  return new Promise((resolve) => {
    const overlay = $('#confirm-dialog');
    $('#confirm-message').textContent = message;
    overlay.classList.remove('hidden');
    const cleanup = () => {
      overlay.classList.add('hidden');
      $('#confirm-ok').onclick = null;
      $('#confirm-cancel').onclick = null;
    };
    $('#confirm-ok').onclick = () => { cleanup(); resolve(true); };
    $('#confirm-cancel').onclick = () => { cleanup(); resolve(false); };
  });
}

function formatTime(seconds) {
  if (!seconds && seconds !== 0) return '0:00';
  const s = Math.max(0, Math.floor(seconds));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${r.toString().padStart(2, '0')}`;
}

function parseDuration(str) {
  // Sonos returns "0:03:24" or "0:03:24.000" — parse to seconds.
  if (!str) return 0;
  const parts = str.split(':').map(Number);
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return 0;
}

// ---------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------

function navigate(viewName) {
  $$('.view').forEach((v) => v.classList.remove('active'));
  $(`#view-${viewName}`).classList.add('active');
  $$('.nav-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset.nav === viewName);
  });

  if (viewName === 'queue') loadQueue();
  if (viewName === 'browse' && state.browseStack.length === 0) loadCategories();
  if (viewName === 'now-playing') { refreshNowPlaying(); loadUpNext(); loadSpeakers(); }
}

document.addEventListener('click', (e) => {
  const navBtn = e.target.closest('[data-nav]');
  if (navBtn) navigate(navBtn.dataset.nav);
});

// ---------------------------------------------------------------------------
// Connection status
// ---------------------------------------------------------------------------

async function checkStatus() {
  try {
    const s = await API.get('/api/status');
    state.connected = s.connected;
    state.room = s.room;
    $('#app-version').textContent = s.version
      ? `v${s.version}${s.git_sha && s.git_sha !== 'dev' ? ' · ' + s.git_sha : ''}`
      : '';
    updateConnectionBanner();
    if (s.connected) {
      if (s.ip) $('#room-select').value = s.ip;
      $('#room-members').textContent = (s.members || []).join(' + ');
    }
    return s.connected;
  } catch (e) {
    state.connected = false;
    updateConnectionBanner();
    return false;
  }
}

function updateConnectionBanner() {
  const banner = $('#connection-banner');
  if (state.connected) {
    banner.classList.add('hidden');
  } else {
    banner.classList.remove('hidden');
    $('#connection-message').textContent =
      'Not connected to a Sonos speaker. Check that the app and Sonos are on the same network.';
  }
}

$('#btn-reconnect').addEventListener('click', async () => {
  showToast('Searching for Sonos speakers…');
  try {
    const r = await API.post('/api/reconnect');
    state.connected = true;
    state.room = r.room;
    updateConnectionBanner();
    loadSpeakers();
    showToast(`Connected to ${r.room}`, 'success');
    refreshNowPlaying();
  } catch (e) {
    showToast(e.message, 'error');
  }
});

// ---------------------------------------------------------------------------
// Speaker / group selector
// ---------------------------------------------------------------------------

async function loadSpeakers() {
  try {
    const data = await API.get('/api/speakers');
    const sel = $('#room-select');
    sel.innerHTML = '';
    (data.targets || []).forEach((t) => {
      const opt = document.createElement('option');
      opt.value = t.ip;
      const count = (t.members || []).length;
      opt.textContent = t.is_group ? `${t.name} +${count - 1}` : t.name;
      opt.title = (t.members || []).join(' + ');
      sel.appendChild(opt);
    });
    if (data.current_ip) sel.value = data.current_ip;
  } catch (e) { /* keep existing options */ }
}

$('#room-select').addEventListener('change', async (e) => {
  const ip = e.target.value;
  if (!ip) return;
  try {
    await API.post('/api/speakers/select', { ip });
    showToast('Speaker switched', 'success');
    await checkStatus();
    refreshNowPlaying();
    refreshVolume();
    loadUpNext();
    if ($('#view-queue').classList.contains('active')) loadQueue();
  } catch (err) {
    showToast(err.message, 'error');
  }
});

// ---------------------------------------------------------------------------
// Now Playing
// ---------------------------------------------------------------------------

async function refreshNowPlaying() {
  if (!state.connected) return;
  try {
    const np = await API.get('/api/now-playing');
    state.nowPlaying = np;
    renderNowPlaying(np);

    // Sync seek bar unless the user is dragging it.
    if (!state.seekDragging) {
      const pos = parseDuration(np.position);
      const dur = parseDuration(np.duration);
      if (dur > 0) {
        $('#seek-bar').max = dur;
        $('#seek-bar').value = pos;
        $('#seek-position').textContent = formatTime(pos);
        $('#seek-duration').textContent = formatTime(dur);
      }
    }

    // Update play/pause button.
    const isPlaying = np.state === 'PLAYING';
    $('#btn-play-pause').textContent = isPlaying ? '⏸' : '▶';

    const stateBadge = $('#np-state');
    stateBadge.textContent = np.state || '';
    stateBadge.classList.toggle('playing', isPlaying);
  } catch (e) {
    // Silently ignore transient errors during polling.
    console.warn('now-playing poll failed:', e.message);
  }
}

function renderNowPlaying(np) {
  $('#np-title').textContent = np.title || 'Nothing playing';
  $('#np-artist').textContent = np.artist || '';
  $('#np-album').textContent = np.album || '';

  const art = $('#np-album-art');
  const placeholder = $('#np-album-art-placeholder');
  if (np.album_art) {
    art.src = np.album_art;
    art.style.display = '';
    placeholder.style.display = 'none';
  } else {
    art.style.display = 'none';
    placeholder.style.display = 'flex';
  }
}

async function loadUpNext() {
  if (!state.connected) return;
  try {
    const q = await API.get('/api/queue?limit=5');
    renderTrackList($('#up-next-list'), q.items || [], {
      showIndex: false,
      showAdd: false,
      showPlayNow: true,
      showRemove: false,
      onPlayNow: (item) => playQueueIndex(item.queue_index),
      emptyText: 'Queue is empty. Browse or search to add music!',
    });
  } catch (e) { /* ignore */ }
}

// --- Transport controls ---

async function control(action) {
  try {
    await API.post(`/api/control/${action}`);
    // Refresh quickly after a control action.
    setTimeout(refreshNowPlaying, 300);
    setTimeout(loadUpNext, 500);
  } catch (e) {
    showToast(e.message, 'error');
  }
}

$('#btn-play-pause').addEventListener('click', () => control('play-pause'));
$('#btn-next').addEventListener('click', () => control('next'));
$('#btn-prev').addEventListener('click', () => control('previous'));
$('#btn-stop').addEventListener('click', () => control('stop'));

// --- Seek bar ---

const seekBar = $('#seek-bar');
seekBar.addEventListener('input', () => {
  state.seekDragging = true;
  $('#seek-position').textContent = formatTime(Number(seekBar.value));
});
seekBar.addEventListener('change', async () => {
  const pos = Number(seekBar.value);
  state.seekDragging = false;
  const h = Math.floor(pos / 3600);
  const m = Math.floor((pos % 3600) / 60);
  const s = Math.floor(pos % 60);
  const position = `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
  try {
    await API.post('/api/control/seek', { position });
  } catch (e) {
    showToast(e.message, 'error');
  }
});

// --- Volume ---

async function refreshVolume() {
  if (!state.connected) return;
  try {
    const v = await API.get('/api/volume');
    state.volume = v.volume;
    state.muted = v.muted;
    if (!state.volumeDragging) {
      $('#volume-bar').value = v.volume;
      $('#volume-label').textContent = v.volume;
    }
    $('#btn-mute').textContent = v.muted ? '🔇' : '🔊';
  } catch (e) { /* ignore */ }
}

const volumeBar = $('#volume-bar');
volumeBar.addEventListener('input', () => {
  state.volumeDragging = true;
  $('#volume-label').textContent = volumeBar.value;
});
volumeBar.addEventListener('change', async () => {
  state.volumeDragging = false;
  const vol = Number(volumeBar.value);
  try {
    await API.post('/api/control/volume', { volume: vol });
    state.volume = vol;
  } catch (e) {
    showToast(e.message, 'error');
  }
});

$('#btn-mute').addEventListener('click', async () => {
  try {
    await API.post('/api/control/mute', { muted: !state.muted });
    state.muted = !state.muted;
    $('#btn-mute').textContent = state.muted ? '🔇' : '🔊';
  } catch (e) {
    showToast(e.message, 'error');
  }
});

// ---------------------------------------------------------------------------
// Queue
// ---------------------------------------------------------------------------

async function loadQueue() {
  if (!state.connected) return;
  try {
    const q = await API.get('/api/queue?limit=200');
    state.queue = q.items || [];
    state.queueTotal = q.total || state.queue.length;
    $('#queue-count').textContent =
      `${state.queueTotal} track${state.queueTotal === 1 ? '' : 's'} in queue`;
    renderTrackList($('#queue-list'), state.queue, {
      showIndex: true,
      showAdd: false,
      showPlayNow: true,
      showRemove: true,
      onPlayNow: (item) => playQueueIndex(item.queue_index),
      onRemove: (item) => removeFromQueue(item.queue_index),
      emptyText: 'Queue is empty. Browse or search to add music!',
      nowPlayingUri: state.nowPlaying ? state.nowPlaying.uri : null,
    });
  } catch (e) {
    showToast(e.message, 'error');
  }
}

async function playQueueIndex(index) {
  try {
    await API.post('/api/control/play-queue-index', { index });
    showToast('Playing…', 'success');
    setTimeout(refreshNowPlaying, 500);
    setTimeout(loadQueue, 800);
  } catch (e) {
    showToast(e.message, 'error');
  }
}

async function removeFromQueue(index) {
  try {
    await API.post('/api/queue/remove', { index });
    showToast('Removed from queue', 'success');
    loadQueue();
    loadUpNext();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

$('#btn-refresh-queue').addEventListener('click', loadQueue);

$('#btn-clear-queue').addEventListener('click', async () => {
  const ok = await confirmDialog('Clear the entire queue? This cannot be undone.');
  if (!ok) return;
  try {
    await API.post('/api/queue/clear');
    showToast('Queue cleared', 'success');
    loadQueue();
    loadUpNext();
  } catch (e) {
    showToast(e.message, 'error');
  }
});

// ---------------------------------------------------------------------------
// Generic track list renderer
// ---------------------------------------------------------------------------

function renderTrackList(container, items, opts = {}) {
  container.innerHTML = '';
  const {
    showIndex = false,
    showAdd = true,
    showPlayNow = false,
    showRemove = false,
    onAdd = null,
    onPlayNow = null,
    onRemove = null,
    onTap = null,
    emptyText = 'Nothing here.',
    nowPlayingUri = null,
  } = opts;

  if (!items || items.length === 0) {
    const li = el('li', 'empty-state');
    li.innerHTML = `<span class="big">🎵</span>${emptyText}`;
    container.appendChild(li);
    return;
  }

  items.forEach((item) => {
    const li = el('li', 'track-item');
    if (nowPlayingUri && item.uri === nowPlayingUri) {
      li.classList.add('playing-now');
    }

    // Artwork
    const art = el('div', 'track-item-art');
    if (item.album_art) {
      const img = document.createElement('img');
      img.src = item.album_art;
      img.loading = 'lazy';
      img.onerror = () => { img.remove(); art.textContent = item.is_container ? '📁' : '🎵'; };
      art.appendChild(img);
    } else {
      art.textContent = item.is_container ? '📁' : '🎵';
    }
    li.appendChild(art);

    // Index (queue view)
    if (showIndex && item.queue_index !== undefined) {
      li.appendChild(el('span', 'queue-index', String(item.queue_index + 1)));
    }

    // Info
    const info = el('div', 'track-item-info');
    info.appendChild(el('div', 'track-item-title', item.title || 'Unknown'));
    const subParts = [item.artist, item.album].filter(Boolean);
    if (item.category) subParts.push(item.category);
    const sub = subParts.join(' — ');
    if (sub) info.appendChild(el('div', 'track-item-sub', sub));
    li.appendChild(info);

    // Actions
    const actions = el('div', 'track-item-actions');

    if (showPlayNow && item.is_track && onPlayNow) {
      const btn = el('button', 'btn btn-play-now', '▶');
      btn.title = 'Play now';
      btn.addEventListener('click', (e) => { e.stopPropagation(); onPlayNow(item); });
      actions.appendChild(btn);
    }

    if (showAdd && onAdd) {
      const btn = el('button', 'btn btn-add', '+');
      btn.title = item.is_container ? 'Add all to queue' : 'Add to queue';
      btn.addEventListener('click', (e) => { e.stopPropagation(); onAdd(item); });
      actions.appendChild(btn);
    }

    if (showRemove && onRemove) {
      const btn = el('button', 'btn btn-remove', '✕');
      btn.title = 'Remove from queue';
      btn.addEventListener('click', (e) => { e.stopPropagation(); onRemove(item); });
      actions.appendChild(btn);
    }

    if (actions.children.length > 0) li.appendChild(actions);

    // Tap on the row itself: drill into containers, or call onTap for tracks.
    li.addEventListener('click', () => {
      if (item.is_container && opts.onContainerTap) {
        opts.onContainerTap(item);
      } else if (onTap) {
        onTap(item);
      }
    });

    container.appendChild(li);
  });
}

// ---------------------------------------------------------------------------
// Browse
// ---------------------------------------------------------------------------

async function loadCategories() {
  const container = $('#browse-list');
  container.innerHTML = '';
  $('#browse-title').textContent = 'Browse';
  $('#btn-browse-back').classList.add('hidden');
  $('#browse-breadcrumb').innerHTML = '';
  $('#btn-browse-more').classList.add('hidden');

  try {
    const data = await API.get('/api/categories');
    const quick = data.categories.filter((c) => c.id === 'favorites' || c.id === 'sonos_playlists');
    const library = data.categories.filter((c) => c.id !== 'favorites' && c.id !== 'sonos_playlists');

    const addSection = (title, cats) => {
      if (!cats.length) return;
      const li = el('li');
      li.style.listStyle = 'none';
      li.appendChild(el('div', 'browse-section-title', title));
      const grid = el('div', 'category-grid');
      cats.forEach((cat) => {
        const card = el('div', 'category-card');
        card.appendChild(el('span', 'cat-icon', cat.icon));
        card.appendChild(el('span', 'cat-label', cat.label));
        if (cat.hint) card.appendChild(el('span', 'cat-hint', cat.hint));
        card.addEventListener('click', () => {
          state.browseStack = [{ categoryId: cat.id, parentId: null, title: cat.label }];
          browseCategory(cat.id, null, cat.label);
        });
        grid.appendChild(card);
      });
      li.appendChild(grid);
      container.appendChild(li);
    };

    addSection('Quick picks — streaming & favorites', quick);
    addSection('Music library', library);
  } catch (e) {
    showToast(e.message, 'error');
  }
}

async function browseCategory(categoryId, parentId, title, start = 0, append = false) {
  const container = $('#browse-list');
  const loading = $('#browse-loading');
  loading.classList.remove('hidden');
  $('#btn-browse-more').classList.add('hidden');

  if (!append) container.innerHTML = '';

  try {
    const params = new URLSearchParams({ start: String(start), limit: '100' });
    if (parentId) params.set('parent_id', parentId);
    const data = await API.get(`/api/browse/${categoryId}?${params}`);

    state.browseData = data;
    state.browseStart = start + (data.returned || 0);
    $('#browse-title').textContent = title;

    renderBrowseItems(data.items || [], append);
    renderBreadcrumb();

    // "Load more" button
    const hasMore = (data.start + data.returned) < data.total;
    $('#btn-browse-more').classList.toggle('hidden', !hasMore);
    $('#btn-browse-back').classList.toggle('hidden', state.browseStack.length <= 1);
  } catch (e) {
    showToast(e.message, 'error');
  } finally {
    loading.classList.add('hidden');
  }
}

function renderBrowseItems(items, append = false) {
  const container = $('#browse-list');
  if (!append) container.innerHTML = '';

  if (items.length === 0 && !append) {
    const li = el('li', 'empty-state');
    const top = state.browseStack[0];
    const isQuickPick = top && state.browseStack.length === 1 &&
      (top.categoryId === 'favorites' || top.categoryId === 'sonos_playlists');
    if (isQuickPick && top.categoryId === 'favorites') {
      li.innerHTML = '<span class="big">⭐</span>No favorites yet.<br>' +
        'Heart tracks or albums in the Sonos app (Apple Music, Qobuz, Tidal…) ' +
        'and they will appear here for your guests.';
    } else if (isQuickPick) {
      li.innerHTML = '<span class="big">📻</span>No Sonos playlists yet.<br>' +
        'Build a playlist in the Sonos app from any music service ' +
        'and it will appear here.';
    } else {
      li.innerHTML = '<span class="big">📭</span>Nothing found here.';
    }
    container.appendChild(li);
    return;
  }

  items.forEach((item) => {
    const li = el('li', 'track-item');

    // Artwork
    const art = el('div', 'track-item-art');
    if (item.album_art) {
      const img = document.createElement('img');
      img.src = item.album_art;
      img.loading = 'lazy';
      img.onerror = () => { img.remove(); art.textContent = item.is_container ? '📁' : '🎵'; };
      art.appendChild(img);
    } else {
      art.textContent = item.is_container ? '📁' : '🎵';
    }
    li.appendChild(art);

    // Info
    const info = el('div', 'track-item-info');
    info.appendChild(el('div', 'track-item-title', item.title || 'Unknown'));
    const sub = [item.artist, item.album].filter(Boolean).join(' — ');
    if (sub) info.appendChild(el('div', 'track-item-sub', sub));
    li.appendChild(info);

    // Actions: play now + add to queue
    const actions = el('div', 'track-item-actions');
    const btnPlay = el('button', 'btn btn-play-now', '▶');
    btnPlay.title = item.is_container ? 'Play all now' : 'Play now';
    btnPlay.addEventListener('click', async (e) => {
      e.stopPropagation();
      await addToQueue(item, true);
    });
    actions.appendChild(btnPlay);
    const btnAdd = el('button', 'btn btn-add', '+');
    btnAdd.title = item.is_container ? 'Add all to queue' : 'Add to queue';
    btnAdd.addEventListener('click', async (e) => {
      e.stopPropagation();
      await addToQueue(item);
    });
    actions.appendChild(btnAdd);
    li.appendChild(actions);

    // Tap row: drill into containers
    li.addEventListener('click', () => {
      if (item.is_container) {
        const catId = state.browseStack[state.browseStack.length - 1].categoryId;
        state.browseStack.push({
          categoryId: catId,
          parentId: item.item_id,
          title: item.title,
        });
        browseCategory(catId, item.item_id, item.title);
      }
    });

    container.appendChild(li);
  });
}

function renderBreadcrumb() {
  const bc = $('#browse-breadcrumb');
  bc.innerHTML = '';
  state.browseStack.forEach((level, i) => {
    if (i > 0) bc.appendChild(el('span', 'sep', '›'));
    const span = el('span', '', level.title);
    span.addEventListener('click', () => {
      state.browseStack = state.browseStack.slice(0, i + 1);
      const last = state.browseStack[state.browseStack.length - 1];
      if (i === 0) {
        loadCategories();
      } else {
        browseCategory(last.categoryId, last.parentId, last.title);
      }
    });
    bc.appendChild(span);
  });
}

$('#btn-browse-back').addEventListener('click', () => {
  if (state.browseStack.length <= 1) {
    state.browseStack = [];
    loadCategories();
    return;
  }
  state.browseStack.pop();
  const last = state.browseStack[state.browseStack.length - 1];
  browseCategory(last.categoryId, last.parentId, last.title);
});

$('#btn-browse-more').addEventListener('click', () => {
  const last = state.browseStack[state.browseStack.length - 1];
  if (!last) return;
  browseCategory(last.categoryId, last.parentId, last.title, state.browseStart, true);
});

// ---------------------------------------------------------------------------
// Add to queue
// ---------------------------------------------------------------------------

async function addToQueue(item, playNow = false) {
  try {
    const body = {
      item_id: item.item_id,
      is_container: !!item.is_container,
      play: playNow,
    };
    const result = await API.post('/api/queue/add', body);
    const added = result.added || 1;
    if (playNow) {
      showToast('Playing…', 'success');
      setTimeout(refreshNowPlaying, 600);
      setTimeout(loadUpNext, 900);
    } else {
      showToast(
        added > 1 ? `Added ${added} tracks to queue` : 'Added to queue',
        'success'
      );
      loadUpNext();
    }
    if ($('#view-queue').classList.contains('active')) loadQueue();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

const searchInput = $('#search-input');
searchInput.addEventListener('input', () => {
  clearTimeout(state.searchTimer);
  const q = searchInput.value.trim();
  if (q.length < 2) {
    $('#search-results').innerHTML = '';
    return;
  }
  state.searchTimer = setTimeout(() => performSearch(q), 400);
});

$('#search-category').addEventListener('change', () => {
  const q = searchInput.value.trim();
  if (q.length >= 2) performSearch(q);
});

async function performSearch(q) {
  const category = $('#search-category').value;
  const container = $('#search-results');
  const loading = $('#search-loading');
  loading.classList.remove('hidden');
  container.innerHTML = '';

  try {
    const data = await API.get(
      `/api/search?q=${encodeURIComponent(q)}&category=${category}&limit=50`
    );
    renderTrackList(container, data.items || [], {
      showAdd: true,
      showPlayNow: true,
      onAdd: (item) => addToQueue(item),
      onPlayNow: (item) => addToQueue(item, true),
      onContainerTap: (item) => {
        // Drill into a search result container via browse.
        const catId = category === 'albums' ? 'albums' : category === 'artists' ? 'artists' : 'tracks';
        state.browseStack = [{ categoryId: catId, parentId: null, title: 'Search' }];
        state.browseStack.push({
          categoryId: catId,
          parentId: item.item_id,
          title: item.title,
        });
        navigate('browse');
        browseCategory(catId, item.item_id, item.title);
      },
      emptyText: `No results for "${q}".`,
    });
    if (data.errors && data.errors.length && (!data.items || data.items.length === 0)) {
      showToast(data.errors[0], 'error');
    }
  } catch (e) {
    showToast(e.message, 'error');
  } finally {
    loading.classList.add('hidden');
  }
}

// ---------------------------------------------------------------------------
// Polling
// ---------------------------------------------------------------------------

function startPolling() {
  stopPolling();
  state.pollTimer = setInterval(async () => {
    if (!state.connected) {
      const ok = await checkStatus();
      if (ok) { refreshNowPlaying(); refreshVolume(); }
      return;
    }
    refreshNowPlaying();
    // Volume less frequently — every other poll.
    if (Math.random() < 0.5) refreshVolume();
  }, 5000);
}

function stopPolling() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  state.pollTimer = null;
}

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

async function init() {
  const ok = await checkStatus();
  if (ok) {
    refreshNowPlaying();
    refreshVolume();
    loadUpNext();
    loadSpeakers();
  }
  startPolling();

  // Re-check connection when the tab becomes visible again.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      checkStatus().then((connected) => {
        if (connected) { refreshNowPlaying(); refreshVolume(); }
      });
    }
  });
}

init();
