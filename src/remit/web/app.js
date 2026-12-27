// The screens. Every sentence on them comes from words.json.
import { call, el, follow, money, payAddress, toPaise } from '/web/lib.js';

const LANGUAGES = [['en', 'English'], ['hi', 'हिन्दी'], ['te', 'తెలుగు']];
const ERRORS = {
  join_failed: 'w_err_join', offer_closed: 'w_err_offer_closed',
  not_ready: 'w_err_not_ready', not_allowed: 'w_err_not_allowed',
  too_fast: 'w_err_too_fast', invalid: 'w_err_invalid', too_large: 'w_err_invalid',
};
const CLOSED_OFFER = { expired: 'w_expired', rejected: 'w_rejected' };
const REASONS = {
  needs_tax_certificate: 'w_reason_tax', checking_delivery: 'w_reason_delivery',
  promised_friday: 'w_reason_friday', damaged_goods: 'w_reason_damaged',
};
const STATES = {
  OPEN: 'w_state_open', LINK_ISSUED: 'w_state_link', PAID_PENDING_POSTING: 'w_state_paid',
  ESCALATED: 'w_people_title', CLOSED: 'w_settled_short',
};

// When this tab had a code sent: the time, then four digits standing for the link. Never the link.
const CODE_ASKED = 'remit.code-asked';
const CODE_MS = 10 * 60_000; // how long the server lets a code live
const LANGUAGE = 'remit.language'; // the language last chosen on this device: en, hi or te

const state = {
  words: null, lang: 'en', me: null, bills: [], billId: null, data: null,
  welcome: false, view: 'room', talk: false, offline: false, notice: null,
};
const drafts = new Map();
const busy = new Set();
const stale = new Set(); // ids of open offers that no longer hold, as their bill changed
const tabs = new BroadcastChannel('remit'); // this app's other tabs
let ui = null; // the parts of the bill screen that updates redraw
let stream = null;
let running = null;
let again = false;
let expiry, retry;
let epoch = 0; // raised on sign-out, so a late reply cannot put private data back

function t(key, values = {}) {
  return state.words[state.lang][key].replace(/\{(\w+)\}/g, (all, name) => values[name] ?? all);
}

function setLanguage(lang) {
  state.lang = lang;
  document.documentElement.lang = lang;
}

// Storage can be blocked, and then throws; the page works without it.
function stored(use) {
  try {
    return use();
  } catch (error) {
    console.warn('storage failed', error.name);
    return null;
  }
}

// A person's own press, as against a guess or what the server has saved.
function pickLanguage(lang) {
  setLanguage(lang);
  stored(() => localStorage.setItem(LANGUAGE, lang));
}

// Tells one link's code from another's: too few digits to give the link away.
function linkMark(invite) {
  const sum = [...invite].reduce((hash, char) => (hash * 31 + char.charCodeAt(0)) % 10_000, 0);
  return String(sum).padStart(4, '0');
}

function errorKey({ status, data }) {
  if (status === 0) return 'w_err_offline';
  const closed = data?.error === 'offer_closed' && CLOSED_OFFER[data.status];
  return closed || (ERRORS[data?.error] ?? 'w_err_try_again');
}

function button(key, label, onclick, kind = 'secondary', off = false) {
  // aria-disabled, not disabled: a disabled button would drop the keyboard focus.
  return el('button', {
    type: 'button', class: kind, 'data-focus': key, 'aria-disabled': off ? 'true' : null,
    onclick: () => off || onclick(),
  }, label);
}

// Redraw a slot only when its content changes, keeping the focus on the same control.
function paint(slot, signature, build) {
  const next = JSON.stringify(signature);
  if (slot.signature === next) return false;
  const held = slot.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
  slot.replaceChildren(...build().filter(Boolean));
  slot.signature = next;
  if (held !== null) {
    const same = [...slot.querySelectorAll('[data-focus]')].find((n) => n.dataset.focus === held);
    (same ?? slot).focus();
  }
  return true;
}

// On a short screen the card can start below the fold; its button must be in sight.
function showAction() {
  ui.next.querySelector('.primary, .go, .notice')?.scrollIntoView({ block: 'nearest' });
}

// Joining, welcome and signed out

