/**
 * @license
 * Copyright 2019 Google LLC
 * SPDX-License-Identifier: BSD-3-Clause
 */
const N = globalThis, I = N.ShadowRoot && (N.ShadyCSS === void 0 || N.ShadyCSS.nativeShadow) && "adoptedStyleSheets" in Document.prototype && "replace" in CSSStyleSheet.prototype, q = Symbol(), F = /* @__PURE__ */ new WeakMap();
let ct = class {
  constructor(t, e, i) {
    if (this._$cssResult$ = !0, i !== q) throw Error("CSSResult is not constructable. Use `unsafeCSS` or `css` instead.");
    this.cssText = t, this.t = e;
  }
  get styleSheet() {
    let t = this.o;
    const e = this.t;
    if (I && t === void 0) {
      const i = e !== void 0 && e.length === 1;
      i && (t = F.get(e)), t === void 0 && ((this.o = t = new CSSStyleSheet()).replaceSync(this.cssText), i && F.set(e, t));
    }
    return t;
  }
  toString() {
    return this.cssText;
  }
};
const $t = (s) => new ct(typeof s == "string" ? s : s + "", void 0, q), ft = (s, ...t) => {
  const e = s.length === 1 ? s[0] : t.reduce((i, r, o) => i + ((n) => {
    if (n._$cssResult$ === !0) return n.cssText;
    if (typeof n == "number") return n;
    throw Error("Value passed to 'css' function must be a 'css' function result: " + n + ". Use 'unsafeCSS' to pass non-literal values, but take care to ensure page security.");
  })(r) + s[o + 1], s[0]);
  return new ct(e, s, q);
}, _t = (s, t) => {
  if (I) s.adoptedStyleSheets = t.map((e) => e instanceof CSSStyleSheet ? e : e.styleSheet);
  else for (const e of t) {
    const i = document.createElement("style"), r = N.litNonce;
    r !== void 0 && i.setAttribute("nonce", r), i.textContent = e.cssText, s.appendChild(i);
  }
}, X = I ? (s) => s : (s) => s instanceof CSSStyleSheet ? ((t) => {
  let e = "";
  for (const i of t.cssRules) e += i.cssText;
  return $t(e);
})(s) : s;
/**
 * @license
 * Copyright 2017 Google LLC
 * SPDX-License-Identifier: BSD-3-Clause
 */
