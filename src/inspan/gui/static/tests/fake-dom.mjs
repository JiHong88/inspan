// A stand-in for the DOM calls the screens make through dom.mjs (h, append, clear), so the code that
// draws a tab or a panel runs under Node and a test reads what it drew. It is not a browser: nothing
// is laid out, and an event is a listener called by hand (`fire`, `click`).
//
//   const dom = installDom();       // sets globalThis.document and globalThis.Node
//   t.after(dom.remove);            // and takes them away again
//   const box = dom.el('div');
//   box.append(screen.somePanel());
//   box.querySelectorAll('li.sdep'); box.querySelector('h4 > span').textContent; button.click();
//
// Selectors: tag, .class, #id, [attr], [attr=value], joined by a space (descendant) or `>` (child).
//
// The keyboard focus follows what a browser does (seen in Chromium). An element that is taken out of its
// parent loses the focus to the page body at once, also when it is put back at once. An element that is
// hidden (itself or a part of the page it stands in) or switched off (`disabled`) stays
// `document.activeElement` until the browser draws its next frame, and only then the focus goes to the
// body: code that asks "is the focus on the body?" right after hiding or switching off gets "no" here as
// it does in the browser. A test says where a frame passes with flushFocus(); a rule that keeps the
// keyboard somewhere has to hold after it. focus() on an element that is hidden or switched off does nothing.
//
// querySelectorAll() gives a test an Array, which is handy to read a page with. The page's own code gets what
// a browser gives it, a NodeList: it can be walked, counted and indexed, and has forEach, but none of the
// other methods of an Array (no indexOf, map, filter, find). The page's code is what runs inside a listener
// (fire, click): code that works on the Array alone fails there as it does in a browser.

export class FakeNode {}

export class FakeText extends FakeNode {
  constructor(text) {
    super();
    this.textContent = String(text);
  }
}

const camel = (name) => name.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());