function languageButtons(redraw) {
  return el('div', { class: 'languages', role: 'group', 'aria-label': t('w_language') },
    LANGUAGES.map(([id, name]) => el('button', {
      type: 'button', lang: id, 'aria-pressed': String(id === state.lang),
      'data-focus': id, onclick: () => redraw(id),
    }, name)));
}

function landing(redraw, ...content) {
  const held = document.activeElement?.dataset.focus;
  document.body.replaceChildren(el('main', { class: 'landing' },
    el('div', { class: 'brand' }, 'Remit'), languageButtons(redraw), content));
  ui = null;
  document.querySelector(`[data-focus="${CSS.escape(held ?? '')}"]`)?.focus();
}

function join(invite) {
  let code = '';
  let note = null;
  // Whether a code was sent, so the page may say so. A reload within its life keeps that code.
  const mark = linkMark(invite);
  const last = stored(() => sessionStorage.getItem(CODE_ASKED)) ?? '';
  let told = last.slice(-4) === mark && Date.now() - Number(last.slice(0, -4)) < CODE_MS;
  let sending = false;
  const redraw = (lang) => {
    pickLanguage(lang);
    draw();
  };
  async function send(repeat) {
    const asked = Date.now();
    const sent = await call('POST', '/api/join', { invite });
    if (sent.ok) {
      told = true;
      stored(() => sessionStorage.setItem(CODE_ASKED, `${asked}${mark}`));
    }
    note = sent.ok ? (repeat ? 'w_join_new_sent' : null) : errorKey(sent);
    draw();
  }
  async function confirm(event) {
    event.preventDefault();
    const digits = code.replace(/\s/g, '');
    if (sending) return;
    if (!/^\d{6}$/.test(digits)) {
      note = 'w_err_code';
      draw();
      return;
    }
    sending = true;
    const joined = await call('POST', '/api/join/confirm', { invite, code: digits });
    sending = false;
    if (!joined.ok) {
      note = errorKey(joined);
      draw();
      return;
    }
    // At once: another tab must not show the new person's bill with the old one's drafts.
    tabs.postMessage('signed-in');
    history.replaceState(null, '', '/');
    stored(() => sessionStorage.removeItem(CODE_ASKED));
    // Saved even when only guessed, so the app does not change language after joining.
    await call('PUT', '/api/me/language', { language: state.lang });
    state.welcome = true;
    await start();
  }
  function draw() {
    const input = el('input', {
      id: 'code', inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: 7,
      'data-focus': 'code', value: code, oninput: () => { code = input.value; },
    });
    landing(redraw,
      el('h1', null, t('w_join_title')),
      el('form', { class: 'sheet', onsubmit: confirm },
        told && el('p', null, t('w_join_sent')),
        el('label', { for: 'code' }, t('w_join_code')), input,
        note && el('p', { class: 'notice', role: 'alert' }, t(note)),
        el('button', { type: 'submit', class: 'primary', 'data-focus': 'confirm' },
          t('w_join_confirm')),
        button('again', t('w_join_again'), () => send(true))),
      el('p', { class: 'foot' }, t('w_join_no_app')));
  }
  draw();
  if (!told) send(false);
}

function row(label, value) {
  return el('div', { class: 'row' }, el('span', null, label), el('strong', null, value));
}

function welcome() {
  const data = state.data;
  const redraw = (lang) => chooseLanguage(lang);
  if (!data) {
    landing(redraw, el('p', null, t('w_no_bills')));
    return;
  }
  const seller = data.my_side === 'seller';
  const values = { company: data.other_company, bill: data.bill_id };
  const open = () => {
    state.welcome = false;
    render();
  };
  landing(redraw,
    el('h1', null, t(seller ? 'w_welcome_seller' : 'w_welcome_buyer', values)),
    el('div', { class: 'sheet' },
      row(t(seller ? 'w_you_unpaid' : 'w_they_unpaid'), money(data.outstanding_paise)),
      data.left_paise !== data.outstanding_paise && row(t('w_left'), money(data.left_paise))),
    button('open', t('w_open_bill'), open, 'primary'),
    el('p', { class: 'foot' }, t('w_join_no_app')));
}

