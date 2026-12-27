// Helpers with no words in them: page elements, money, payment links and calls to the service.

const PAISE = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const WHOLE = new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 0,
});

// Strings given as children become text nodes, so nothing from a person is read as markup.
export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs ?? {})) {
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else if (value !== false && value !== null && value !== undefined) {
      node.setAttribute(name, value === true ? '' : value);
    }
  }
  node.append(...children.flat().filter((child) => child));
  return node;
}

export const money = (paise) => (paise % 100 ? PAISE : WHOLE).format(paise / 100);

// Typed rupees to whole paise without any decimal arithmetic; null if it is not an amount.
export function toPaise(text) {
  const match = /^(\d{1,13})(?:\.(\d{1,2}))?$/.exec(text.replace(/[\s,₹]/g, ''));
  if (!match) return null;
  return Number(match[1]) * 100 + Number((match[2] ?? '').padEnd(2, '0'));
}

// Only a path on this site or an https address is ever opened.
export function payAddress(url) {
  if (typeof url !== 'string' || !URL.canParse(url, location.origin)) return null;
  const target = new URL(url, location.origin);
  const ownPath = url.startsWith('/') && target.origin === location.origin;
  const secure = url.startsWith('https://') && target.protocol === 'https:';
  return ownPath || secure ? target.href : null;
}

// Never throws: status 0 means the service could not be reached.
export async function call(method, path, body) {
  try {
    const response = await fetch(path, {
      method,
      signal: AbortSignal.timeout(15000),
      headers: body && { 'Content-Type': 'application/json' },
      body: body && JSON.stringify(body),
    });
    const text = await response.text();
    return { ok: response.ok, status: response.status, data: text ? JSON.parse(text) : null };
  } catch (error) {
    console.warn('request failed', error.name);
    return { ok: false, status: 0, data: null };
  }
}

// Calls `changed` on each connect and change, and `lost(true)` once the line stays down.
export function follow(path, changed, lost) {
  let source, retry, warning;
  // Reopening leaves the warning timer running, or repeated refusals would never be reported.
  function close() {
    source?.close();
    clearTimeout(retry);
  }
  function stop() {
    close();
    clearTimeout(warning);
  }
  function open() {
    close();
    source = new EventSource(path);
    source.onopen = () => {
      clearTimeout(warning);
      warning = undefined;
      lost(false);
      changed();
    };
    source.onmessage = changed;
    source.onerror = () => {
      // The service ends each stream after a while; a quick reconnect is not worth a warning.
      warning ??= setTimeout(() => lost(true), 5000);
      // A refused stream is closed for good: look at why.
      if (source.readyState === EventSource.CLOSED) changed();
      // Each browser waits differently before its own retry, so every retry is ours.
      source.close();
      retry = setTimeout(open, 3000);
    };
  }
  open();
  return { open, stop };
}
