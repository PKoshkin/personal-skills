/* DEV ONLY. A stand-in for the claude.ai runtime, so the page can be tried on a local server:
   window.claude.use("db" | "tts"). The "database" lives in localStorage under "ninja-dev-db" and starts
   from seed.json. Never publish a page that loads this file. URL flag: ?reset starts again from the seed.
   Console: __dev.get(path), __dev.set(path, body), __dev.merge(path, fields), __dev.dump(), __dev.reset(). */
(function () {
  'use strict';
  const KEY = 'ninja-dev-db';
  const params = new URLSearchParams(location.search);
  if (params.has('reset')) localStorage.removeItem(KEY);
  let db = {};
  const subs = new Set();
  const clone = (x) => (x === undefined ? undefined : JSON.parse(JSON.stringify(x)));
  const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v);
  const merge = (a, b) => { const o = Object.assign({}, a); for (const k of Object.keys(b)) o[k] = isObj(b[k]) && isObj(o[k]) ? merge(o[k], b[k]) : clone(b[k]); return o; };
  const segs = (p) => String(p).split('/');
  const meta = Object.freeze({ fromCache: false, hasPendingWrites: false });
  /* Like the real store, a write reaches only the listeners of that document or of its collection. */
  function save(path) {
    localStorage.setItem(KEY, JSON.stringify(db));
    const col = segs(path).slice(0, -1).join('/');
    for (const s of subs) if (s.path === path || s.path === col) setTimeout(s.fire, 0);
  }
  const ready = (async () => {
    const saved = localStorage.getItem(KEY);
    if (saved) { db = JSON.parse(saved); return; }
    try { const r = await fetch('seed.json', { cache: 'no-store' }); db = r.ok ? await r.json() : {}; } catch (e) { db = {}; }
    localStorage.setItem(KEY, JSON.stringify(db));
  })();
  function docSnap(p) {
    const has = Object.prototype.hasOwnProperty.call(db, p);
    const body = has ? Object.freeze(clone(db[p])) : undefined;
    return { id: segs(p).pop(), exists: has, data: () => body, metadata: meta };
  }
  function test(x, op, v) {
    switch (op) {
      case '==': return x === v; case '!=': return x !== v; case '<': return x < v; case '<=': return x <= v;
      case '>': return x > v; case '>=': return x >= v; case 'in': return v.includes(x); case 'not-in': return !v.includes(x);
      case 'array-contains': return Array.isArray(x) && x.includes(v); default: throw new TypeError('bad op ' + op);
    }
  }
  function query(col, wh, ob, lim) {
    const pre = col + '/';
    let docs = Object.keys(db).filter((p) => p.startsWith(pre) && !p.slice(pre.length).includes('/')).map(docSnap);
    for (const [f, op, v] of wh) docs = docs.filter((d) => test(d.data()[f], op, v));
    if (ob) docs.sort((a, b) => { const x = a.data()[ob[0]], y = b.data()[ob[0]]; if (x === y) return 0; if (x === undefined) return 1; if (y === undefined) return -1; return (x < y ? -1 : 1) * (ob[1] === 'desc' ? -1 : 1); });
    else docs.sort((a, b) => (a.id < b.id ? -1 : 1));
    if (lim) docs = docs.slice(0, lim);
    return { docs, size: docs.length, empty: !docs.length, docChanges: () => [], metadata: meta };
  }
  function listen(path, fire) {
    const s = { path, fire };
    subs.add(s);
    ready.then(() => setTimeout(fire, 60));
    return () => subs.delete(s);
  }
  function docRef(p) {
    if (segs(p).length % 2) throw new TypeError('a document path needs an even number of segments: ' + p);
    return {
      id: segs(p).pop(), path: p,
      async get() { await ready; return docSnap(p); },
      async set(data) { await ready; db[p] = clone(data); save(p); },
      async update(data) {
        await ready;
        if (!(p in db)) throw { code: 'invalid_argument', message: 'update: no such document (dev)' };
        db[p] = merge(db[p], data); save(p);
      },
      async delete() { await ready; delete db[p]; save(p); },
      onSnapshot(next) { return listen(p, () => next(docSnap(p))); },
      collection(c) { return colRef(p + '/' + c); },
    };
  }
  function colRef(col, wh = [], ob = null, lim = 0) {
    if (!(segs(col).length % 2)) throw new TypeError('a collection path needs an odd number of segments: ' + col);
    const q = {
      path: col,
      where: (f, op, v) => colRef(col, wh.concat([[f, op, v]]), ob, lim),
      orderBy: (f, dir) => colRef(col, wh, [f, dir || 'asc'], lim),
      limit: (n) => colRef(col, wh, ob, n),
      async get() { await ready; return query(col, wh, ob, lim); },
      onSnapshot(next) { return listen(col, () => next(query(col, wh, ob, lim))); },
      doc: (id) => docRef(col + '/' + (id || Math.random().toString(36).slice(2, 12))),
      async add(data) { const r = q.doc(); await r.set(data); return r; },
    };
    return q;
  }
  const dbApi = Object.freeze({ doc: docRef, collection: colRef });
  const tts = Object.freeze({
    async speak(text) {
      console.log('[tts]', text);
      if (window.speechSynthesis) { const u = new SpeechSynthesisUtterance(text); u.lang = 'ru-RU'; window.speechSynthesis.speak(u); }
    },
    stop() {}, onState() { return () => {}; },
  });
  window.claude = Object.freeze({ use: (name) => new Promise((r) => setTimeout(() => r(name === 'db' ? dbApi : name === 'tts' ? tts : null), 40)) });
  window.__dev = {
    get: (p) => clone(db[p]),
    set: (p, body) => docRef(p).set(body),
    merge: (p, fields) => { db[p] = merge(db[p] || {}, fields); save(p); },
    dump: () => clone(db),
    reset: () => { localStorage.removeItem(KEY); location.reload(); },
  };
})();