function forget() {
  epoch += 1;
  stream?.stop();
  clearTimeout(expiry);
  clearTimeout(retry);
  Object.assign(state, { me: null, bills: [], billId: null, data: null, welcome: false });
  Object.assign(state, { view: 'room', talk: false, offline: false, notice: null });
  drafts.clear();
  busy.clear();
  stale.clear();
  stream = null;
  ui = null;
}

// A screen with no bill to show: a language press has nothing to save and only redraws it.
function unsigned(content) {
  const draw = () => landing((lang) => { pickLanguage(lang); draw(); }, ...content());
  draw();
}

function signedOut() {
  forget();
  unsigned(() => [el('h1', null, t('w_new_link_title')), el('p', null, t('w_new_link_text'))]);
}

// Loading and actions

async function start() {
  const mine = epoch;
  const me = await call('GET', '/api/me');
  if (mine !== epoch) return;
  if (me.status === 401) return signedOut();
  if (!me.ok) return troubled(me, start);
  state.me = me.data;
  setLanguage(me.data.language);
  await load();
}

function troubled(result, next) {
  clearTimeout(retry);
  retry = setTimeout(next, 3000);
  if (ui) {
    state.offline = true;
    render();
  } else {
    unsigned(() => [el('p', { role: 'alert' }, t(errorKey(result)))]);
  }
}

function connect() {
  stream?.stop();
  stream = null;
  if (!state.me || !state.billId) return;
  stream = follow(`/api/bills/${encodeURIComponent(state.billId)}/stream`, load, (lost) => {
    state.offline = lost;
    render();
  });
}

// One load at a time; a change during it asks for one more.
function load() {
  again = true;
  running ??= (async () => {
    try {
      while (again && state.me) {
        again = false;
        await fetchAll(epoch);
      }
    } finally {
      running = null;
    }
  })();
  return running;
}

async function fetchAll(mine) {
  const list = await call('GET', '/api/bills');
  if (mine !== epoch) return;
  if (list.status === 401) return signedOut();
  if (!list.ok) return troubled(list, load);
  state.bills = list.data;
  state.billId ??= (list.data.find((b) => b.waiting_for === 'you')
    ?? list.data.find((b) => b.state !== 'CLOSED') ?? list.data[0])?.bill_id ?? null;
  if (state.billId) {
    const bill = await call('GET', `/api/bills/${encodeURIComponent(state.billId)}`);
    if (mine !== epoch) return;
    if (bill.status === 401) return signedOut();
    if (!bill.ok) return troubled(bill, load);
    if (bill.data.bill_id !== state.billId) return;
    state.data = bill.data;
  }
  state.offline = false;
  if (!stream) connect(); // here, so a first load that only succeeds on a retry goes live too
  render();
}

// Run a request once at a time under `key`; a second press while it runs does nothing.
async function once(key, place, request) {
  if (busy.has(key)) return;
  const mine = epoch;
  const chosen = state.billId;
  busy.add(key);
  state.notice = null;
  render();
  const result = await request();
  if (mine !== epoch) return;
  if (result.status === 401) return signedOut();
  // A changed bill is said by the next step, in place of the offer's buttons.
  if (!result.ok && result.data?.error !== 'bill_changed' && chosen === state.billId) {
    state.notice = { place, key: errorKey(result) };
  }
  await load();
  busy.delete(key);
  render();
  return result;
}

async function chooseLanguage(lang) {
  pickLanguage(lang);
  render();
  const saved = await call('PUT', '/api/me/language', { language: lang });
  if (saved.status === 401) return signedOut();
  if (!saved.ok) {
    state.notice = { place: state.view === 'mine' ? 'mine' : 'room', key: errorKey(saved) };
  }
  render();
}

async function signOut() {
  const left = await call('POST', '/api/leave');
  if (left.ok || left.status === 401) {
    tabs.postMessage('signed-out');
    return signedOut();
  }
  state.notice = { place: 'mine', key: errorKey(left) };
  render();
}

function openView(view) {
  state.view = view;
  render();
  for (const log of [ui.talk, ui.private]) {
    log.scrollTop = log.atEnd === false ? log.top : log.scrollHeight;
  }
  showAction();
}