const { is: yt, defineProperty: gt, getOwnPropertyDescriptor: mt, getOwnPropertyNames: vt, getOwnPropertySymbols: wt, getPrototypeOf: At } = Object, y = globalThis, G = y.trustedTypes, bt = G ? G.emptyScript : "", L = y.reactiveElementPolyfillSupport, S = (s, t) => s, H = { toAttribute(s, t) {
  switch (t) {
    case Boolean:
      s = s ? bt : null;
      break;
    case Object:
    case Array:
      s = s == null ? s : JSON.stringify(s);
  }
  return s;
}, fromAttribute(s, t) {
  let e = s;
  switch (t) {
    case Boolean:
      e = s !== null;
      break;
    case Number:
      e = s === null ? null : Number(s);
      break;
    case Object:
    case Array:
      try {
        e = JSON.parse(s);
      } catch {
        e = null;
      }
  }
  return e;
} }, V = (s, t) => !yt(s, t), Q = { attribute: !0, type: String, converter: H, reflect: !1, useDefault: !1, hasChanged: V };
Symbol.metadata ?? (Symbol.metadata = Symbol("metadata")), y.litPropertyMetadata ?? (y.litPropertyMetadata = /* @__PURE__ */ new WeakMap());
let A = class extends HTMLElement {
  static addInitializer(t) {
    this._$Ei(), (this.l ?? (this.l = [])).push(t);
  }
  static get observedAttributes() {
    return this.finalize(), this._$Eh && [...this._$Eh.keys()];
  }
  static createProperty(t, e = Q) {
    if (e.state && (e.attribute = !1), this._$Ei(), this.prototype.hasOwnProperty(t) && ((e = Object.create(e)).wrapped = !0), this.elementProperties.set(t, e), !e.noAccessor) {
      const i = Symbol(), r = this.getPropertyDescriptor(t, i, e);
      r !== void 0 && gt(this.prototype, t, r);
    }
  }
  static getPropertyDescriptor(t, e, i) {
    const { get: r, set: o } = mt(this.prototype, t) ?? { get() {
      return this[e];
    }, set(n) {
      this[e] = n;
    } };
    return { get: r, set(n) {
      const c = r == null ? void 0 : r.call(this);
      o == null || o.call(this, n), this.requestUpdate(t, c, i);
    }, configurable: !0, enumerable: !0 };
  }
  static getPropertyOptions(t) {
    return this.elementProperties.get(t) ?? Q;
  }
  static _$Ei() {
    if (this.hasOwnProperty(S("elementProperties"))) return;
    const t = At(this);
    t.finalize(), t.l !== void 0 && (this.l = [...t.l]), this.elementProperties = new Map(t.elementProperties);
  }
  static finalize() {
    if (this.hasOwnProperty(S("finalized"))) return;
    if (this.finalized = !0, this._$Ei(), this.hasOwnProperty(S("properties"))) {
      const e = this.properties, i = [...vt(e), ...wt(e)];
      for (const r of i) this.createProperty(r, e[r]);
    }
    const t = this[Symbol.metadata];
    if (t !== null) {
      const e = litPropertyMetadata.get(t);
      if (e !== void 0) for (const [i, r] of e) this.elementProperties.set(i, r);
    }
    this._$Eh = /* @__PURE__ */ new Map();
    for (const [e, i] of this.elementProperties) {
      const r = this._$Eu(e, i);
      r !== void 0 && this._$Eh.set(r, e);
    }
    this.elementStyles = this.finalizeStyles(this.styles);
  }
  static finalizeStyles(t) {
    const e = [];
    if (Array.isArray(t)) {
      const i = new Set(t.flat(1 / 0).reverse());
      for (const r of i) e.unshift(X(r));
    } else t !== void 0 && e.push(X(t));
    return e;
  }
  static _$Eu(t, e) {
    const i = e.attribute;
    return i === !1 ? void 0 : typeof i == "string" ? i : typeof t == "string" ? t.toLowerCase() : void 0;
  }
  constructor() {
    super(), this._$Ep = void 0, this.isUpdatePending = !1, this.hasUpdated = !1, this._$Em = null, this._$Ev();
  }
  _$Ev() {
    var t;
    this._$ES = new Promise((e) => this.enableUpdating = e), this._$AL = /* @__PURE__ */ new Map(), this._$E_(), this.requestUpdate(), (t = this.constructor.l) == null || t.forEach((e) => e(this));
  }
  addController(t) {
    var e;
    (this._$EO ?? (this._$EO = /* @__PURE__ */ new Set())).add(t), this.renderRoot !== void 0 && this.isConnected && ((e = t.hostConnected) == null || e.call(t));
  }
  removeController(t) {
    var e;
    (e = this._$EO) == null || e.delete(t);
  }
  _$E_() {
    const t = /* @__PURE__ */ new Map(), e = this.constructor.elementProperties;
    for (const i of e.keys()) this.hasOwnProperty(i) && (t.set(i, this[i]), delete this[i]);
    t.size > 0 && (this._$Ep = t);
  }
  createRenderRoot() {
    const t = this.shadowRoot ?? this.attachShadow(this.constructor.shadowRootOptions);
    return _t(t, this.constructor.elementStyles), t;
  }
  connectedCallback() {
    var t;
    this.renderRoot ?? (this.renderRoot = this.createRenderRoot()), this.enableUpdating(!0), (t = this._$EO) == null || t.forEach((e) => {
      var i;
      return (i = e.hostConnected) == null ? void 0 : i.call(e);
    });
  }
  enableUpdating(t) {
  }
  disconnectedCallback() {
    var t;
    (t = this._$EO) == null || t.forEach((e) => {
      var i;
      return (i = e.hostDisconnected) == null ? void 0 : i.call(e);
    });
  }
  attributeChangedCallback(t, e, i) {
    this._$AK(t, i);
  }
  _$ET(t, e) {
    var o;
    const i = this.constructor.elementProperties.get(t), r = this.constructor._$Eu(t, i);
    if (r !== void 0 && i.reflect === !0) {
      const n = (((o = i.converter) == null ? void 0 : o.toAttribute) !== void 0 ? i.converter : H).toAttribute(e, i.type);
      this._$Em = t, n == null ? this.removeAttribute(r) : this.setAttribute(r, n), this._$Em = null;
    }
  }
  _$AK(t, e) {
    var o, n;
    const i = this.constructor, r = i._$Eh.get(t);
    if (r !== void 0 && this._$Em !== r) {
      const c = i.getPropertyOptions(r), a = typeof c.converter == "function" ? { fromAttribute: c.converter } : ((o = c.converter) == null ? void 0 : o.fromAttribute) !== void 0 ? c.converter : H;
      this._$Em = r;
      const d = a.fromAttribute(e, c.type);
      this[r] = d ?? ((n = this._$Ej) == null ? void 0 : n.get(r)) ?? d, this._$Em = null;
    }
  }
  requestUpdate(t, e, i, r = !1, o) {
    var n;
    if (t !== void 0) {
      const c = this.constructor;
      if (r === !1 && (o = this[t]), i ?? (i = c.getPropertyOptions(t)), !((i.hasChanged ?? V)(o, e) || i.useDefault && i.reflect && o === ((n = this._$Ej) == null ? void 0 : n.get(t)) && !this.hasAttribute(c._$Eu(t, i)))) return;
      this.C(t, e, i);
    }
    this.isUpdatePending === !1 && (this._$ES = this._$EP());
  }
  C(t, e, { useDefault: i, reflect: r, wrapped: o }, n) {
    i && !(this._$Ej ?? (this._$Ej = /* @__PURE__ */ new Map())).has(t) && (this._$Ej.set(t, n ?? e ?? this[t]), o !== !0 || n !== void 0) || (this._$AL.has(t) || (this.hasUpdated || i || (e = void 0), this._$AL.set(t, e)), r === !0 && this._$Em !== t && (this._$Eq ?? (this._$Eq = /* @__PURE__ */ new Set())).add(t));
  }
  async _$EP() {
    this.isUpdatePending = !0;
    try {
      await this._$ES;
    } catch (e) {
      Promise.reject(e);
    }
    const t = this.scheduleUpdate();
    return t != null && await t, !this.isUpdatePending;
  }
  scheduleUpdate() {
    return this.performUpdate();
  }
  performUpdate() {
    var i;
    if (!this.isUpdatePending) return;
    if (!this.hasUpdated) {
      if (this.renderRoot ?? (this.renderRoot = this.createRenderRoot()), this._$Ep) {
        for (const [o, n] of this._$Ep) this[o] = n;
        this._$Ep = void 0;
      }
      const r = this.constructor.elementProperties;
      if (r.size > 0) for (const [o, n] of r) {
        const { wrapped: c } = n, a = this[o];
        c !== !0 || this._$AL.has(o) || a === void 0 || this.C(o, void 0, n, a);
      }
    }
    let t = !1;
    const e = this._$AL;
    try {
      t = this.shouldUpdate(e), t ? (this.willUpdate(e), (i = this._$EO) == null || i.forEach((r) => {
        var o;
        return (o = r.hostUpdate) == null ? void 0 : o.call(r);
      }), this.update(e)) : this._$EM();
    } catch (r) {
      throw t = !1, this._$EM(), r;
    }
    t && this._$AE(e);
  }
  willUpdate(t) {
  }
  _$AE(t) {
    var e;
    (e = this._$EO) == null || e.forEach((i) => {
      var r;
      return (r = i.hostUpdated) == null ? void 0 : r.call(i);
    }), this.hasUpdated || (this.hasUpdated = !0, this.firstUpdated(t)), this.updated(t);
  }
  _$EM() {
    this._$AL = /* @__PURE__ */ new Map(), this.isUpdatePending = !1;
  }
  get updateComplete() {
    return this.getUpdateComplete();
  }
  getUpdateComplete() {
    return this._$ES;
  }
  shouldUpdate(t) {
    return !0;
  }
  update(t) {
    this._$Eq && (this._$Eq = this._$Eq.forEach((e) => this._$ET(e, this[e]))), this._$EM();
  }
  updated(t) {
  }
  firstUpdated(t) {
  }
};
A.elementStyles = [], A.shadowRootOptions = { mode: "open" }, A[S("elementProperties")] = /* @__PURE__ */ new Map(), A[S("finalized")] = /* @__PURE__ */ new Map(), L == null || L({ ReactiveElement: A }), (y.reactiveElementVersions ?? (y.reactiveElementVersions = [])).push("2.1.2");
/**
 * @license
 * Copyright 2017 Google LLC
 * SPDX-License-Identifier: BSD-3-Clause
 */
