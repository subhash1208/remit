// What is wrong with the layout on screen now, as a list of sentences.
(width) => {
  const problems = [];
  const name = (n) => `<${n.tagName.toLowerCase()} class="${n.className}"> `
    + `"${(n.textContent || n.placeholder || '').trim().slice(0, 50)}"`;
  const shown = (n) => n.checkVisibility() && n.getClientRects().length > 0;
  const meet = (a, b) => ({
    left: Math.max(a.left, b.left), right: Math.min(a.right, b.right),
    top: Math.max(a.top, b.top), bottom: Math.min(a.bottom, b.bottom),
  });
  const page = document.documentElement.scrollWidth;
  if (page > width) problems.push(`sideways scroll: the page is ${page}px`);

  const context = document.createElement('canvas').getContext('2d');
  for (const n of document.body.querySelectorAll('*')) {
    if (!shown(n)) continue;
    const style = getComputedStyle(n);
    const scrolls = `${style.overflowX} ${style.overflowY}`.match(/auto|scroll/);
    if (scrolls && n.tagName !== 'INPUT' && n.scrollWidth > n.clientWidth + 1) {
      problems.push(`sideways scroll inside ${name(n)}`);
    }
    if (n.matches('button, input, select, textarea, a[href], [role=button]')) {
      const box = n.getBoundingClientRect();
      if (box.width < 43.5 || box.height < 43.5) {
        const size = `${Math.round(box.width)}x${Math.round(box.height)}`;
        problems.push(`control ${size} ${name(n)}`);
      }
    }
    if (n.tagName === 'INPUT' && n.placeholder) {
      context.font = style.font;
      const needs = context.measureText(n.placeholder).width;
      const has = n.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      if (needs > has + 1) {
        problems.push(`cut-off hint (${Math.round(needs)}px in ${Math.round(has)}px) ${name(n)}`);
      }
    }
  }

  // Text for screen readers only: hidden on purpose, so it is not cut off.
  const unseen = (n) => {
    const box = n.closest('.said');
    // Each browser may write the one inset with one to four values.
    return box !== null && /^inset\(50%( 50%)*\)$/.test(getComputedStyle(box).clipPath)
      && box.offsetWidth <= 1;
  };

  const texts = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const parent = node.parentElement;
    if (!node.data.trim() || parent.tagName === 'OPTION' || !shown(parent) || unseen(parent)) {
      continue;
    }
    // A word split over two lines is unreadable, above all an amount.
    for (const word of node.data.matchAll(/[^\s-]+/g)) {
      range.setStart(node, word.index);
      range.setEnd(node, word.index + word[0].length);
      const rects = [...range.getClientRects()].filter((r) => r.width > 0);
      if (rects.some((r) => r.top - rects[0].top > rects[0].height * 0.6)) {
        problems.push(`word broken across lines: "${word[0]}" in ${name(parent)}`);
      }
    }
    range.selectNodeContents(node);
    for (const rect of range.getClientRects()) {
      let box = rect;
      if (box.left < -0.5 || box.right > width + 0.5) {
        problems.push(`text off the screen ${name(parent)}`);
      }
      for (let up = parent; up && up !== document.body; up = up.parentElement) {
        const style = getComputedStyle(up);
        if (style.overflowX === 'visible' && style.overflowY === 'visible') continue;
        const clip = up.getBoundingClientRect();
        if (rect.left < clip.left - 1 || rect.right > clip.right + 1) {
          problems.push(`cut-off text ${name(parent)}`);
        }
        box = meet(box, clip);
      }
      if (box.right > box.left && box.bottom > box.top) texts.push({ parent, box });
    }
  }
  for (let i = 0; i < texts.length; i += 1) {
    for (let j = i + 1; j < texts.length; j += 1) {
      const [a, b] = [texts[i], texts[j]];
      if (a.parent === b.parent) continue;
      const both = meet(a.box, b.box);
      const low = Math.min(a.box.bottom - a.box.top, b.box.bottom - b.box.top);
      if (both.right - both.left > 2 && both.bottom - both.top > 0.4 * low) {
        problems.push(`overlap: ${name(a.parent)} and ${name(b.parent)}`);
      }
    }
  }
  return [...new Set(problems)];
}
