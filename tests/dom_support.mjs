// A DOM that is just big enough for the tests of the top bar button, its menu, the panel and the overlay: a tree,
// attributes, focus and a count of the listeners that are still attached.
export class Element {
  children = [];
  parentNode = null;
  attributes = {};
  dataset = {};
  style = {};
  listeners = [];
  rect = null;
  value = '';
  constructor(tag, document) {
    this.tagName = tag;
    this.ownerDocument = document;
  }
  classList = {
    contains: (name) => (this.className ?? '').split(' ').includes(name),
    add: (...names) => { this.className = [...new Set([...(this.className ?? '').split(' ').filter(Boolean), ...names])].join(' '); },
    remove: (...names) => { this.className = (this.className ?? '').split(' ').filter((name) => name && !names.includes(name)).join(' '); },
    toggle: (name, force = !this.classList.contains(name)) => { this.classList[force ? 'add' : 'remove'](name); return force; },
  };
  get isConnected() { return this === this.ownerDocument?.body || Boolean(this.parentNode?.isConnected); }
  adopt(children) {
    return children.map((item) => {
      const child = typeof item === 'string' ? Object.assign(new Element('#text', this.ownerDocument), { textContent: item }) : item;
      child.parentNode?.drop(child);
      child.parentNode = this;
      return child;
    });
  }
  drop(child) { this.children = this.children.filter((item) => item !== child); child.parentNode = null; }
  append(...children) { this.children.push(...this.adopt(children)); }
  // Only moving to the end is needed here.
  moveBefore(child) { this.append(child); }
  replaceChildren(...children) {
    for (const child of this.children) child.parentNode = null;
    this.children = [];
    this.append(...children);
  }
  remove() { this.parentNode?.drop(this); }
  contains(other) { return all(this).includes(other); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  matches() { return false; }
  querySelectorAll() { return all(this).filter((item) => item.dataset.focus); }
  click() { this.dispatch('click', { stopPropagation() {} }); }
  addEventListener(type, listener, options) { this.listeners.push({ type, listener, options }); }
  removeEventListener(type, listener) { this.listeners = this.listeners.filter((item) => item.type !== type || item.listener !== listener); }
  dispatch(type, event = {}) { for (const item of [...this.listeners]) if (item.type === type) item.listener({ target: this, currentTarget: this, ...event }); }
  focus() { this.ownerDocument.activeElement = this; }
  scrollIntoView() {}
  getBoundingClientRect() { return this.rect ?? { left: 0, right: 0, top: 0, bottom: 0 }; }
}

export const all = (node) => [node, ...node.children.flatMap(all)];
export const find = (node, test) => all(node).filter(test);
export const frames = (node) => find(node, (item) => item.tagName === 'iframe');
export const attached = (node) => all(node).reduce((count, item) => count + item.listeners.length, 0);
export const text = (node) => all(node).map((item) => item.textContent ?? '').join('');

// A document with a body, the listeners that are attached to the document itself and what querySelector answers.
export function createDocument() {
  const document = {
    activeElement: null,
    listeners: [],
    found: null,
    createElement: (tag) => new Element(tag, document),
    createElementNS: (_, tag) => new Element(tag, document),
    addEventListener: (type, listener, options) => document.listeners.push({ type, listener, options }),
    removeEventListener: (type, listener) => { document.listeners = document.listeners.filter((item) => item.type !== type || item.listener !== listener); },
    dispatch: (type, event) => { for (const item of [...document.listeners]) if (item.type === type) item.listener(event); },
    querySelector: () => document.found,
  };
  document.body = new Element('body', document);
  return document;
}