const C = globalThis, tt = (s) => s, R = C.trustedTypes, et = R ? R.createPolicy("lit-html", { createHTML: (s) => s }) : void 0, lt = "$lit$", _ = `lit$${Math.random().toFixed(9).slice(2)}$`, ht = "?" + _, xt = `<${ht}>`, w = document, k = () => w.createComment(""), z = (s) => s === null || typeof s != "object" && typeof s != "function", Z = Array.isArray, Et = (s) => Z(s) || typeof (s == null ? void 0 : s[Symbol.iterator]) == "function", D = `[ 	
\f\r]`, E = /<(?:(!--|\/[^a-zA-Z])|(\/?[a-zA-Z][^>\s]*)|(\/?$))/g, st = /-->/g, it = />/g, g = RegExp(`>|${D}(?:([^\\s"'>=/]+)(${D}*=${D}*(?:[^ 	
\f\r"'\`<>=]|("|')|))|$)`, "g"), rt = /'/g, nt = /"/g, dt = /^(?:script|style|textarea|title)$/i, St = (s) => (t, ...e) => ({ _$litType$: s, strings: t, values: e }), u = St(1), b = Symbol.for("lit-noChange"), l = Symbol.for("lit-nothing"), ot = /* @__PURE__ */ new WeakMap(), m = w.createTreeWalker(w, 129);
function pt(s, t) {
  if (!Z(s) || !s.hasOwnProperty("raw")) throw Error("invalid template strings array");
  return et !== void 0 ? et.createHTML(t) : t;
}
const Ct = (s, t) => {
  const e = s.length - 1, i = [];
  let r, o = t === 2 ? "<svg>" : t === 3 ? "<math>" : "", n = E;
  for (let c = 0; c < e; c++) {
    const a = s[c];
    let d, p, h = -1, $ = 0;
    for (; $ < a.length && (n.lastIndex = $, p = n.exec(a), p !== null); ) $ = n.lastIndex, n === E ? p[1] === "!--" ? n = st : p[1] !== void 0 ? n = it : p[2] !== void 0 ? (dt.test(p[2]) && (r = RegExp("</" + p[2], "g")), n = g) : p[3] !== void 0 && (n = g) : n === g ? p[0] === ">" ? (n = r ?? E, h = -1) : p[1] === void 0 ? h = -2 : (h = n.lastIndex - p[2].length, d = p[1], n = p[3] === void 0 ? g : p[3] === '"' ? nt : rt) : n === nt || n === rt ? n = g : n === st || n === it ? n = E : (n = g, r = void 0);
    const f = n === g && s[c + 1].startsWith("/>") ? " " : "";
    o += n === E ? a + xt : h >= 0 ? (i.push(d), a.slice(0, h) + lt + a.slice(h) + _ + f) : a + _ + (h === -2 ? c : f);
  }
  return [pt(s, o + (s[e] || "<?>") + (t === 2 ? "</svg>" : t === 3 ? "</math>" : "")), i];
};
class O {
  constructor({ strings: t, _$litType$: e }, i) {
    let r;
    this.parts = [];
    let o = 0, n = 0;
    const c = t.length - 1, a = this.parts, [d, p] = Ct(t, e);
    if (this.el = O.createElement(d, i), m.currentNode = this.el.content, e === 2 || e === 3) {
      const h = this.el.content.firstChild;
      h.replaceWith(...h.childNodes);
    }
    for (; (r = m.nextNode()) !== null && a.length < c; ) {
      if (r.nodeType === 1) {
        if (r.hasAttributes()) for (const h of r.getAttributeNames()) if (h.endsWith(lt)) {
          const $ = p[n++], f = r.getAttribute(h).split(_), M = /([.?@])?(.*)/.exec($);
          a.push({ type: 1, index: o, name: M[2], strings: f, ctor: M[1] === "." ? kt : M[1] === "?" ? zt : M[1] === "@" ? Ot : j }), r.removeAttribute(h);
        } else h.startsWith(_) && (a.push({ type: 6, index: o }), r.removeAttribute(h));
        if (dt.test(r.tagName)) {
          const h = r.textContent.split(_), $ = h.length - 1;
          if ($ > 0) {
            r.textContent = R ? R.emptyScript : "";
            for (let f = 0; f < $; f++) r.append(h[f], k()), m.nextNode(), a.push({ type: 2, index: ++o });
            r.append(h[$], k());
          }
        }
      } else if (r.nodeType === 8) if (r.data === ht) a.push({ type: 2, index: o });
      else {
        let h = -1;
        for (; (h = r.data.indexOf(_, h + 1)) !== -1; ) a.push({ type: 7, index: o }), h += _.length - 1;
      }
      o++;
    }
  }
  static createElement(t, e) {
    const i = w.createElement("template");
    return i.innerHTML = t, i;
  }
}
function x(s, t, e = s, i) {
  var n, c;
  if (t === b) return t;
  let r = i !== void 0 ? (n = e._$Co) == null ? void 0 : n[i] : e._$Cl;
  const o = z(t) ? void 0 : t._$litDirective$;
  return (r == null ? void 0 : r.constructor) !== o && ((c = r == null ? void 0 : r._$AO) == null || c.call(r, !1), o === void 0 ? r = void 0 : (r = new o(s), r._$AT(s, e, i)), i !== void 0 ? (e._$Co ?? (e._$Co = []))[i] = r : e._$Cl = r), r !== void 0 && (t = x(s, r._$AS(s, t.values), r, i)), t;
}
class Pt {
  constructor(t, e) {
    this._$AV = [], this._$AN = void 0, this._$AD = t, this._$AM = e;
  }
  get parentNode() {
    return this._$AM.parentNode;
  }
  get _$AU() {
    return this._$AM._$AU;
  }
  u(t) {
    const { el: { content: e }, parts: i } = this._$AD, r = ((t == null ? void 0 : t.creationScope) ?? w).importNode(e, !0);
    m.currentNode = r;
    let o = m.nextNode(), n = 0, c = 0, a = i[0];
    for (; a !== void 0; ) {
      if (n === a.index) {
        let d;
        a.type === 2 ? d = new T(o, o.nextSibling, this, t) : a.type === 1 ? d = new a.ctor(o, a.name, a.strings, this, t) : a.type === 6 && (d = new Ut(o, this, t)), this._$AV.push(d), a = i[++c];
      }
      n !== (a == null ? void 0 : a.index) && (o = m.nextNode(), n++);
    }
    return m.currentNode = w, r;
  }
  p(t) {
    let e = 0;
    for (const i of this._$AV) i !== void 0 && (i.strings !== void 0 ? (i._$AI(t, i, e), e += i.strings.length - 2) : i._$AI(t[e])), e++;
  }
}
class T {
  get _$AU() {
    var t;
    return ((t = this._$AM) == null ? void 0 : t._$AU) ?? this._$Cv;
  }
  constructor(t, e, i, r) {
    this.type = 2, this._$AH = l, this._$AN = void 0, this._$AA = t, this._$AB = e, this._$AM = i, this.options = r, this._$Cv = (r == null ? void 0 : r.isConnected) ?? !0;
  }
  get parentNode() {
    let t = this._$AA.parentNode;
    const e = this._$AM;
    return e !== void 0 && (t == null ? void 0 : t.nodeType) === 11 && (t = e.parentNode), t;
  }
  get startNode() {
    return this._$AA;
  }
  get endNode() {
    return this._$AB;
  }
  _$AI(t, e = this) {
    t = x(this, t, e), z(t) ? t === l || t == null || t === "" ? (this._$AH !== l && this._$AR(), this._$AH = l) : t !== this._$AH && t !== b && this._(t) : t._$litType$ !== void 0 ? this.$(t) : t.nodeType !== void 0 ? this.T(t) : Et(t) ? this.k(t) : this._(t);
  }
  O(t) {
    return this._$AA.parentNode.insertBefore(t, this._$AB);
  }
  T(t) {
    this._$AH !== t && (this._$AR(), this._$AH = this.O(t));
  }
  _(t) {
    this._$AH !== l && z(this._$AH) ? this._$AA.nextSibling.data = t : this.T(w.createTextNode(t)), this._$AH = t;
  }
  $(t) {
    var o;
    const { values: e, _$litType$: i } = t, r = typeof i == "number" ? this._$AC(t) : (i.el === void 0 && (i.el = O.createElement(pt(i.h, i.h[0]), this.options)), i);
    if (((o = this._$AH) == null ? void 0 : o._$AD) === r) this._$AH.p(e);
    else {
      const n = new Pt(r, this), c = n.u(this.options);
      n.p(e), this.T(c), this._$AH = n;
    }
  }
  _$AC(t) {
    let e = ot.get(t.strings);
    return e === void 0 && ot.set(t.strings, e = new O(t)), e;
  }
  k(t) {
    Z(this._$AH) || (this._$AH = [], this._$AR());
    const e = this._$AH;
    let i, r = 0;
    for (const o of t) r === e.length ? e.push(i = new T(this.O(k()), this.O(k()), this, this.options)) : i = e[r], i._$AI(o), r++;
    r < e.length && (this._$AR(i && i._$AB.nextSibling, r), e.length = r);
  }
  _$AR(t = this._$AA.nextSibling, e) {
    var i;
    for ((i = this._$AP) == null ? void 0 : i.call(this, !1, !0, e); t !== this._$AB; ) {
      const r = tt(t).nextSibling;
      tt(t).remove(), t = r;
    }
  }
  setConnected(t) {
    var e;
    this._$AM === void 0 && (this._$Cv = t, (e = this._$AP) == null || e.call(this, t));
  }
}
class j {
  get tagName() {
    return this.element.tagName;
  }
  get _$AU() {
    return this._$AM._$AU;
  }
  constructor(t, e, i, r, o) {
    this.type = 1, this._$AH = l, this._$AN = void 0, this.element = t, this.name = e, this._$AM = r, this.options = o, i.length > 2 || i[0] !== "" || i[1] !== "" ? (this._$AH = Array(i.length - 1).fill(new String()), this.strings = i) : this._$AH = l;
  }
  _$AI(t, e = this, i, r) {
    const o = this.strings;
    let n = !1;
    if (o === void 0) t = x(this, t, e, 0), n = !z(t) || t !== this._$AH && t !== b, n && (this._$AH = t);
    else {
      const c = t;
      let a, d;
      for (t = o[0], a = 0; a < o.length - 1; a++) d = x(this, c[i + a], e, a), d === b && (d = this._$AH[a]), n || (n = !z(d) || d !== this._$AH[a]), d === l ? t = l : t !== l && (t += (d ?? "") + o[a + 1]), this._$AH[a] = d;
    }
    n && !r && this.j(t);
  }
  j(t) {
    t === l ? this.element.removeAttribute(this.name) : this.element.setAttribute(this.name, t ?? "");
  }
}
class kt extends j {
  constructor() {
    super(...arguments), this.type = 3;
  }
  j(t) {
    this.element[this.name] = t === l ? void 0 : t;
  }
}
class zt extends j {
  constructor() {
    super(...arguments), this.type = 4;
  }
  j(t) {
    this.element.toggleAttribute(this.name, !!t && t !== l);
  }
}
class Ot extends j {
  constructor(t, e, i, r, o) {
    super(t, e, i, r, o), this.type = 5;
  }
  _$AI(t, e = this) {
    if ((t = x(this, t, e, 0) ?? l) === b) return;
    const i = this._$AH, r = t === l && i !== l || t.capture !== i.capture || t.once !== i.once || t.passive !== i.passive, o = t !== l && (i === l || r);
    r && this.element.removeEventListener(this.name, this, i), o && this.element.addEventListener(this.name, this, t), this._$AH = t;
  }
  handleEvent(t) {
    var e;
    typeof this._$AH == "function" ? this._$AH.call(((e = this.options) == null ? void 0 : e.host) ?? this.element, t) : this._$AH.handleEvent(t);
  }
}
class Ut {
  constructor(t, e, i) {
    this.element = t, this.type = 6, this._$AN = void 0, this._$AM = e, this.options = i;
  }
  get _$AU() {
    return this._$AM._$AU;
  }
  _$AI(t) {
    x(this, t);
  }
}
const B = C.litHtmlPolyfillSupport;
B == null || B(O, T), (C.litHtmlVersions ?? (C.litHtmlVersions = [])).push("3.3.2");
const Tt = (s, t, e) => {
  const i = (e == null ? void 0 : e.renderBefore) ?? t;
  let r = i._$litPart$;
  if (r === void 0) {
    const o = (e == null ? void 0 : e.renderBefore) ?? null;
    i._$litPart$ = r = new T(t.insertBefore(k(), o), o, void 0, e ?? {});
  }
  return r._$AI(s), r;
};
/**
 * @license
 * Copyright 2017 Google LLC
 * SPDX-License-Identifier: BSD-3-Clause
 */