function parseCompound(text) {
  const tag = (text.match(/^[a-z][a-z0-9-]*|^\*/i) || [''])[0];
  const tests = [];
  for (const [, cls, id, attr, value] of text.slice(tag.length).matchAll(/\.([\w-]+)|#([\w-]+)|\[([^\]=]+)(?:=["']?([^\]"']*)["']?)?\]/g)) {
    if (cls) tests.push((el) => el.classList.contains(cls));
    else if (id) tests.push((el) => el.getAttribute('id') === id);
    else if (value === undefined) tests.push((el) => el.getAttribute(attr) !== null);
    else tests.push((el) => el.getAttribute(attr) === value);
  }
  if (tag && tag !== '*') tests.push((el) => el.localName === tag.toLowerCase());
  return (el) => tests.every((ok) => ok(el));
}

// [{test, child}] from the subject back to the outermost part; `child` says the part to its right is its child.
function parseSelector(selector) {
  const steps = [];
  let child = false;
  for (const part of selector.trim().split(/\s*(>)\s*|\s+/).filter(Boolean)) {
    if (part === '>') child = true;
    else {
      steps.push({ test: parseCompound(part), child });
      child = false;
    }
  }
  return steps;
}

// What querySelectorAll gives in a browser.
export class FakeNodeList {
  constructor(items) {
    items.forEach((item, at) => { this[at] = item; });
    Object.defineProperty(this, 'length', { value: items.length });
  }

  item(at) {
    return at >= 0 && at < this.length ? this[at] : null;
  }

  forEach(each, self) {
    for (let at = 0; at < this.length; at += 1) each.call(self, this[at], at, this);
  }

  * [Symbol.iterator]() {
    for (let at = 0; at < this.length; at += 1) yield this[at];
  }
}

let handling = 0; // listeners that are running now: the page's own code (fire)

// The element that holds the focus is `el` or stands inside it, and `el` is taken out of the page: the
// focus goes to the page body at once.
function dropFocus(el) {
  const doc = globalThis.document;
  const active = doc ? doc.activeElement : null;
  if (active instanceof FakeElement && el.contains(active)) doc.activeElement = doc.body || null;
}

// The browser draws its next frame: the focus of an element that was hidden or switched off since the
// last one goes to the page body now.
export function flushFocus() {
  const doc = globalThis.document;
  const active = doc ? doc.activeElement : null;
  if (active instanceof FakeElement && active !== doc.body && (active.disabled || active.closest('[hidden]'))) doc.activeElement = doc.body || null;
}

function matchesFrom(el, steps, at) {
  if (!steps[at].test(el)) return false;
  if (at === 0) return true;
  if (steps[at].child) return Boolean(el.parentElement) && matchesFrom(el.parentElement, steps, at - 1);
  for (let up = el.parentElement; up; up = up.parentElement) if (matchesFrom(up, steps, at - 1)) return true;
  return false;
}

export class FakeElement extends FakeNode {
  constructor(tag) {
    super();
    this.localName = String(tag).toLowerCase();
    this.tagName = this.localName.toUpperCase();
    this.className = '';
    this.attributes = {};
    this.dataset = {};
    this.childNodes = [];
    this.listeners = {};
    this.parentElement = null;
    this.shut = { hidden: false, disabled: false };
    this.isConnected = true; // a test that needs a detached element sets it to false
    this.focused = 0;
    const props = {};
    this.style = { props, setProperty(name, value) { props[name] = value; }, removeProperty(name) { delete props[name]; },
      getPropertyValue: (name) => props[name] || '' };
    const words = () => this.className.split(/\s+/).filter(Boolean);
    this.classList = {
      contains: (name) => words().includes(name),
      add: (...names) => { this.className = [...new Set([...words(), ...names])].join(' '); },
      remove: (...names) => { this.className = words().filter((word) => !names.includes(word)).join(' '); },
      replace: (name, next) => {
        if (!words().includes(name)) return false;
        this.className = words().map((word) => (word === name ? next : word)).join(' ');
        return true;
      },
      toggle: (name, on = !words().includes(name)) => {
        if (on) this.classList.add(name); else this.classList.remove(name);
        return on;
      },
    };
  }

  get hidden() {
    return this.shut.hidden;
  }

  set hidden(on) {
    this.shut.hidden = Boolean(on); // the focus inside stays until the next frame (flushFocus)
  }

  get disabled() {
    return this.shut.disabled;
  }

  set disabled(on) {
    this.shut.disabled = Boolean(on); // the focus on it stays until the next frame (flushFocus)
  }

  get children() {
    return this.childNodes.filter((node) => node instanceof FakeElement);
  }

  get childElementCount() {
    return this.children.length;
  }

  get firstChild() {
    return this.childNodes[0] || null;
  }

  get textContent() {
    return this.childNodes.map((node) => node.textContent).join('');
  }

  set textContent(text) {
    this.replaceChildren(...(text === '' || text === null || text === undefined ? [] : [new FakeText(text)]));
  }

  append(...nodes) {
    for (const given of nodes) {
      // A real browser writes null, undefined and false as text ("null"); no screen wants that.
      if (given === null || given === undefined || given === false) throw new TypeError(`append(${given}) would show "${given}" as text`);
      const node = given instanceof FakeNode ? given : new FakeText(given);
      if (node instanceof FakeElement) {
        node.remove();
        node.parentElement = this;
      }
      this.childNodes.push(node);
    }
  }

  prepend(...nodes) {
    const rest = this.childNodes.filter((node) => !nodes.includes(node));
    this.childNodes = [];
    this.append(...nodes);
    this.childNodes.push(...rest);
  }

  remove() {
    const parent = this.parentElement;
    if (!parent) return;
    dropFocus(this);
    parent.childNodes = parent.childNodes.filter((node) => node !== this);
    this.parentElement = null;
  }

  replaceChildren(...nodes) {
    for (const child of this.children) {
      dropFocus(child);
      child.parentElement = null;
    }
    this.childNodes = [];
    this.append(...nodes);
  }

  replaceWith(...nodes) {
    const parent = this.parentElement;
    if (!parent) return;
    const at = parent.childNodes.indexOf(this);
    const after = parent.childNodes.slice(at + 1);
    dropFocus(this);
    parent.childNodes = parent.childNodes.slice(0, at);
    this.parentElement = null;
    parent.append(...nodes, ...after);
  }

  contains(node) {
    for (let up = node; up; up = up.parentElement) if (up === this) return true;
    return false;
  }

  setAttribute(name, value) {
    if (name === 'class') { // the attribute and classList are one, as in a browser (an SVG element is given its class this way)
      this.className = String(value);
      return;
    }
    this.attributes[name] = String(value);
    if (name === 'hidden' || name === 'disabled') this[name] = true;
    else if (name === 'id' || name === 'title') this[name] = String(value);
    else if (name === 'value') this.value = String(value); // a field starts with the value of its attribute
    else if (name.startsWith('data-')) this.dataset[camel(name.slice(5))] = String(value);
  }

  getAttribute(name) {
    if (name === 'hidden') return this.hidden ? '' : null; // the property and the attribute are one, as in a browser
    if (name in this.attributes) return this.attributes[name];
    if (name === 'class') return this.className || null;
    if (name.startsWith('data-') && camel(name.slice(5)) in this.dataset) return String(this.dataset[camel(name.slice(5))]);
    return null;
  }

  // The text of a field and its caret (UTF-16 units from the start, as a browser counts): text that is
  // set stands with the caret at its end; a test that types in the middle puts the caret where the
  // browser would leave it (setSelectionRange) before it fires `input`.
  get value() {
    return this.text;
  }

  set value(text) {
    this.text = text;
    this.selectionStart = this.selectionEnd = String(text).length;
  }

  setSelectionRange(start, end = start) {
    [this.selectionStart, this.selectionEnd] = [start, end];
  }

  removeAttribute(name) {
    delete this.attributes[name];
    if (name === 'hidden' || name === 'disabled') this[name] = false;
  }

  addEventListener(type, listener) {
    (this.listeners[type] = this.listeners[type] || []).push(listener);
  }

  // Calls the listeners of `type` with an event whose target is this element; resolves when the
  // listeners' own promises have (a handler that reads from the server is awaited). While a listener
  // runs (up to its first wait) querySelectorAll gives a NodeList, as a browser does.
  fire(type, fields = {}) {
    const event = { type, target: this, currentTarget: this, defaultPrevented: false,
      preventDefault() { event.defaultPrevented = true; }, stopPropagation() {}, ...fields };
    let done;
    handling += 1;
    try {
      done = Promise.all((this.listeners[type] || []).map((listener) => listener(event)));
    } finally {
      handling -= 1;
    }
    return done.then(() => event);
  }

  click() {
    return this.fire('click');
  }

  // Counts the calls that gave this element the focus; one on an element that is hidden (itself or a part
  // of the page it stands in) or switched off gives it to nobody, as in a browser.
  focus() {
    if (this.disabled || this.closest('[hidden]')) return;
    this.focused += 1;
    if (globalThis.document) globalThis.document.activeElement = this;
  }

  // Counts the calls and keeps, for the last one, its options and the element at the top of the tree this
  // one was in then: rows that are not on the page yet have their own list there, not the page's part.
  scrollIntoView(options) {
    this.scrolledTo = (this.scrolledTo || 0) + 1;
    let top = this;
    while (top.parentElement) top = top.parentElement;
    this.scrolledIn = { options, top };
  }

  matches(selector) {
    const steps = parseSelector(selector);
    return matchesFrom(this, steps, steps.length - 1);
  }

  closest(selector) {
    for (let up = this; up; up = up.parentElement) if (up.matches(selector)) return up;
    return null;
  }

  querySelectorAll(selector) {
    const steps = parseSelector(selector);
    const found = [];
    const walk = (el) => {
      for (const child of el.children) {
        if (matchesFrom(child, steps, steps.length - 1)) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return handling ? new FakeNodeList(found) : found;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
}

// Puts the stand-in in place of `document` and `Node` (dom.mjs tells elements from text with
// `instanceof Node`). `remove()` puts back whatever was there.
export function installDom() {
  const before = { document: globalThis.document, Node: globalThis.Node };
  const el = (tag) => new FakeElement(tag);
  const document = { activeElement: null, hidden: false, body: el('body'),
    createElement: el, createElementNS: (_namespace, tag) => el(tag), createTextNode: (text) => new FakeText(text),
    addEventListener() {}, removeEventListener() {},
    querySelector: (selector) => document.body.querySelector(selector),
    querySelectorAll: (selector) => document.body.querySelectorAll(selector) };
  globalThis.document = document;
  globalThis.Node = FakeNode;
  return { document, el,
    remove() {
      for (const [name, value] of Object.entries(before)) {
        if (value === undefined) delete globalThis[name]; else globalThis[name] = value;
      }
    } };
}

// The requests a screen makes while a test runs: `answer(url)` gives the payload ({result, gui}) or
// throws; every URL asked is kept in `asked`. `remove()` takes the stand-in away.
export function installFetch(answer) {
  const before = globalThis.fetch;
  const asked = [];
  globalThis.fetch = async (url) => {
    asked.push(url);
    const payload = await answer(url);
    return { ok: true, status: 200, json: async () => payload };
  };
  return { asked, remove() { globalThis.fetch = before; } };
}

// Lets every promise chain that can go on do so (a read answered by installFetch, then its drawing).
export function settled() {
  return new Promise((resolve) => { setImmediate(resolve); });
}