function openBill(billId) {
  state.notice = null;
  state.talk = false;
  state.view = 'room';
  if (billId !== state.billId) {
    state.billId = billId;
    load();
    connect();
  }
  render();
}

// The bill screen

function messageLog(label, empty) {
  const log = el('div', { class: 'log', role: 'log', 'aria-live': 'polite', 'aria-label': label,
    tabindex: 0 }, el('p', { class: 'empty' }, empty));
  log.addEventListener('scroll', () => {
    if (!log.clientHeight) return;
    log.top = log.scrollTop;
    log.atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  });
  return log;
}

// A box is rebuilt with its screen, so clear the one shown now, not the one sent from.
function clearBox(key) {
  drafts.delete(key);
  const box = document.querySelector(`[data-draft="${CSS.escape(key)}"]`);
  if (box) box.value = '';
}

function composer(billId, channel, label) {
  const key = `${billId}/${channel}`;
  const input = el('input', {
    'aria-label': label, placeholder: label, maxlength: 2000, autocomplete: 'off',
    'data-focus': `say-${channel}`, 'data-draft': key, value: drafts.get(key) ?? '',
    oninput: () => drafts.set(key, input.value),
  });
  const submit = (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    once(`send ${key}`, channel === 'room' ? 'room' : 'mine', async () => {
      const path = `/api/bills/${encodeURIComponent(billId)}/messages`;
      const sent = await call('POST', path, { channel, text });
      if (sent.ok && drafts.get(key)?.trim() === text) clearBox(key);
      return sent;
    });
  };
  return el('form', { class: 'composer', onsubmit: submit }, input,
    el('button', { type: 'submit', class: 'secondary' }, t('w_send')));
}

function limitForm(billId, label) {
  const key = `${billId}/limit`;
  const input = el('input', {
    id: 'limit', inputmode: 'decimal', autocomplete: 'off', 'data-focus': 'limit',
    'data-draft': key, value: drafts.get(key) ?? '', oninput: () => drafts.set(key, input.value),
  });
  const submit = async (event) => {
    event.preventDefault();
    const paise = toPaise(input.value);
    if (paise === null) {
      state.notice = { place: 'limit', key: 'w_limit_bad' };
      render();
      return;
    }
    const path = `/api/bills/${encodeURIComponent(billId)}/limit`;
    const saved = await once(key, 'limit', () => call('PUT', path, { paise }));
    if (!saved?.ok) return;
    clearBox(key);
    if (billId !== state.billId) return;
    state.notice = { place: 'limit', key: 'w_limit_saved' };
    render();
  };
  const current = el('strong');
  const form = el('form', { class: 'limits', onsubmit: submit },
    el('h3', null, t('w_limits')),
    el('div', { class: 'row' }, el('span', null, label), current),
    el('label', { for: 'limit' }, t('w_limit_new')),
    el('div', { class: 'composer' }, input,
      el('button', { type: 'submit', class: 'secondary' }, t('w_save'))),
    el('p', { class: 'muted' }, t('w_always_ask')));
  return { form, current };
}