const v = globalThis;
class P extends A {
  constructor() {
    super(...arguments), this.renderOptions = { host: this }, this._$Do = void 0;
  }
  createRenderRoot() {
    var e;
    const t = super.createRenderRoot();
    return (e = this.renderOptions).renderBefore ?? (e.renderBefore = t.firstChild), t;
  }
  update(t) {
    const e = this.render();
    this.hasUpdated || (this.renderOptions.isConnected = this.isConnected), super.update(t), this._$Do = Tt(e, this.renderRoot, this.renderOptions);
  }
  connectedCallback() {
    var t;
    super.connectedCallback(), (t = this._$Do) == null || t.setConnected(!0);
  }
  disconnectedCallback() {
    var t;
    super.disconnectedCallback(), (t = this._$Do) == null || t.setConnected(!1);
  }
  render() {
    return b;
  }
}
var at;
P._$litElement$ = !0, P.finalized = !0, (at = v.litElementHydrateSupport) == null || at.call(v, { LitElement: P });
const W = v.litElementPolyfillSupport;
W == null || W({ LitElement: P });
(v.litElementVersions ?? (v.litElementVersions = [])).push("4.2.2");
/**
 * @license
 * Copyright 2017 Google LLC
 * SPDX-License-Identifier: BSD-3-Clause
 */
