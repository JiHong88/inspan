// What the contract modules of the page's tests share (review-contract.mjs, focus-contract.mjs): the
// shape of a set of sample answers, the faults of a value held against that shape, and the wrapper that
// faults a read of a field no sample has. A contract file's samples show, between them, every case a
// field can be in; nothing here knows a route.

export const typeOf = (value) => (value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value);

// What a set of samples looks like: {path: {types, keys, always}}. `result.items[].from` is field
// `from` of the items of `result.items`; `keys` are the fields an object there can have, `always` those
// every sample has. Below an opaque path nothing is looked at (a value that is the project's own or
// Core's, or an object whose field names are values).
export function shapeOf(samples, opaquePaths) {
  const shape = new Map();
  const opaque = new Set(opaquePaths || []);
  const walk = (value, path) => {
    const type = typeOf(value);
    if (!shape.has(path)) shape.set(path, { types: new Set(), keys: new Set(), always: null });
    const at = shape.get(path);
    at.types.add(type);
    if (opaque.has(path)) return;
    if (type === 'array') for (const item of value) walk(item, `${path}[]`);
    if (type !== 'object') return;
    const keys = Object.keys(value);
    at.always = at.always ? at.always.filter((key) => keys.includes(key)) : keys;
    for (const key of keys) {
      at.keys.add(key);
      walk(value[key], path ? `${path}.${key}` : key);
    }
  };
  for (const answer of samples) walk(answer, '');
  return { shape, opaque };
}

// What is wrong with a value held against the shape of some samples: a field or a JSON type of a field
// that no sample shows, or a missing field that every sample has.
export function shapeFaults({ shape, opaque }, answer) {
  const faults = [];
  const walk = (value, path) => {
    const at = shape.get(path);
    const type = typeOf(value);
    if (!at.types.has(type)) faults.push(`${path} is ${type}; the samples have ${[...at.types].join(' | ')}`);
    if (opaque.has(path)) return;
    if (type === 'array' && at.types.has('array') && value.length) {
      if (!shape.has(`${path}[]`)) faults.push(`${path} has items; in the samples it is always empty`);
      else for (const item of value) walk(item, `${path}[]`);
    }
    if (type !== 'object' || !at.types.has('object')) return;
    for (const key of at.always || []) if (!(key in value)) faults.push(`${path || 'the answer'} lacks "${key}", which every sample has`);
    for (const key of Object.keys(value)) {
      if (!at.keys.has(key)) faults.push(`${path ? `${path}.` : ''}${key} is in no sample`);
      else walk(value[key], path ? `${path}.${key}` : key);
    }
  };
  walk(answer, '');
  return faults;
}

// The answer as the page gets it: reading a field that no sample has is reported to `report` (the
// sentence `fault(field)` gives) and throws. What the page does with the fields that exist is its own
// business.
const QUIET = new Set(['then', 'toJSON']); // asked of every value by a promise and by JSON.stringify
export function strictOf({ shape, opaque }, answer, fault, report = () => {}) {
  const wrapped = new WeakMap();
  const wrap = (value, path) => {
    if (value === null || typeof value !== 'object' || opaque.has(path)) return value;
    if (wrapped.has(value)) return wrapped.get(value);
    const known = (key) => {
      if (typeof key === 'symbol' || QUIET.has(key) || Array.isArray(value) || key in value) return true;
      const at = shape.get(path);
      return Boolean(at && at.keys.has(key));
    };
    const refuse = (key) => {
      const sentence = fault(`${path ? `${path}.` : ''}${String(key)}`);
      report(sentence);
      throw new Error(sentence);
    };
    const proxy = new Proxy(value, {
      get(target, key, receiver) {
        if (!known(key)) refuse(key);
        const found = Reflect.get(target, key, receiver);
        if (typeof key === 'symbol' || typeof found === 'function') return found;
        return wrap(found, Array.isArray(target) ? `${path}[]` : path ? `${path}.${key}` : key);
      },
      has(target, key) {
        if (!known(key)) refuse(key);
        return Reflect.has(target, key);
      },
    });
    wrapped.set(value, proxy);
    return proxy;
  };
  return wrap(answer, '');
}