function build(data, listed) {
  const billId = data.bill_id;
  const company = data.other_company;
  const seller = data.my_side === 'seller';
  const slot = (cls, attrs) => el('div', { class: cls, tabindex: -1, ...attrs });
  const picker = el('select', { 'aria-label': t('w_language'), 'data-focus': 'language',
    onchange: () => chooseLanguage(picker.value) },
  LANGUAGES.map(([id, name]) =>
    el('option', { value: id, lang: id, selected: id === state.lang }, name)));
  const wait = () => el('p', { class: 'muted wait' }, t('w_loading'));
  const parts = {
    banner: el('div', { class: 'banner', role: 'status' }),
    said: el('div', { class: 'said', 'aria-live': 'polite' }),
    tabs: el('nav', { class: 'tabs', 'aria-label': t('w_screens') }),
    list: slot('bills view'),
    head: el('header'),
    settled: slot('settled'),
    talk: messageLog(t('w_talk'), t('w_no_messages')),
    next: slot('next'),
    roomNotice: slot('notices'),
    private: messageLog(t('w_private_title'), t('w_private_empty')),
    mineNotice: slot('notices'),
    limitNotice: slot('notices'),
    toggle: slot('toggle'),
  };
  const limit = limitForm(billId, t(seller ? 'w_limit_low' : 'w_limit_high'));
  parts.limit = limit.current;
  parts.room = el('main', { class: 'room view' }, wait(), parts.head, parts.settled, parts.talk,
    parts.next, parts.toggle, parts.roomNotice,
    composer(billId, 'room', t('w_write_all')));
  parts.mine = el('aside', { class: 'mine view', 'aria-label': t('w_private_title') }, wait(),
    el('div', null, el('h2', null, t('w_private_title')),
      el('p', { class: 'muted' }, t('w_private_note', { company }))),
    parts.private, parts.mineNotice, composer(billId, 'private', t('w_write_mine')),
    limit.form, parts.limitNotice, button('leave', t('w_sign_out'), signOut));
  parts.shell = el('div', { class: `shell ${data.my_side}${listed ? '' : ' nolist'}` },
    parts.banner,
    parts.said,
    el('div', { class: 'top' },
      el('div', null, el('div', { class: 'brand' }, 'Remit'), el('div', null, data.my_company)),
      picker),
    parts.tabs,
    listed && parts.list,
    parts.room,
    parts.mine);
  return parts;
}

function render() {
  if (!state.me) return;
  if (state.welcome) return welcome();
  const data = state.data;
  if (!data) return landing(chooseLanguage, el('p', null, t('w_no_bills')));
  const listed = data.my_side === 'seller' || state.bills.length > 1;
  const signature = `${state.lang}/${data.bill_id}/${data.my_side}/${listed}`;
  if (ui?.signature !== signature) {
    const held = document.activeElement?.dataset.focus;
    ui = { ...build(data, listed), signature };
    document.body.replaceChildren(ui.shell);
    document.querySelector(`[data-focus="${CSS.escape(held ?? '')}"]`)?.focus();
  }
  if (!listed && state.view === 'bills') state.view = 'room';
  const closed = data.settlement.state === 'CLOSED';
  ui.shell.dataset.view = state.view;
  ui.banner.textContent = state.offline ? t('w_reconnecting') : '';

  const views = [listed && ['bills', 'w_stuck_bills'], ['room', 'w_everyone'], ['mine', 'w_mine']];
  paint(ui.tabs, [state.view, listed], () => views.filter(Boolean).map(([view, key]) =>
    el('button', { type: 'button', 'data-focus': `tab-${view}`,
      'aria-pressed': String(view === state.view), onclick: () => openView(view) }, t(key))));
  if (listed) paint(ui.list, [state.bills, state.billId], billList);
  // Until the chosen bill arrives, nothing of the last one can be seen, typed into or pressed.
  const loading = data.bill_id !== state.billId;
  for (const pane of [ui.room, ui.mine]) {
    if (loading && pane.contains(document.activeElement)) document.activeElement.blur();
    for (const part of pane.children) part.hidden = part.classList.contains('wait') !== loading;
  }
  if (loading) {
    ui.said.textContent = '';
    return;
  }
  ui.room.classList.toggle('final', closed && !state.talk);
  paint(ui.head, [data.settlement, data.offer, data.left_paise, data.waiting_for], () => head(data));
  paint(ui.settled, closed && [data.offer, data.settlement, data.left_paise],
    () => (closed ? settled(data) : []));
  const sending = busy.has(`decide ${data.bill_id}`);
  const told = state.notice?.place === 'room' ? state.notice.key : null;
  const outdated = data.settlement.state === 'OPEN' && data.offer?.status === 'open'
    && stale.has(data.offer.id);
  // An outdated offer is drawn once, so its alert is not announced again.
  const fresh = paint(ui.next, outdated ? 'outdated' : [data.offer, data.settlement,
    data.waiting_for, data.limit_paise, data.outstanding_paise, sending, told],
  () => nextStep(data, sending, told));
  // The card is also redrawn for its buttons, so only new words are announced.
  const said = [...ui.next.querySelectorAll('.what > *')].map((n) => n.textContent).join(' ');
  if (ui.said.textContent !== said) ui.said.textContent = said;
  paint(ui.toggle, [closed, state.talk], () => (closed ? [button('talk',
    t(state.talk ? 'w_see_result' : 'w_see_talk'), () => {
      state.talk = !state.talk;
      render();
    })] : []));
  for (const [node, place] of [[ui.roomNotice, 'room'], [ui.mineNotice, 'mine'],
    [ui.limitNotice, 'limit']]) {
    const key = state.notice?.place === place ? state.notice.key : null;
    paint(node, key, () => (key ? [el('p', { class: 'notice', role: 'alert' }, t(key))] : []));
  }
  ui.limit.textContent = data.limit_paise === null ? t('w_limit_none') : money(data.limit_paise);

  fill(ui.talk, data.room, (message) => bubble(message, data));
  const refused = data.history.filter((event) => event.kind === 'refused');
  const mine = [...data.private, ...refused].sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  fill(ui.private, mine, (item) => (item.kind
    ? el('p', { class: 'message refused' }, t('w_refused', { amount: money(item.amount_paise) }))
    : bubble(item, data)));
  if (fresh) showAction();
  scheduleExpiry(data.offer);
}