const Mt = (s) => (t, e) => {
  e !== void 0 ? e.addInitializer(() => {
    customElements.define(s, t);
  }) : customElements.define(s, t);
};
/**
 * @license
 * Copyright 2017 Google LLC
 * SPDX-License-Identifier: BSD-3-Clause
 */
const Nt = { attribute: !0, type: String, converter: H, reflect: !1, hasChanged: V }, Ht = (s = Nt, t, e) => {
  const { kind: i, metadata: r } = e;
  let o = globalThis.litPropertyMetadata.get(r);
  if (o === void 0 && globalThis.litPropertyMetadata.set(r, o = /* @__PURE__ */ new Map()), i === "setter" && ((s = Object.create(s)).wrapped = !0), o.set(e.name, s), i === "accessor") {
    const { name: n } = e;
    return { set(c) {
      const a = t.get.call(this);
      t.set.call(this, c), this.requestUpdate(n, a, s, !0, c);
    }, init(c) {
      return c !== void 0 && this.C(n, void 0, s, c), c;
    } };
  }
  if (i === "setter") {
    const { name: n } = e;
    return function(c) {
      const a = this[n];
      t.call(this, c), this.requestUpdate(n, a, s, !0, c);
    };
  }
  throw Error("Unsupported decorator location: " + i);
};
function ut(s) {
  return (t, e) => typeof e == "object" ? Ht(s, t, e) : ((i, r, o) => {
    const n = r.hasOwnProperty(o);
    return r.constructor.createProperty(o, i), n ? Object.getOwnPropertyDescriptor(r, o) : void 0;
  })(s, t, e);
}
/**
 * @license
 * Copyright 2017 Google LLC
 * SPDX-License-Identifier: BSD-3-Clause
 */
