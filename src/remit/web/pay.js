// The demo's stand-in payment page. It posts with fetch: a plain form under
// `no-referrer` sends `Origin: null`, which the service refuses.
const button = document.querySelector('button');

button?.addEventListener('click', async () => {
  button.disabled = true;
  const sent = await fetch(location.pathname, { method: 'POST' }).catch(() => null);
  if (sent?.ok) location.replace('/');
  else if (sent?.status === 409) location.reload(); // paid or expired meanwhile
  else {
    button.disabled = false;
    document.querySelector('[role=alert]').hidden = false;
  }
});