// Items are only ever added, not always at the end: draw and announce just the new ones.
function fill(log, items, draw) {
  let next = log.querySelector('.message');
  for (const item of items) {
    const key = JSON.stringify(item);
    if (next?.key === key) {
      next = next.nextElementSibling;
    } else {
      const node = draw(item);
      node.key = key;
      log.insertBefore(node, next);
    }
  }
  if (items.length) log.querySelector('.empty')?.remove();
  if (log.atEnd !== false) log.scrollTop = log.scrollHeight;
}

function bubble(message, data) {
  const ours = message.side === data.my_side;
  const company = data.other_company;
  let who;
  if (message.role === 'agent') {
    who = ours ? t('w_your_agent') : t('w_their_agent', { company });
  } else if (ours) {
    who = message.author === state.me.name ? t('w_you') : message.author;
  } else {
    who = `${message.author}, ${company}`;
  }
  return el('div', { class: `message ${ours ? 'ours' : 'theirs'}` },
    el('div', { class: 'who' }, who), el('div', { class: 'bubble' }, message.text));
}

// The server does not report that an offer ran out of time, so the page looks again itself.
function scheduleExpiry(offer) {
  clearTimeout(expiry);
  if (offer?.status !== 'open') return;
  const wait = Date.parse(offer.expires_at) - Date.now();
  // A device clock that runs ahead must not make this spin.
  expiry = setTimeout(load, wait > 0 ? wait + 500 : 30000);
}

function turn(waitingFor, billState, company) {
  if (billState === 'CLOSED') return t('w_settled_short');
  if (waitingFor === 'you') return t('w_turn_you');
  if (waitingFor === 'other') return t('w_turn_other', { company });
  return t(waitingFor === 'agents' ? 'w_turn_agents' : 'w_preparing');
}

function billList() {
  const stuck = state.bills.reduce((sum, bill) => sum + bill.left_paise, 0);
  return [
    el('div', null, el('div', null, t('w_stuck_now')), el('div', { class: 'big' }, money(stuck))),
    el('h2', null, t('w_stuck_bills')),
    ...state.bills.map((bill) => {
      const closed = bill.state === 'CLOSED';
      const left = bill.left_paise ? money(bill.left_paise) : t('w_paid_short');
      // A bill handed to people says that, not why it was stuck before.
      const why = !closed && bill.state !== 'ESCALATED' && REASONS[bill.reason];
      return el('button', {
        type: 'button', class: 'bill', 'data-focus': bill.bill_id,
        'aria-current': bill.bill_id === state.billId ? 'true' : null,
        onclick: () => openBill(bill.bill_id),
      },
      el('span', { class: 'row' },
        el('strong', null, bill.other_company), el('strong', null, left)),
      el('span', null, t(why || STATES[bill.state] || 'w_people_title')),
      !closed && el('span', null, turn(bill.waiting_for, bill.state, bill.other_company)));
    }),
  ];
}