function Rt(s) {
  return ut({ ...s, state: !0, attribute: !1 });
}
function jt(s) {
  if (/^\d{2}\.\d{2}\.\d{4}$/.test(s)) return s;
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
    const [t, e, i] = s.split("-");
    return `${i}.${e}.${t}`;
  }
  return s;
}
function Lt(s) {
  return jt(s).replace(/^(\d{2}\.\d{2})\.\d{4}$/, "$1");
}
const Dt = {
  exam: "Sprawdzian",
  quiz: "Kartkówka",
  class_test: "Praca klasowa",
  assessment: "Praca kontrolna",
  essay_test: "Wypracowanie",
  test: "Test"
};
function Bt(s) {
  return Dt[s] ?? "Sprawdzian";
}
const K = {
  cancelled: { icon: "❌", label: "Odwołane" },
  substitution: { icon: "🔄", label: "Zastępstwo" },
  lesson_shift: { icon: "↔️", label: "Przesunięcie" },
  trip: { icon: "🚌", label: "Wycieczka" },
  parent_meeting: { icon: "👪", label: "Zebranie" }
};
function Wt(s) {
  var t;
  return ((t = K[s]) == null ? void 0 : t.icon) ?? "📌";
}
function It(s) {
  var t;
  return ((t = K[s]) == null ? void 0 : t.label) ?? "Wydarzenie";
}
function qt(s) {
  return s <= 0 ? "dziś" : s === 1 ? "jutro" : `za ${s} dni`;
}
function Vt(s) {
  return s <= 1 ? "urgent" : s <= 3 ? "soon" : "later";
}
function J(s) {
  return s.filter((t) => (t.days_until ?? 0) >= 0).sort((t, e) => t.date.localeCompare(e.date));
}
function Zt(s) {
  return J(s.filter((t) => t.is_exam));
}
function Kt(s) {
  return J(s.filter((t) => t.event_type === "reading"));
}
function Jt(s) {
  return J(s.filter((t) => t.event_type in K));
}
const Yt = {
  poniedziałek: "pn",
  wtorek: "wt",
  środa: "śr",
  czwartek: "czw",
  piątek: "pt",
  sobota: "sob",
  niedziela: "nd"
};
function Ft(s) {
  return Yt[s] ?? s;
}
var Xt = Object.defineProperty, Gt = Object.getOwnPropertyDescriptor, Y = (s, t, e, i) => {
  for (var r = i > 1 ? void 0 : i ? Gt(t, e) : t, o = s.length - 1, n; o >= 0; o--)
    (n = s[o]) && (r = (i ? n(t, e, r) : n(r)) || r);
  return i && r && Xt(t, e, r), r;
};
let U = class extends P {
  static getStubConfig() {
    return { type: "librus-schedule-card", entity: "" };
  }
  setConfig(s) {
    if (!s.entity) throw new Error("entity jest wymagany (sensor.<uczeń>_terminarz)");
    this._config = s;
  }
  getCardSize() {
    return 4;
  }
  _renderWhen(s) {
    return u`<div class="when ${Vt(s.days_until)}">
      <span class="days">${qt(s.days_until)}</span>
      <span class="date">${s.weekday ? Ft(s.weekday) + " " : ""}${Lt(s.date)}</span>
    </div>`;
  }
  _renderExam(s) {
    return u`<li class="row">
      ${this._renderWhen(s)}
      <div class="what">
        <div class="headline">
          <span class="kind kind-${s.event_type}">${Bt(s.event_type)}</span>
          <span class="subject">${s.subject}</span>
        </div>
        ${s.description ? u`<div class="desc" title="${s.description}">${s.description}</div>` : l}
      </div>
    </li>`;
  }
  _renderReading(s) {
    const t = s.description || s.title;
    return u`<li class="row">
      ${this._renderWhen(s)}
      <div class="what">
        <div class="headline"><span class="subject">${s.subject || "Lektura"}</span></div>
        <div class="desc reading" title="${t}">📖 ${t}</div>
      </div>
    </li>`;
  }
  _renderNotice(s) {
    const t = [s.subject, s.title].filter((e, i, r) => e && r.indexOf(e) === i).join(" — ");
    return u`<li class="row">
      ${this._renderWhen(s)}
      <div class="what">
        <div class="headline">
          <span class="kind kind-${s.event_type}">${Wt(s.event_type)} ${It(s.event_type)}</span>
          <span class="subject">${t}</span>
        </div>
        ${s.description ? u`<div class="desc" title="${s.description}">${s.description}</div>` : l}
      </div>
    </li>`;
  }
  _renderSection(s, t, e, i) {
    return u`<section>
      <h3>${s}${t.length ? u` <span class="count">${t.length}</span>` : l}</h3>
      ${t.length ? u`<ul>${t.map(i)}</ul>` : u`<div class="empty">${e}</div>`}
    </section>`;
  }
  render() {
    var n, c;
    if (!this._config || !this.hass) return l;
    const s = this.hass.states[this._config.entity];
    if (!s)
      return u`<ha-card><div class="empty pad">Brak encji ${this._config.entity}</div></ha-card>`;
    const t = ((n = s.attributes) == null ? void 0 : n.events) ?? [], e = !!((c = s.attributes) != null && c.events_truncated), i = this._config.show_exams !== !1, r = this._config.show_readings !== !1, o = this._config.show_notices !== !1 ? Jt(t) : [];
    return u`
      <ha-card>
        <div class="card-header">${this._config.title ?? "Sprawdziany i lektury"}</div>
        ${i ? this._renderSection(
      "Sprawdziany",
      Zt(t),
      "Brak zapowiedzianych sprawdzianów",
      (a) => this._renderExam(a)
    ) : l}
        ${r ? this._renderSection(
      "Lektury",
      Kt(t),
      "Brak lektur w terminarzu",
      (a) => this._renderReading(a)
    ) : l}
        ${o.length ? this._renderSection("Zmiany i wydarzenia", o, "", (a) => this._renderNotice(a)) : l}
        ${e ? u`<div class="note">Terminarz przycięty — dalsze wpisy są w kalendarzu „Terminarz”.</div>` : l}
      </ha-card>
    `;
  }
};
U.styles = ft`
    :host { display: block; }
    ha-card { padding: 0 0 8px; }

    .card-header {
      padding: 12px 16px 4px;
      font-size: 1.1em;
      font-weight: 500;
      color: var(--primary-text-color);
    }

    section { padding: 4px 16px 0; }
    h3 {
      margin: 8px 0 4px;
      font-size: 0.8em;
      font-weight: 600;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      color: var(--secondary-text-color);
    }
    .count {
      display: inline-block;
      min-width: 1.4em;
      padding: 0 5px;
      border-radius: 9px;
      background: var(--secondary-background-color, #eee);
      text-align: center;
      font-weight: 600;
    }

    ul { list-style: none; margin: 0; padding: 0; }
    .row {
      display: flex;
      gap: 12px;
      align-items: flex-start;
      padding: 7px 0;
      border-top: 1px solid var(--divider-color, #e0e0e0);
    }
    .row:first-child { border-top: none; }

    .when {
      flex: 0 0 76px;
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 3px 4px;
      border-radius: 8px;
      background: var(--when-bg);
      color: var(--when-fg);
    }
    .when .days { font-weight: 700; font-size: 0.9em; white-space: nowrap; }
    .when .date { font-size: 0.75em; opacity: 0.85; white-space: nowrap; }
    .when.urgent { --when-bg: var(--error-color, #db4437); --when-fg: #fff; }
    .when.soon   { --when-bg: var(--warning-color, #ffa600); --when-fg: #fff; }
    .when.later  {
      --when-bg: var(--secondary-background-color, #f2f2f2);
      --when-fg: var(--primary-text-color);
    }

    .what { flex: 1 1 auto; min-width: 0; }
    .headline { display: flex; gap: 6px; align-items: baseline; flex-wrap: wrap; }
    .kind { font-weight: 600; color: var(--primary-text-color); }
    .kind-quiz { color: var(--warning-color, #ffa600); }
    .kind-cancelled { color: var(--error-color, #db4437); }
    .subject { color: var(--primary-text-color); }
    .kind + .subject { color: var(--secondary-text-color); }
    .desc {
      font-size: 0.85em;
      color: var(--secondary-text-color);
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
      word-break: break-word;
    }
    .desc.reading { color: var(--primary-text-color); }

    .empty { font-size: 0.85em; color: var(--secondary-text-color); padding: 4px 0 8px; }
    .empty.pad { padding: 16px; }
    .note {
      margin: 6px 16px 0;
      font-size: 0.75em;
      color: var(--secondary-text-color);
    }
  `;
Y([
  ut({ attribute: !1 })
], U.prototype, "hass", 2);
Y([
  Rt()
], U.prototype, "_config", 2);
U = Y([
  Mt("librus-schedule-card")
], U);
window.customCards ?? (window.customCards = []);
window.customCards.push({
  type: "librus-schedule-card",
  name: "Librus — Sprawdziany i lektury",
  description: "Nadchodzące sprawdziany i kartkówki z liczbą dni do terminu, lektury oraz odwołania, zastępstwa, wycieczki i zebrania z terminarza."
});
export {
  U as LibrusScheduleCard
};