// The bar moves only for what is agreed or paid; an open offer is shown in the next step.
function head(data) {
  const paid = data.settlement.paid_paise;
  // Handed over with nothing paid, the whole bill is still open: the deal takes nothing off it.
  const dropped = data.settlement.state === 'ESCALATED' && !paid;
  const agreed = !dropped && data.offer?.status === 'agreed' ? data.offer : null;
  const parts = [
    ['earlier', 'w_paid_earlier', agreed?.paid_earlier_paise ?? 0],
    ['off', 'w_taken_off', agreed?.taken_off_paise ?? 0],
    paid ? ['paid', 'w_paid_now', paid] : ['left', 'w_left', data.left_paise],
  ];
  const bar = el('div', { class: 'bar', 'aria-hidden': 'true' }, parts.map(([kind, , paise]) => {
    const part = el('div', { class: kind, hidden: paise === 0 });
    part.style.flexGrow = paise;
    return part;
  }));
  const values = { company: data.other_company, bill: data.bill_id };
  return [
    el('h1', null, t('w_bill_title', values)),
    el('p', { class: 'turn' },
      turn(data.waiting_for, data.settlement.state, data.other_company)),
    bar,
    el('div', { class: 'legend' }, parts.map(([kind, key, paise]) =>
      el('div', { class: kind }, el('strong', null, money(paise)), el('span', null, t(key))))),
  ];
}

function settled(data) {
  return [
    el('h2', null, t('w_settled', { bill: data.bill_id })),
    el('div', { class: 'sheet' },
      row(t('w_paid_earlier'), money(data.offer?.paid_earlier_paise ?? 0)),
      row(t('w_taken_off'), money(data.offer?.taken_off_paise ?? 0)),
      row(t('w_paid_now'), money(data.settlement.paid_paise)),
      row(t('w_left'), money(data.left_paise))),
    el('p', null, t('w_same_record', { company: data.other_company })),
  ];
}

function card(tone, title, lines, ...actions) {
  return [el('section', { class: `card ${tone}` },
    el('div', { class: 'what' }, el('h2', null, title),
      lines.filter(Boolean).map((line) => el('p', null, line))),
    actions.length && el('div', { class: 'actions' }, actions))];
}

// Exactly one next step for every state and side; `told` is the notice already under it.
function nextStep(data, sending, told) {
  const { offer, settlement } = data;
  const seller = data.my_side === 'seller';
  const company = data.other_company;
  const bill = data.bill_id;
  const paid = settlement.paid_paise;
  const path = `/api/bills/${encodeURIComponent(bill)}`;
  const post = (end) => () => once(`decide ${bill}`, 'room', async () => {
    const sent = await call('POST', `${path}/${end}`);
    if (sent.data?.error === 'bill_changed') stale.add(offer?.id);
    return sent;
  });

  if (settlement.state === 'CLOSED') {
    return card('done', t('w_settled', { bill }), [t('w_same_record', { company })]);
  }
  if (settlement.state === 'PAID_PENDING_POSTING') {
    if (!seller) {
      const title = paid ? t('w_you_paid', { amount: money(paid) }) : t('w_nothing_due_buyer');
      return card('waiting', title, [t('w_waiting_close', { company })]);
    }
    const amount = money(paid || (offer?.outstanding_paise ?? data.outstanding_paise));
    return card('close', paid ? t('w_received', { amount }) : t('w_nothing_due'),
      [t('w_record_text', { bill })],
      button('close', t('w_close', { amount }), post('close'), 'primary', sending));
  }
  if (settlement.state === 'LINK_ISSUED') {
    const amount = money(data.left_paise);
    if (seller) {
      return card('waiting', t('w_waiting_pay', { company }),
        [t('w_has_link', { company, amount })]);
    }
    const address = payAddress(settlement.pay_url);
    if (!address) return card('waiting', t('w_agreed', { amount }), [t('w_preparing')]);
    return card('waiting', t('w_agreed', { amount }), [t('w_pay_ways')],
      button('pay', t('w_pay', { amount }), () => location.assign(address), 'go'));
  }
  if (settlement.state !== 'OPEN') {
    return card('done', t('w_people_title'), [t('w_people_text', { company })]);
  }
  if (offer?.status === 'agreed') {
    const amount = money(data.left_paise);
    return card('waiting', t('w_agreed', { amount }), [t('w_preparing')]);
  }
  if (offer?.status === 'open') {
    if (!stale.has(offer.id)) return offerStep(data, sending, post);
    return [el('p', { class: 'notice', role: 'alert' }, t('w_err_bill_changed'))];
  }

  const closed = CLOSED_OFFER[offer?.status];
  const past = closed && closed !== told && t(closed);
  if (data.waiting_for === 'you') {
    return card('ask', t('w_question'), [past, t('w_question_text')],
      button('answer', t('w_answer'), () => goMine('say-private'), 'primary'));
  }
  const unset = data.limit_paise === null;
  return card('waiting', t('w_checking'),
    [past, t('w_checking_text', { amount: money(data.outstanding_paise) }),
      unset && t('w_no_limit')],
    ...(unset ? [button('limit', t('w_set_limit'), () => goMine('limit'))] : []));
}

function goMine(field) {
  openView('mine');
  document.querySelector(`.mine [data-focus="${field}"]`).focus();
}

function offerStep(data, sending, post) {
  const offer = data.offer;
  const company = data.other_company;
  const seller = data.my_side === 'seller';
  const toPay = money(offer.to_pay_paise);
  const off = money(offer.taken_off_paise);
  const lessOff = seller && offer.taken_off_paise > 0;
  if (offer.approved_by.includes(data.my_side)) {
    return card('waiting', t('w_wait_approval', { company }),
      [t('w_you_approved', { amount: toPay })]);
  }
  let title = t(seller ? 'w_ask_get' : 'w_ask_pay', { company, amount: toPay });
  if (offer.to_pay_paise === 0) title = t('w_ask_zero');
  if (lessOff) title = t('w_ask_off', { amount: off });
  const until = new Intl.DateTimeFormat(`${state.lang}-IN`, { day: 'numeric', month: 'long' })
    .format(new Date(offer.expires_at));
  return card('ask', title, [
    offer.approved_by.length && t('w_other_approved', { company }),
    offer.paid_earlier_paise && t('w_offer_paid',
      { amount: money(offer.paid_earlier_paise), reference: offer.bank_reference }),
    offer.taken_off_paise && t('w_offer_off', { amount: off, reason: offer.reason }),
    t('w_offer_left', { amount: toPay }),
    [t('w_nothing_changes'), t('w_offer_until', { date: until })].join(' '),
  ],
  button('reject', t('w_reject'), post(`offers/${offer.id}/reject`), 'secondary', sending),
  button('approve', lessOff ? t('w_approve_off', { amount: off })
    : t('w_approve', { amount: toPay }), post(`offers/${offer.id}/approve`), 'primary', sending));
}

async function boot() {
  const words = await call('GET', '/web/words.json');
  if (!words.ok) {
    setTimeout(boot, 3000);
    return;
  }
  state.words = words.data;
  const kept = stored(() => localStorage.getItem(LANGUAGE));
  const preferred = LANGUAGES.some(([id]) => id === kept) ? kept : navigator.language.slice(0, 2);
  setLanguage(preferred in words.data ? preferred : 'en');
  const invite = location.pathname === '/join' ? location.hash.slice(1) : '';
  if (invite) join(invite);
  else await start();
}

// A new link pasted into an open tab changes only the part after `#`.
addEventListener('hashchange', () => {
  stored(() => sessionStorage.removeItem(CODE_ASKED)); // the stored time was for the old link
  location.reload();
});
addEventListener('online', () => stream?.open());
addEventListener('offline', () => {
  state.offline = true;
  render();
});
// Signing out or in, in one tab, changes who every tab is, connection or not.
tabs.onmessage = ({ data }) => {
  if (data === 'signed-out') {
    if (state.me) signedOut();
  } else if (state.words && !(location.pathname === '/join' && location.hash)) {
    // Another person, perhaps: drop this one's screen and drafts. A tab mid-join stays.
    forget();
    document.body.replaceChildren();
    start();
  }
};
// Back can restore a page as it was left, so it is left empty and asks the server again.
addEventListener('pagehide', () => {
  if (!state.me) return;
  forget();
  document.body.replaceChildren();
});
addEventListener('pageshow', (event) => {
  if (event.persisted && state.words && !document.body.hasChildNodes()) start();
});
// A phone that slept may have missed changes without noticing the line dropped.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) stream?.open();
});
boot();
