// The account workspace: draws the view JSON of docs/account-workspace.md and
// sends events back. No business logic lives here. Totals, states and ratios
// arrive already decided; this file lays them out and says what was clicked.
//
//   mount(root, {view, evidence, download, error}, send)  -> {update(next), destroy()}
//   mountIntake(root, {recent, sample_available, busy, error}, send) -> {update(next), destroy()}
//   loadFonts(base)  base: URL of the fonts folder, or {400: dataUrl, 600: ..., 700: ...}

/* ------------------------------------------------------------------ patching
   The host re-sends the whole view after every event. Nodes are matched and
   patched in place, so focus, caret, selection and scroll survive. */

const SVG = 'http://www.w3.org/2000/svg'

function h(tag, props, ...kids) {
  const list = []
  const add = (kid) => {
    if (kid == null || kid === false || kid === '') return
    if (Array.isArray(kid)) kid.forEach(add)
    else list.push(typeof kid === 'object' ? kid : { tag: null, text: String(kid) })
  }
  kids.forEach(add)
  return { tag, props: props || {}, kids: list, key: props ? props.key : undefined }
}

function create(node, doc, svg) {
  if (node.tag === null) return doc.createTextNode(node.text)
  const inSvg = svg || node.tag === 'svg'
  const el = inSvg ? doc.createElementNS(SVG, node.tag) : doc.createElement(node.tag)
  el.__tag = node.tag
  el.__key = node.key
  el.__props = {}
  el.__on = {}
  patchElement(el, node, inSvg)
  return el
}

function patchElement(el, node, svg) {
  const before = el.__props
  const after = node.props
  for (const name in before) if (!(name in after)) setProp(el, name, undefined)
  if (node.tag !== 'textarea') patchKids(el, node.kids, svg)
  for (const name in after) {
    if (name === 'value' || before[name] !== after[name] || name.startsWith('on')) setProp(el, name, after[name])
  }
  el.__props = after
}

function setProp(el, name, value) {
  if (name === 'key') return
  if (name.startsWith('on')) {
    const type = name.slice(2).toLowerCase()
    if (!(type in el.__on)) el.addEventListener(type, (event) => el.__on[type] && el.__on[type](event))
    el.__on[type] = value
  } else if (name === 'value') {
    const focused = el.getRootNode().activeElement === el
    if (!focused && el.value !== (value ?? '')) el.value = value ?? ''
    if (el.tagName === 'INPUT') el.setAttribute('value', value ?? '')
  } else if (name === 'checked') {
    el.checked = !!value
    el.toggleAttribute('checked', !!value)
  } else if (value == null || value === false) el.removeAttribute(name)
  else el.setAttribute(name, value === true ? '' : value)
}

function patchKids(el, kids, svg) {
  const keyed = new Map()
  const loose = []
  for (const child of el.childNodes) {
    if (child.__key != null) keyed.set(child.__key, child)
    else loose.push(child)
  }
  let at = 0
  const matched = kids.map((kid) => {
    if (kid.key != null) {
      const found = keyed.get(kid.key)
      return found && found.__tag === kid.tag ? found : null
    }
    for (let i = at; i < loose.length; i++) {
      const same = kid.tag === null ? loose[i].nodeType === 3 : loose[i].__tag === kid.tag
      if (same) { at = i + 1; return loose[i] }
    }
    return null
  })
  const kept = new Set(matched)
  for (const child of [...el.childNodes]) if (!kept.has(child)) child.remove()
  let cursor = el.firstChild
  kids.forEach((kid, i) => {
    const node = matched[i] || create(kid, el.ownerDocument, svg)
    if (node === cursor) cursor = cursor.nextSibling
    else el.insertBefore(node, cursor)
    if (!matched[i]) return
    if (kid.tag === null) { if (node.data !== kid.text) node.data = kid.text }
    else patchElement(node, kid, svg || kid.tag === 'svg')
  })
}

/* ------------------------------------------------------------------- fonts
   @font-face inside a shadow root is ignored by browsers, so the faces are
   registered on the document. Without them the system sans still lines up. */

const FACES = { 400: 'radio-canada-latin-400-normal.woff2', 600: 'radio-canada-latin-600-normal.woff2', 700: 'radio-canada-latin-700-normal.woff2' }
let fontsAsked = false

export function loadFonts(base) {
  if (typeof document === 'undefined' || typeof FontFace === 'undefined' || !document.fonts) return
  if (base === undefined) {
    if (fontsAsked) return
    try { base = new URL('./fonts/', import.meta.url).href } catch { return }
  }
  fontsAsked = true
  for (const weight in FACES) {
    const src = typeof base === 'string' ? base.replace(/\/?$/, '/') + FACES[weight] : base[weight]
    if (!src) continue
    const face = new FontFace('LL Radio Canada', `url("${src}") format("woff2")`, { weight, display: 'swap' })
    face.load().then((ready) => document.fonts.add(ready)).catch(() => {})
  }
}

/* ------------------------------------------------------------------ wording */

const LINES = {
  GL: ['General liability', 'GL'], AUTO: ['Auto', 'Auto'], WC: ['Workers\u2019 comp', 'WC'],
  PROPERTY: ['Property', 'Property'], UMBRELLA: ['Umbrella', 'Umbrella'],
}
const lineName = (code) => (LINES[code] ? LINES[code][0] : code || 'Line not known')
const lineShort = (code) => (LINES[code] ? LINES[code][1] : code || '')

// The view names a claim's figures briefly; edits and evidence use the schema's names.
const FIELD = {
  number: 'claim_number', date_of_loss: 'date_of_loss', description: 'loss_description', status: 'claim_status',
  paid: 'paid_total', reserve: 'reserve_total', recovery: 'recovery_total', incurred: 'incurred_total',
}
const SHORT = Object.fromEntries(Object.entries(FIELD).map(([short, full]) => [full, short]))
const FIELD_NAME = {
  claim_number: 'claim number', date_of_loss: 'date of loss', loss_description: 'description', claim_status: 'status',
  paid_total: 'total paid', reserve_total: 'total reserve', recovery_total: 'recoveries', incurred_total: 'total incurred',
}
const MONEY = new Set(['paid_total', 'reserve_total', 'recovery_total', 'incurred_total'])
const STATUSES = ['OPEN', 'CLOSED', 'CLOSED_PAID', 'REOPENED', 'REPORT_ONLY', 'UNKNOWN']
const statusName = (status) => ({
  OPEN: 'Open', CLOSED: 'Closed', CLOSED_PAID: 'Closed, paid', REOPENED: 'Reopened', REPORT_ONLY: 'Report only', UNKNOWN: 'Not printed',
}[String(status || 'UNKNOWN').toUpperCase()] || status)
// A row id is only unique inside its document; two runs can both have a "p1r8".
const uid = (claim) => `${claim.document_id}~${claim.row_id}`
const isOpen = (claim) => ['OPEN', 'REOPENED'].includes(String(claim.status || '').toUpperCase())

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const date = (iso) => {
  const found = /^(\d{4})-(\d\d)-(\d\d)/.exec(iso || '')
  return found ? `${MONTHS[found[2] - 1]} ${+found[3]}, ${found[1]}` : null
}
const WORDS = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine']
const word = (n) => WORDS[n] ?? String(n)
const count = (n, one, many) => `${n} ${n === 1 ? one : many || one + 's'}`
const sentence = (text) => text.charAt(0).toUpperCase() + text.slice(1)
const listed = (items) => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`)

const cents = (value) => Math.round(Number(value || 0) * 100)
function money(value) {
  if (value == null || value === '') return null
  const found = /^(-?)(\d+)(?:\.(\d+))?$/.exec(String(value))
  if (!found) return String(value)
  return `${found[1] ? '\u2212' : ''}${found[2].replace(/\B(?=(\d{3})+$)/g, ',')}.${(found[3] || '').padEnd(2, '0')}`
}
const whole = (value) => (money(value) || '').replace(/\.00$/, '')
const fromCents = (n) => money((n / 100).toFixed(2))

/** What a person typed, as "18400.00"; null when it is not an amount. */
export function readAmount(text) {
  let raw = String(text).trim().replace(/^\$/, '').replace(/\u2212/g, '-').replace(/\s/g, '')
  if (/^\(.*\)$/.test(raw)) raw = '-' + raw.slice(1, -1)
  if (!/^-?(\d+|\d{1,3}(,\d{3})+)?(\.\d{0,2})?$/.test(raw) || !/\d/.test(raw)) return null
  const [units, part = ''] = raw.replace(/,/g, '').split('.')
  const digits = units.replace('-', '').replace(/^0+(?=\d)/, '') || '0'
  return `${units.startsWith('-') ? '-' : ''}${digits}.${part.padEnd(2, '0')}`
}

/* -------------------------------------------------------------------- marks */

const PEN = { viewBox: '0 0 20 20', fill: 'none', stroke: 'currentColor', 'stroke-width': '2.6', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' }
const tick = (cls = '') => h('svg', { class: `tick ${cls}`, ...PEN },
  h('path', { d: 'M3 11.2 7.6 16 17 3.6', pathLength: '1' }))
const cross = (cls = '') => h('svg', { class: `cross ${cls}`, ...PEN },
  h('path', { d: 'M4 4.5 16 15.5M15.5 4 4.5 16' }))
const chevron = (back) => h('svg', { class: 'chev', ...PEN },
  h('path', { d: back ? 'M12.5 4 6.5 10l6 6' : 'M7.5 4l6 6-6 6' }))
const absent = (text = 'not printed') => h('span', { class: 'absent' }, text)

/* ------------------------------------------------------------- page geometry */

/** Pixel size of an image held in a data URL, read from its header. */
function imageSize(url) {
  const found = /^data:image\/png;base64,(.{44})/.exec(url || '')
  if (!found) return null
  const bytes = atob(found[1])
  const at = (i) => ((bytes.charCodeAt(i) << 24) | (bytes.charCodeAt(i + 1) << 16) | (bytes.charCodeAt(i + 2) << 8) | bytes.charCodeAt(i + 3)) >>> 0
  return { width: at(16), height: at(20) }
}
const pct = (n) => `${(n * 100).toFixed(3)}%`
// The outline stands `gap` pixels clear of the figure it marks.
const place = ([x0, y0, x1, y1], gap = 0) => `left:calc(${pct(x0)} - ${gap}px);top:calc(${pct(y0)} - ${gap}px);width:calc(${pct(x1 - x0)} + ${2 * gap}px);height:calc(${pct(y1 - y0)} + ${2 * gap}px)`

/** One magnified window onto the page: `x`, `y`, `w`, `ht` are page fractions. */
function crop(url, x, y, w, ht, aspect, share, marks) {
  const inside = ([x0, y0, x1, y1]) => [(x0 - x) / w, (y0 - y) / ht, (x1 - x) / w, (y1 - y) / ht]
  return h('div', { class: 'crop', style: `width:${pct(share)}` },
    h('div', { class: 'crop-box', style: `padding-bottom:${pct((ht / w) / aspect)}` },
      h('img', { src: url, alt: '', style: `width:${pct(1 / w)};left:${pct(-x / w)};top:${pct(-y / ht)}` }),
      marks.map((box) => h('i', { class: 'cell-mark', style: place(inside(box), 2) }))))
}

const reduced = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

/* ================================================================ workspace */

export function mount(root, data, send) {
  loadFonts()
  const doc = root.ownerDocument
  const win = doc.defaultView
  const host = doc.createElement('div')
  host.className = 'll'
  root.replaceChildren(host)

  let view = data.view
  let viewText = JSON.stringify(view)
  let nonce = Date.now()
  const mine = new Set()
  const pages = new Map() // "doc|page" -> image
  const proofs = new Map() // selection key -> evidence
  let lastProof = ''
  let bare = null // a printed total with no recorded row: the page to show beside the reason
  let lastError = ''
  let copyTimer = 0
  let hoverTimer = 0
  let focusNext = null
  let stopAdding = null

  const ui = {
    tab: 'history', doc: null, pick: null, proof: null, asking: false, big: false, zoom: 1, size: 'wide',
    edit: null, premium: {}, waiting: [], error: null, notice: null, exporting: false, redact: false, copied: false,
    off: new Set(), open: new Set(), filter: { line: '', year: '', open: false, large: false, row: '' }, active: null, flash: null,
  }

  const emit = (event, scope) => {
    const id = ++nonce
    mine.add(id)
    if (scope) ui.waiting.push({ ...scope, updates: 0 })
    ui.error = null
    send({ ...event, nonce: id })
    return id
  }

  /* ---- lookups */
  const documentOf = (id) => (view.documents || []).find((item) => item.id === id)
  const claimOf = (documentId, rowId) => (rowId ? (view.claims || []).find((item) => item.document_id === documentId && item.row_id === rowId) : undefined)
  const claimAt = (key) => (view.claims || []).find((item) => uid(item) === key)
  const fails = (item) => !!(item && item.tie && item.tie.printed != null && item.tie.ties === false)
  const waitingOn = (test) => ui.waiting.some((item) => item.all || test(item))
  const docWaits = (id) => waitingOn((item) => item.doc === id)
  const cellWaits = (cell) => waitingOn((item) => (item.doc && (cell.document_ids || []).includes(item.doc)) || (item.term && [cell, ...(cell.terms || [])].some((term) => term.term_key === item.term)))
  const typed = (claim, field) => {
    const found = ui.waiting.find((item) => item.row === uid(claim) && item.field === field)
    return found ? found.value : undefined
  }
  const keyOf = (pick) => pick && [pick.document_id, pick.row_id || '', pick.total ? 'total' : '', pick.field || '', pick.row_id || pick.total ? '' : pick.page].join('|')

  /* ---- showing proof */
  function show(pick, { force } = {}) {
    if (!pick || !pick.document_id) return
    ui.pick = pick
    ui.zoom = 1
    const owner = documentOf(pick.document_id)
    if (owner && (pick.keepTape !== true)) ui.doc = owner.id
    const known = proofs.get(keyOf(pick))
    if (known && !force) { ui.proof = known; ui.asking = false }
    else {
      const claim = claimOf(pick.document_id, pick.row_id)
      const page = pick.page || (claim && claim.page) || (pick.total && owner && owner.tie && owner.tie.page)
      const image = page && pages.get(`${pick.document_id}|${page}`)
      ui.proof = image ? { document_id: pick.document_id, page, pages: owner && owner.pages, image, box: null, cell_box: null, partial: true } : null
      ui.asking = true
      if (pick.row_id) emit({ type: 'evidence', document_id: pick.document_id, row_id: pick.row_id, field: pick.field })
      else if (pick.total) emit({ type: 'evidence', document_id: pick.document_id, total_field: pick.field })
      else emit({ type: 'evidence', document_id: pick.document_id, page: pick.page || 1 })
    }
    if (ui.size === 'narrow') ui.big = true
    render()
    revealMark()
  }

  function takeProof(proof) {
    if (!proof || !proof.document_id) return
    const stamp = [proof.document_id, proof.row_id, proof.field, proof.page, proof.note, (proof.image || '').length].join('|')
    if (stamp === lastProof) return
    lastProof = stamp
    if (proof.image) pages.set(`${proof.document_id}|${proof.page}`, proof.image)
    const total = !proof.row_id && !!proof.field
    const answer = { document_id: proof.document_id, row_id: proof.row_id || undefined, total, field: proof.field || undefined, page: proof.page }
    proofs.set(keyOf(answer), proof)
    if (!ui.pick) {
      ui.pick = answer
      ui.doc = proof.document_id
    }
    const same = ui.pick.document_id === proof.document_id && (ui.pick.row_id || '') === (proof.row_id || '') &&
      (ui.pick.row_id ? !proof.field || ui.pick.field === proof.field : ui.pick.total ? !proof.row_id && (total || !proof.field) : ui.pick.page === proof.page)
    if (same) {
      proofs.set(keyOf(ui.pick), proof)
      ui.proof = proof
      ui.asking = false
      const owner = documentOf(proof.document_id)
      if (!proof.image && !proof.page && ui.pick.total && owner && owner.pages) {
        bare = { document_id: proof.document_id, page: (owner.tie && owner.tie.page) || 1, note: proof.note }
        emit({ type: 'evidence', document_id: bare.document_id, page: bare.page })
      }
    } else if (bare && !proof.row_id && proof.image && proof.document_id === bare.document_id && proof.page === bare.page && ui.pick.total && ui.pick.document_id === bare.document_id) {
      ui.proof = { ...proof, note: bare.note }
      bare = null
    }
  }

  function revealMark() {
    const frame = host.querySelector('.sheet-scroll')
    const mark = host.querySelector('.sheet .row-mark')
    if (!frame || !mark || !mark.offsetParent) return
    const top = mark.offsetTop
    if (top < frame.scrollTop || top + mark.offsetHeight > frame.scrollTop + frame.clientHeight) frame.scrollTop = top - frame.clientHeight / 2
  }

  const showClaim = (claim, field) => show({ document_id: claim.document_id, row_id: claim.row_id, field })

  /* ---- editing a figure */
  const spot = (where, claim, field) => `${where}|${uid(claim)}|${field}`
  function startEdit(where, claim, field, first) {
    const value = claim[SHORT[field]]
    ui.edit = { where, key: uid(claim), field, value: first ?? (MONEY.has(field) ? money(value) || '' : value || ''), bad: null }
    focusNext = { id: 'edit', select: first == null }
    if (keyOf(ui.pick) !== keyOf({ document_id: claim.document_id, row_id: claim.row_id, field })) showClaim(claim, field)
    else render()
  }
  function endEdit(save, refocus = true) {
    const edit = ui.edit
    if (!edit) return
    const claim = claimAt(edit.key)
    if (save && claim) {
      const isMoney = MONEY.has(edit.field)
      const value = isMoney ? readAmount(edit.value) : String(edit.value).trim()
      if (isMoney && value == null && String(edit.value).trim()) {
        edit.bad = 'Type an amount, like 18,400.00'
        render()
        return
      }
      const now = claim[SHORT[edit.field]]
      const changed = value && (isMoney ? now == null || cents(now) !== cents(value) : value !== (now || ''))
      if (changed) {
        proofs.delete(keyOf({ document_id: claim.document_id, row_id: claim.row_id, field: edit.field }))
        emit({ type: 'edit', document_id: claim.document_id, row_id: claim.row_id, field: edit.field, value }, { doc: claim.document_id, row: edit.key, field: edit.field, value })
      }
    }
    ui.edit = null
    if (refocus) focusNext = { id: `${edit.where}|${edit.key}|${edit.field}` }
    render()
  }
  const undo = (claim, field) => {
    emit({ type: 'undo_edit', document_id: claim.document_id, row_id: claim.row_id, field }, { doc: claim.document_id })
    render()
  }

  const editor = (claim, field, label) => {
    const edit = ui.edit
    const common = {
      class: `edit${edit.bad ? ' bad' : ''}`, 'data-id': 'edit', 'aria-label': `${label}, correct the ${FIELD_NAME[field]}`,
      onkeydown: (event) => {
        if (event.key === 'Enter') { event.preventDefault(); endEdit(true) }
        else if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); endEdit(false) }
        else if (event.key !== 'Tab') event.stopPropagation()
      },
      onblur: () => { if (ui.edit === edit && !edit.bad) endEdit(true, false) },
    }
    if (field === 'claim_status') {
      return h('select', { key: 'edit', ...common, onchange: (event) => { edit.value = event.target.value; endEdit(true) } },
        STATUSES.map((status) => h('option', { value: status, selected: status === String(edit.value).toUpperCase() }, statusName(status))))
    }
    return h('span', { key: 'edit', class: 'edit-wrap' },
      h('input', {
        ...common, type: field === 'date_of_loss' ? 'date' : 'text', inputmode: MONEY.has(field) ? 'decimal' : undefined,
        autocomplete: 'off', value: edit.value, 'aria-invalid': edit.bad ? 'true' : undefined,
        oninput: (event) => { edit.value = event.target.value; if (edit.bad) { edit.bad = null; render() } },
      }),
      edit.bad && h('span', { class: 'edit-bad', role: 'alert' }, edit.bad))
  }

  const isPicked = (claim) => !!ui.pick && ui.pick.row_id === claim.row_id && ui.pick.document_id === claim.document_id
  /** A figure the checks have named as the one that is out. */
  const suspect = (claim, field) => (view.attention || []).some((item) => item.kind === 'mismatch' && item.document_id === claim.document_id && item.claim_row_id === claim.row_id && (item.field || 'incurred_total') === field)

  /** One figure that can be proved and corrected; the same thing on the tape and in the claims table. */
  function figure(where, claim, field) {
    const short = SHORT[field]
    if (ui.edit && ui.edit.where === where && ui.edit.key === uid(claim) && ui.edit.field === field) return editor(claim, field, claim.number)
    const isMoney = MONEY.has(field)
    const wait = typed(claim, field)
    const edited = (claim.edits || {})[field]
    const value = wait !== undefined ? wait : claim[short]
    const text = isMoney ? money(value) : field === 'claim_status' ? statusName(value) : field === 'date_of_loss' ? date(value) : value
    const was = wait !== undefined ? claim[short] : edited && edited.from
    const wasText = isMoney ? money(was) : field === 'claim_status' ? statusName(was) : field === 'date_of_loss' ? date(was) : was
    const changed = wait !== undefined || !!edited
    const picked = isPicked(claim) && ui.pick.field === field
    const id = spot(where, claim, field)
    return h('button', {
      key: 'fig', type: 'button', 'data-id': id, tabindex: ui.active === id || (where === 'tape' && !String(ui.active || '').startsWith('tape') && picked) ? '0' : '-1',
      class: `fig${isMoney ? ' num' : ''}${isMoney && value != null && cents(value) === 0 ? ' zero' : ''}${picked ? ' picked' : ''}${changed ? ' typed' : suspect(claim, field) ? ' wrong' : ''}${wait !== undefined ? ' wait' : ''}`,
      'aria-label': `${claim.number}, ${FIELD_NAME[field]} ${text || 'not printed'}${changed ? `, was ${wasText || 'not printed'}` : suspect(claim, field) ? ', does not agree' : ''}`,
      title: where === 'claims' && field === 'loss_description' ? text : undefined,
      onclick: () => {
        const again = picked && ui.active === id
        ui.active = id
        if (again) startEdit(where, claim, field)
        else showClaim(claim, field)
      },
      onfocus: () => { if (ui.active !== id) { ui.active = id; render() } },
      onkeydown: (event) => {
        if (event.ctrlKey || event.metaKey || event.altKey) return
        if (event.key === 'F2' || event.key === 'Enter') { event.preventDefault(); startEdit(where, claim, field) }
        else if (isMoney && /^[\d.(-]$/.test(event.key)) { event.preventDefault(); startEdit(where, claim, field, event.key) }
        else if (event.key.startsWith('Arrow')) step(event, id)
      },
    }, !changed && suspect(claim, field) && cross(), changed && h('s', null, wasText || 'not printed'), changed && ' ', h('span', { class: 'now' }, text || absent()))
  }

  /** Arrow keys walk the figures; the page follows once the person pauses. */
  function step(event, id) {
    const [where, key, field] = id.split('|')
    const rows = [...host.querySelectorAll('[data-row]')].filter((el) => el.getAttribute('data-row').startsWith(where + '|'))
    const at = rows.findIndex((el) => el.getAttribute('data-row') === `${where}|${key}`)
    let next = null
    if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
      const to = rows[at + (event.key === 'ArrowDown' ? 1 : -1)]
      next = to && [...to.querySelectorAll('.fig')].find((el) => el.getAttribute('data-id').endsWith('|' + field))
    } else {
      const figures = [...rows[at].querySelectorAll('.fig')]
      next = figures[figures.findIndex((el) => el.getAttribute('data-id') === id) + (event.key === 'ArrowRight' ? 1 : -1)]
    }
    if (!next) return
    event.preventDefault()
    next.focus()
    clearTimeout(hoverTimer)
    const [, toKey, toField] = next.getAttribute('data-id').split('|')
    hoverTimer = setTimeout(() => { const claim = claimAt(toKey); if (claim && !ui.edit) showClaim(claim, toField) }, 180)
  }

  /* ---- premiums */
  function savePremium(cell) {
    const draft = ui.premium[cell.term_key]
    if (draft === undefined) return
    const blank = !draft.trim()
    const value = blank ? '' : readAmount(draft)
    if (value == null) { ui.error = 'That premium is not an amount. Type it like 48,000.'; render(); return }
    if (blank ? cell.premium == null : cell.premium != null && cents(cell.premium) === cents(value)) { delete ui.premium[cell.term_key]; render(); return }
    ui.premium[cell.term_key] = blank ? '' : whole(value)
    emit({ type: 'premium', term_key: cell.term_key, value }, { term: cell.term_key })
    render()
  }

  /* ---- layout moves */
  const go = (tab) => { ui.tab = tab; ui.exporting = false; ui.edit = null; render() }
  const seeClaims = (filter) => {
    ui.filter = { line: '', year: '', open: false, large: false, row: '', ...filter }
    go('claims')
    const scroller = host.querySelector('.scroll')
    if (scroller) scroller.scrollTop = 0
  }
  const askFor = (id) => { ui.flash = id; go('request') }
  const enlarge = (on) => {
    ui.big = on
    ui.zoom = 1
    render()
    const target = host.querySelector(on ? '.pane-close' : '[data-id="enlarge"]')
    if (target) target.focus()
    revealMark()
  }
  const provesFor = (cell) => (cell.document_ids || []).map(documentOf).filter(Boolean).find((item) => item.valued_at === cell.valued_at) || documentOf((cell.document_ids || [])[0])

  /* ------------------------------------------------------------- the account */

  function standing() {
    const years = view.years || []
    const lines = view.lines || []
    if (!years.length) return (view.documents || []).length ? 'No policy year could be read from these files yet.' : 'No loss runs yet.'
    const problems = []
    const good = []
    const gone = []
    const old = []
    const unsure = []
    for (const line of lines) {
      const cells = years.map((year) => [year, (year.cells || {})[line]]).filter(([, cell]) => cell && cell.state !== 'not_expected')
      if (cells.length && cells.every(([, cell]) => cell.state === 'current')) good.push(lineName(line))
      const missing = cells.filter(([, cell]) => cell.state === 'missing').map(([year]) => year.key).reverse()
      if (missing.length) gone.push(`${lineShort(line)} ${listed(missing)}`)
      const stale = cells.filter(([, cell]) => cell.state === 'stale').length
      if (stale) old.push(`${word(stale)} ${lineShort(line)} ${stale === 1 ? 'year is' : 'years are'} out of date`)
      const failing = (view.documents || []).find((item) => item.line === line && fails(item))
      if (failing) problems.push(`${lineName(line).toLowerCase()} is ${money(String(failing.tie.delta).replace('-', ''))} away from the carrier\u2019s own total`)
      else if (cells.some(([, cell]) => cell.state === 'review')) unsure.push(lineName(line).toLowerCase())
    }
    if (unsure.length) problems.push(`${listed(unsure)} still ${unsure.length === 1 ? 'needs' : 'need'} review`)
    if (gone.length) problems.push(`${listed(gone)} ${gone.length === 1 && !/ and /.test(gone[0]) ? 'is' : 'are'} not in the file`)
    problems.push(...old)
    const open = (view.attention || []).filter((item) => item.level !== 'watch').length
    const span = `${word(years.length)} policy ${years.length === 1 ? 'year' : 'years'}`
    if (!problems.length) return `All ${span} are here, current, and agree with the carriers\u2019 own totals.${open ? ` ${sentence(word(open))} other ${open === 1 ? 'question is' : 'questions are'} still open.` : ''}`
    const start = good.length ? `${listed(good)} ${good.length === 1 ? 'is' : 'are'} complete for all ${span}. ` : ''
    return `${start}${sentence(listed(problems))}.`
  }

  function header() {
    const account = view.account || {}
    const files = (view.documents || []).length
    const from = [account.sender && `Sent by ${account.sender.replace(/\s*<[^>]*>/, '') || account.sender}`, account.received && `${account.sender ? '' : 'Received '}${date(account.received)}`].filter(Boolean).join(', ')
    const tabs = [
      ['history', 'Loss history', null], ['claims', 'Claims', (view.claims || []).length],
      ['documents', 'Documents', files], ['request', 'Broker request', (view.requests || []).length],
    ]
    return h('header', { key: 'head', class: 'head' },
      h('div', { class: 'top' },
        h('span', { class: 'brand' }, 'LossLift'),
        h('span', { class: 'from' }, from ? `${from}. ` : '', count(files, 'file'), '.')),
      h('h1', { title: account.name }, account.name || 'Insured not named'),
      h('p', { class: 'standing', 'aria-live': 'polite' }, standing()),
      h('div', { class: 'bar' },
        h('div', { class: 'tabs', role: 'tablist', 'aria-label': 'Account', onkeydown: tabKeys },
          tabs.map(([id, name, n]) => h('button', {
            key: id, type: 'button', role: 'tab', id: `ll-tab-${id}`, 'aria-selected': String(ui.tab === id), 'aria-controls': 'll-panel',
            tabindex: ui.tab === id ? '0' : '-1', class: 'tab', onclick: () => go(id),
          }, name, n ? h('span', { class: 'n' }, n) : null))),
        exportsMenu()))
  }
  function tabKeys(event) {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return
    const tabs = [...host.querySelectorAll('.tab')]
    const next = tabs[(tabs.findIndex((el) => el.getAttribute('aria-selected') === 'true') + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length]
    event.preventDefault()
    next.click()
    next.focus()
  }

  const EXPORTS = [['workbook', 'Excel workbook'], ['summary', 'One-page summary'], ['acord', 'ACORD loss history'], ['request', 'Broker request']]
  function exportsMenu() {
    return h('div', { class: 'export', onkeydown: (event) => { if (event.key === 'Escape' && ui.exporting) { event.stopPropagation(); ui.exporting = false; focusNext = { id: 'export' }; render() } } },
      h('button', { type: 'button', class: 'btn', 'data-id': 'export', 'aria-expanded': String(ui.exporting), onclick: () => { ui.exporting = !ui.exporting; render() } }, 'Export'),
      ui.exporting && h('div', { key: 'menu', class: 'menu' },
        EXPORTS.map(([kind, name]) => h('button', {
          type: 'button', class: 'menu-item', onclick: () => { emit({ type: 'export', kind, redact: ui.redact }, { export: kind }); ui.notice = `Preparing the ${name.toLowerCase().replace('excel', 'Excel').replace('acord', 'ACORD')}`; ui.exporting = false; focusNext = { id: 'export' }; render() },
        }, name)),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: ui.redact, onchange: (event) => { ui.redact = event.target.checked; render() } }), 'Leave claimant names out')))
  }

  /* --------------------------------------------------------- the loss history */

  function settingsLine() {
    const settings = view.settings || {}
    const set = (name) => (event) => {
      const value = event.target.value
      if (!value || String(settings[name]) === value) return
      emit({ type: 'settings', as_of: settings.as_of, lookback_years: settings.lookback_years, max_age_days: settings.max_age_days, [name]: name === 'as_of' ? value : Number(value) }, { all: true })
      render()
    }
    return h('p', { class: 'settings' },
      h('label', null, 'As of ', h('input', { type: 'date', value: settings.as_of || '', onchange: set('as_of') })), ', going back ',
      h('label', null, h('input', { type: 'number', min: '1', max: '15', value: String(settings.lookback_years ?? ''), 'aria-label': 'Years to go back', onchange: set('lookback_years') }), ' years.'), ' A run is out of date after ',
      h('label', null, h('input', { type: 'number', min: '1', max: '999', class: 'wide', value: String(settings.max_age_days ?? ''), 'aria-label': 'Days before a run is out of date', onchange: set('max_age_days') }), ' days.'))
  }

  /** Every year on the line comes from a run that does not agree: say so once, over the column. */
  const lineOff = (line) => {
    const cells = (view.years || []).map((year) => (year.cells || {})[line]).filter((cell) => cell && (cell.document_ids || []).length)
    return cells.length > 1 && cells.every((cell) => cell.state === 'review' && fails(provesFor(cell)))
  }
  function historyCell(year, line) {
    const cell = (year.cells || {})[line]
    const name = `${lineShort(line)} ${year.label}`
    if (!cell || cell.state === 'not_expected') return h('td', { key: line, class: 'cell none' }, absent('not needed'))
    if (cell.state === 'missing') {
      const ask = (view.requests || []).find((item) => item.kind === 'missing' && item.line === line && String(item.term || '').includes(year.key)) ||
        (view.requests || []).find((item) => item.kind === 'missing' && item.line === line)
      return h('td', { key: line, class: 'cell' },
        h('div', { class: 'hole', title: cell.note }, h('b', null, 'Not in the file'), ask && h('button', { type: 'button', class: 'link', onclick: () => askFor(ask.id) }, 'Ask the broker')))
    }
    const owner = provesFor(cell)
    const wrong = cell.state === 'review' && fails(owner)
    let state
    if (wrong && !lineOff(line)) state = h('span', { class: 'state red', title: cell.note }, cross(), 'Does not agree')
    else if (cell.state === 'review' && !wrong) state = h('span', { class: 'state', title: cell.note }, cell.valued_at ? 'Needs review' : 'No valuation date')
    else if (cell.state === 'stale') state = h('span', { class: 'state', title: `Valued ${date(cell.valued_at)}` }, `${cell.age_days} days old`)
    else state = h('button', { type: 'button', class: 'link quiet', onclick: () => seeClaims({ line, year: year.key }) }, cell.claims ? `${count(cell.claims, 'claim')}${cell.open ? `, ${cell.open} open` : ''}` : 'No claims')
    return h('td', { key: line, class: `cell ${cell.state}${cellWaits(cell) ? ' wait' : ''}` },
      h('div', { class: 'ln' }, h('button', {
        type: 'button', class: `fig num total${wrong ? ' wrong' : ''}`, 'aria-label': `${name} total incurred ${money(cell.incurred) || 'not printed'}, show the carrier\u2019s page`,
        onclick: () => owner && show({ document_id: owner.id, total: true, field: (owner.tie && owner.tie.field) || 'incurred_total' }),
      }, wrong && cross(), money(cell.incurred) || absent())),
      h('div', { class: 'ln small' }, state),
      ((cell.terms || []).length > 1 ? cell.terms : [cell]).map((term, i, all) => premium(term, all.length > 1 ? `${name}, ${term.carrier || 'term'} from ${date(term.start)}` : name)))
  }

  function premium(term, name) {
    const draft = ui.premium[term.term_key]
    return h('div', { key: 'p' + term.term_key, class: 'ln premium', title: name },
      term.loss_ratio != null && h('span', { class: 'ratio' }, `${term.loss_ratio}% of `),
      h('input', {
        type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'Add premium', 'aria-label': `${name} premium`,
        value: draft !== undefined ? draft : whole(term.premium), size: '9',
        oninput: (event) => { ui.premium[term.term_key] = event.target.value },
        onfocus: (event) => event.target.select(),
        onblur: () => savePremium(term),
        onkeydown: (event) => {
          if (event.key === 'Enter') { event.preventDefault(); savePremium(term) }
          if (event.key === 'Escape') { delete ui.premium[term.term_key]; event.target.value = whole(term.premium) }
        },
      }))
  }

  function history() {
    const metrics = view.metrics || {}
    const lines = view.lines || []
    const years = view.years || []
    if (!years.length) return h('p', { key: 'none', class: 'empty' }, (view.documents || []).length ? 'No policy year could be read from these files. Open Documents to see what each one is.' : 'Nothing has been read yet.')
    const anyWait = ui.waiting.some((item) => item.all || item.doc || item.term)
    const ratio = (item) => (item.loss_ratio != null ? `${item.loss_ratio}% of ${whole(item.premium)}` : 'No premium yet')
    return [
      h('table', { key: 'table', class: `history${lines.length === 1 ? ' single' : ''}` },
        h('caption', { class: 'vh' }, 'Total incurred, premium and loss ratio by policy year and line'),
        h('thead', null, h('tr', null, h('th', { scope: 'col', class: 'yr' }, 'Policy year'),
          lines.map((line) => h('th', { key: line, scope: 'col' }, lineName(line), lineOff(line) && h('span', { class: 'red' }, cross(), 'Does not agree'))),
          lines.length > 1 && h('th', { key: 'all', scope: 'col', class: 'sum' }, 'All lines'))),
        h('tbody', null, years.map((year) => h('tr', { key: year.key },
          h('th', { scope: 'row', class: 'yr' }, h('span', { class: 'y' }, year.label), h('span', { class: 'since' }, date(year.start) || 'date not printed')),
          lines.map((line) => historyCell(year, line)),
          lines.length > 1 && h('td', { key: 'all', class: `cell sum${anyWait && lines.some((line) => year.cells && year.cells[line] && cellWaits(year.cells[line])) ? ' wait' : ''}` },
            h('div', { class: 'ln' }, h('span', { class: 'num total' }, money(year.incurred) || absent('nothing yet'))),
            h('div', { class: 'ln small' }, h('button', { type: 'button', class: 'link quiet', onclick: () => seeClaims({ year: year.key }) }, `${count(year.claims || 0, 'claim')}${year.open ? `, ${year.open} open` : ''}`)),
            h('div', { class: 'ln premium' }, ratio(year)))))),
        h('tfoot', null, h('tr', { class: anyWait ? 'wait' : null },
          h('th', { scope: 'row', colspan: String(lines.length > 1 ? lines.length + 1 : 1) }, h('span', { class: 'y' }, 'All years'),
            h('span', { class: 'since' }, [metrics.incurred_note, metrics.loss_ratio_note].filter(Boolean).map((note) => note.replace(/\.$/, '') + '. ').join(''))),
          h('td', { class: 'cell sum' }, h('div', { class: 'ln' }, h('span', { class: 'num total' }, money(metrics.incurred) || absent())),
            h('div', { class: 'ln premium' }, ratio(metrics)))))),
      questions(),
      settingsLine(),
    ]
  }

  /* -------------------------------------------------------- the open questions */

  function questionAction(item) {
    const claim = claimOf(item.document_id, item.claim_row_id)
    const button = (label, act, strong) => h('button', { type: 'button', class: `btn${strong ? ' strong' : ''}`, onclick: act }, label)
    if (item.kind === 'mismatch' || (item.kind === 'finding' && !claim && item.document_id)) return button(claim ? 'Check the figure' : 'Find the figure', () => { openProof(item); enlarge(true) }, true)
    if (item.kind === 'finding' && claim) return button('Correct it', () => { ui.filter = { ...ui.filter, line: '', year: '', open: false, large: false, row: uid(claim) }; ui.tab = 'claims'; startEdit('claims', claim, FIELD[SHORT[item.field]] || 'incurred_total') }, true)
    if (item.request_id) return button('Ask the broker', () => askFor(item.request_id))
    if (item.kind === 'attachment') {
      const owner = (view.documents || []).find((d) => d.attachment_id === item.attachment_id) || documentOf(item.document_id)
      return owner && button('Set aside', () => { emit({ type: 'aside', attachment_id: owner.attachment_id, aside: true }, { all: true }); render() })
    }
    if (item.kind === 'development' && claim) return button('Compare', () => seeClaims({ row: uid(claim) }))
    if (item.kind === 'identity' && item.document_id) return button('Open document', () => emit({ type: 'open_document', document_id: item.document_id }))
    return null
  }
  const hasProof = (item) => item.document_id && (item.claim_row_id || item.page || item.kind === 'stale')
  function openProof(item) {
    if (item.claim_row_id) show({ document_id: item.document_id, row_id: item.claim_row_id, field: item.field || 'incurred_total' })
    else if (item.kind === 'mismatch') show({ document_id: item.document_id, total: true, field: item.field || 'incurred_total' })
    else show({ document_id: item.document_id, page: item.page || 1 })
  }

  function questions() {
    const items = view.attention || []
    return h('section', { key: 'questions', class: 'questions', 'aria-labelledby': 'll-questions' },
      h('h2', { id: 'll-questions' }, items.length ? 'Open questions' : 'Nothing left to settle'),
      items.length === 0 && h('p', { class: 'clear' }, tick(), 'Every run agrees with its carrier\u2019s total, and every policy year is here and current.'),
      h('ol', null, items.map((item) => {
        const notes = item.findings || []
        const open = ui.open.has(item.id)
        const toggle = () => { open ? ui.open.delete(item.id) : ui.open.add(item.id); render() }
        const act = questionAction(item)
        return h('li', { key: item.id, class: 'q' },
          h('div', { class: 'q-text' },
            h('h3', null, (item.kind === 'mismatch' || (item.kind === 'finding' && item.level === 'blocking')) && cross(), item.title),
            h('p', null, item.detail, item.rule && h('span', { class: 'rule' }, ` ${item.rule}`), ' ',
              hasProof(item) && h('button', { key: 'page', type: 'button', class: 'link', onclick: () => openProof(item) }, 'Show page'),
              act && notes.length > 1 && [' ', h('button', { key: 'notes', type: 'button', class: 'link more', 'aria-expanded': String(open), onclick: toggle }, open ? 'Hide checks' : `All ${word(notes.length)} checks`)]),
            open && h('ul', { key: 'list', class: 'notes' }, notes.map((note, i) => {
              const owner = documentOf(note.document_id)
              return h('li', { key: i }, note.message, h('span', { class: 'rule' }, ` ${note.rule}${owner && !item.document_id ? `, ${owner.filename}` : ''}`))
            }))),
          h('div', { class: 'q-do' }, act || (notes.length > 0 && h('button', { type: 'button', class: 'btn', 'aria-expanded': String(open), onclick: toggle }, open ? 'Hide' : 'Read them'))))
      })))
  }

  /* -------------------------------------------------------------- the claims */

  const ALL_COLUMNS = [['number', 'Claim'], ['date_of_loss', 'Loss date'], ['description', 'Description'], ['status', 'Status'], ['paid', 'Paid'], ['reserve', 'Reserve'], ['recovery', 'Recovered'], ['incurred', 'Incurred']]
  // Recoveries are in the arithmetic (paid + reserve - recovered), so the column appears as soon as one is printed.
  const columns = () => ((view.claims || []).some((claim) => cents(claim.recovery)) ? ALL_COLUMNS : ALL_COLUMNS.filter(([name]) => name !== 'recovery'))
  function shownClaims() {
    const { line, year, open, large, row } = ui.filter
    const limit = cents((view.settings || {}).large_loss)
    return (view.claims || []).filter((claim) => (row ? uid(claim) === row
      : (!line || claim.line === line) && (!year || String(claim.year) === year) && (!open || isOpen(claim)) && (!large || (claim.incurred != null && cents(claim.incurred) >= limit))))
  }

  function claims() {
    const all = view.claims || []
    if (!all.length) return h('p', { key: 'none', class: 'empty' }, 'No claims were read from these files.')
    const rows = shownClaims()
    const COLUMNS = columns()
    const said = new Map()
    for (const claim of rows) if (claim.note) said.set(claim.note, (said.get(claim.note) || 0) + 1)
    const common = [...said].filter(([, n]) => n > 2)
    const filter = ui.filter
    const set = (change) => { ui.filter = { ...filter, row: '', ...change }; render() }
    const years = [...new Set(all.map((claim) => String(claim.year)))].sort().reverse()
    const choice = (name, value, label, onpick) => h('button', { key: name + value, type: 'button', class: 'pick', 'aria-pressed': String(filter[name] === value && !filter.row), onclick: () => onpick(value) }, label)
    const active = rows.some((claim) => ui.active && ui.active.startsWith(`claims|${uid(claim)}|`))
    if (!active && rows[0]) ui.active = ui.active && ui.active.startsWith('tape') ? ui.active : spot('claims', rows[0], 'claim_number')
    return [
      h('div', { key: 'filters', class: 'filters', role: 'group', 'aria-label': 'Filter claims' },
        (view.lines || []).length > 1 && h('div', { class: 'picks' }, choice('line', '', 'All lines', (v) => set({ line: v })), view.lines.map((line) => choice('line', line, lineShort(line), (v) => set({ line: v })))),
        h('div', { class: 'picks' }, choice('year', '', 'All years', (v) => set({ year: v })), years.map((year) => choice('year', year, year, (v) => set({ year: v })))),
        h('div', { class: 'picks' },
          h('button', { type: 'button', class: 'pick', 'aria-pressed': String(filter.open), onclick: () => set({ open: !filter.open }) }, 'Open'),
          h('button', { type: 'button', class: 'pick', 'aria-pressed': String(filter.large), onclick: () => set({ large: !filter.large }) }, `${whole((view.settings || {}).large_loss) || 'Large'} and over`))),
      h('p', { key: 'count', class: 'counted', 'aria-live': 'polite' },
        rows.length === all.length ? `${count(all.length, 'claim')}. Click a figure to see its page. Click it again, or press Enter, to correct it.` : `${rows.length} of ${count(all.length, 'claim')}. `,
        rows.length !== all.length && h('button', { type: 'button', class: 'link', onclick: () => seeClaims({}) }, 'Show all'),
        common.map(([note, n]) => ` ${count(n, 'claim')}: ${note.charAt(0).toLowerCase()}${note.slice(1)}`)),
      rows.length === 0 ? h('p', { key: 'none', class: 'empty' }, 'No claim matches.') : h('table', { key: 'claims', class: 'claims' },
        h('caption', { class: 'vh' }, 'Claims'),
        h('colgroup', null, COLUMNS.map(([name]) => h('col', { class: `c-${name}` }))),
        h('thead', null, h('tr', null, COLUMNS.map(([name, label]) => h('th', { scope: 'col', class: MONEY.has(FIELD[name]) ? 'r' : null }, label)))),
        rows.map((claim) => claimRows(claim, common.every(([note]) => note !== claim.note))))]
  }

  function claimRows(claim, own) {
    const COLUMNS = columns()
    const past = claim.development != null && cents(claim.development) === 0 ? [] : claim.history || []
    const wait = docWaits(claim.document_id)
    const edits = Object.keys(claim.edits || {})
    const about = [`${lineShort(claim.line)} ${claim.year || 'year not known'}`, claim.method === 'vision' ? 'read from a scan' : null].filter(Boolean).join(', ')
    return h('tbody', { key: uid(claim), class: `claim${claim.dropped ? ' dropped' : ''}` },
      h('tr', { 'data-row': `claims|${uid(claim)}` }, COLUMNS.map(([name]) => {
        const field = FIELD[name]
        const cell = figure('claims', claim, field)
        if (name === 'number') return h('th', { scope: 'row' }, cell, h('span', { class: 'under' }, about))
        return h('td', { class: MONEY.has(field) ? 'r' : null }, cell,
          edits.includes(field) && !wait && h('button', { type: 'button', class: 'link quiet undo', 'aria-label': `Put back the ${FIELD_NAME[field]} we read for ${claim.number}`, onclick: () => undo(claim, field) }, 'Undo'))
      })),
      past.length > 1 && h('tr', { key: 'past', class: 'past' }, h('td', { colspan: String(COLUMNS.length) },
        h('div', { class: 'valuations' },
          past.map((point) => h('button', { type: 'button', class: 'valuation', onclick: () => pastProof(claim, point) },
            h('span', null, `Valued ${date(point.valued_at) || 'date not printed'}`), h('b', null, money(point.incurred) || absent()))),
          claim.development != null && h('div', { class: 'valuation change' }, h('span', null, cents(claim.development) < 0 ? 'Went down by' : 'Grew by'), h('b', null, money(String(claim.development).replace('-', ''))))))),
      own && claim.note && h('tr', { key: 'note', class: 'past' }, h('td', { colspan: String(COLUMNS.length) }, h('span', { class: 'note' }, claim.note))))
  }
  function pastProof(claim, point) {
    const twin = (view.claims || []).find((item) => item.document_id === point.document_id && item.number === claim.number)
    if (twin) showClaim(twin, 'incurred_total')
    else if (point.document_id === claim.document_id) showClaim(claim, 'incurred_total')
    else show({ document_id: point.document_id, page: 1 })
  }

  /* ----------------------------------------------------------- the documents */

  function documents() {
    const items = view.documents || []
    if (!items.length) return h('p', { key: 'none', class: 'empty' }, 'No files yet.')
    const read = items.filter((item) => item.tie || item.claims)
    const rest = items.filter((item) => !read.includes(item))
    return [
      read.length > 0 && h('table', { key: 'ties', class: 'ties' },
        h('caption', { class: 'vh' }, 'Each run, added up against its carrier\u2019s printed total'),
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, 'Loss run'), h('th', { scope: 'col', class: 'r' }, 'We add'), h('th', { scope: 'col', class: 'r' }, 'Carrier prints'), h('th', { scope: 'col', class: 'r' }, 'Difference'))),
        h('tbody', null, read.map((item) => {
          const tie = item.tie || {}
          const checked = tie.printed != null
          return h('tr', { key: item.id, class: docWaits(item.id) ? 'wait' : null, 'aria-current': ui.doc === item.id ? 'true' : null },
            h('th', { scope: 'row' },
              h('button', { type: 'button', class: 'link strong', onclick: () => (checked ? show({ document_id: item.id, total: true, field: tie.field }) : show({ document_id: item.id, page: 1 })) }, `${lineName(item.line)}, ${item.carrier || 'carrier not printed'}`),
              h('span', { class: 'under' }, item.filename),
              h('span', { class: 'under' }, `${count(item.claims || 0, 'claim')}. `, item.valued_at ? `Valued ${date(item.valued_at)}${item.current ? '' : `, ${item.age_days} days old`}.` : 'No valuation date.', item.reason ? ` ${item.reason}` : ''),
              item.status !== 'clean' && h('button', { type: 'button', class: 'link quiet', onclick: () => emit({ type: 'open_document', document_id: item.id }) }, item.status === 'mapping' ? 'Match its columns' : 'Open full review')),
            h('td', { class: 'r num' }, money(tie.extracted) || absent('not added')),
            h('td', { class: 'r num' }, money(tie.printed) || absent('no total printed')),
            h('td', { class: 'r num' }, !checked ? absent('not checked') : tie.ties ? h('span', { class: 'ok' }, '0.00', tick()) : h('span', { class: 'red' }, money(String(tie.delta).replace('-', '')), cross())))
        }))),
      rest.length > 0 && h('section', { key: 'rest', class: 'rest' }, h('h2', null, read.length ? 'Not loss runs, or not read' : 'Files'),
        h('ul', null, rest.map((item) => h('li', { key: item.id },
          h('div', null, h('b', null, item.filename), h('span', { class: 'under' }, item.set_aside ? 'Set aside. ' : '', item.reason || (item.outcome === 'duplicate' ? 'The same file twice.' : item.status === 'mapping' ? 'Its columns need matching before it can be read.' : 'Not read.'))),
          item.status === 'mapping' && item.outcome === 'accepted' ? h('button', { type: 'button', class: 'btn', onclick: () => emit({ type: 'open_document', document_id: item.id }) }, 'Match its columns')
            : (item.outcome === 'rejected' || item.outcome === 'failed') && h('button', { type: 'button', class: 'btn', onclick: () => { emit({ type: 'aside', attachment_id: item.attachment_id, aside: !item.set_aside }, { all: true }); render() } }, item.set_aside ? 'Put back' : 'Set aside')))))]
  }

  /* ------------------------------------------------------- the broker request */

  function message() {
    const items = view.requests || []
    const off = items.filter((item) => ui.off.has(item.id))
    const text = view.request_message || ''
    if (!off.length && text) return text
    const on = items.filter((item) => !ui.off.has(item.id))
    if (text && off.every((item) => text.includes(item.text))) {
      let n = 0
      return text.split('\n').filter((row) => !off.some((item) => row.includes(item.text))).map((row) => row.replace(/^\d+\. /, () => `${++n}. `)).join('\n')
    }
    return on.map((item, i) => `${i + 1}. ${item.text}`).join('\n')
  }
  async function copy() {
    const text = message()
    try { await win.navigator.clipboard.writeText(text) } catch {
      const range = doc.createRange()
      range.selectNodeContents(host.querySelector('.message'))
      const picked = win.getSelection()
      picked.removeAllRanges()
      picked.addRange(range)
      try { doc.execCommand('copy') } catch { return }
    }
    ui.copied = true
    render()
    clearTimeout(copyTimer)
    copyTimer = setTimeout(() => { ui.copied = false; render() }, 2400)
  }
  function request() {
    const items = view.requests || []
    if (!items.length) return h('p', { key: 'none', class: 'empty' }, tick(), 'Nothing to ask the broker for. Every policy year is here and current.')
    const on = items.filter((item) => !ui.off.has(item.id))
    return h('div', { key: 'request', class: 'request' },
      h('fieldset', null, h('legend', null, 'Ask for'),
        items.map((item) => h('label', { key: item.id, class: `ask${ui.flash === item.id ? ' flash' : ''}` },
          h('input', { type: 'checkbox', checked: !ui.off.has(item.id), onchange: (event) => { event.target.checked ? ui.off.delete(item.id) : ui.off.add(item.id); ui.copied = false; render() } }),
          h('span', null, h('b', null, requestTitle(item)), h('span', { class: 'under' }, item.text))))),
      h('section', null,
        h('div', { class: 'message-head' }, h('h2', null, 'Message to the broker'), h('button', { type: 'button', class: 'btn strong', disabled: on.length === 0, onclick: copy }, ui.copied ? 'Copied' : 'Copy message')),
        on.length ? h('div', { class: 'message', tabindex: '0' }, message()) : h('p', { class: 'empty' }, 'Tick at least one item to write the message.')))
  }
  const requestTitle = (item) => {
    const where = [lineShort(item.line), item.term].filter(Boolean).join(' ')
    const is = /,| and /.test(item.term || '') ? 'are' : 'is'
    return { missing: `${where} ${is} not in the file`, stale: `${where} ${is} out of date`, dropped: 'A claim is gone from the current run', unread: 'A file could not be read' }[item.kind] || where
  }

  /* ---------------------------------------------------------------- the tape */

  function tape() {
    const owner = documentOf(ui.doc)
    if (!owner) return null
    const tie = owner.tie || {}
    const field = tie.field || 'incurred_total'
    const short = SHORT[field] || 'incurred'
    const rows = (view.claims || []).filter((claim) => claim.document_id === owner.id)
    const wait = docWaits(owner.id)
    const checked = tie.printed != null && tie.extracted != null
    const over = checked && cents(tie.extracted) > cents(tie.printed)
    const listedSum = rows.reduce((sum, claim) => sum + cents(claim[short]), 0)
    const other = tie.extracted != null && !wait ? cents(tie.extracted) - listedSum : 0
    const lines = []
    let page = null
    const paged = (owner.pages || 1) > 1
    for (const claim of rows) {
      if (paged && claim.page !== page) {
        page = claim.page
        lines.push(h('li', { key: `p${page}-${claim.row_id}`, class: 'tape-page' }, `Page ${page ?? 'not known'}`, claim.method === 'vision' && ', read from a scan'))
      }
      const edited = (claim.edits || {})[field]
      const editing = ui.edit && ui.edit.where === 'tape' && ui.edit.key === uid(claim)
      lines.push(h('li', { key: claim.row_id, 'data-row': `tape|${uid(claim)}`, class: `tape-line${isPicked(claim) ? ' on' : ''}${edited || typed(claim, field) !== undefined ? ' two' : ''}${editing ? ' editing' : ''}` },
        h('span', { class: 'tape-no', title: claim.number }, claim.number, edited && !wait && h('br', { key: 'br' }), edited && !wait && h('button', { type: 'button', class: 'link quiet undo', 'aria-label': `Put back the figure we read for ${claim.number}`, onclick: () => undo(claim, field) }, 'Undo')),
        figure('tape', claim, field)))
    }
    if (other) lines.push(h('li', { key: 'other', class: 'tape-line rest-line' }, h('span', { class: 'tape-no' }, owner.claims > rows.length ? `${count(owner.claims - rows.length, 'other claim')} on this run` : 'Other rows on this run'), h('span', { class: 'num' }, fromCents(other))))
    return h('section', { key: 'tape', class: `tape${checked ? (tie.ties ? ' ties-out' : ' off') : ''}`, 'aria-label': 'Tie-out' },
      h('header', null, h('h2', null, `${lineName(owner.line)} ${short === 'recovery' ? 'recovered' : short}`), h('p', null, owner.carrier || 'Carrier not printed')),
      rows.length ? h('ol', { class: 'tape-lines' }, lines) : h('p', { class: 'empty' }, 'No claims on this run.'),
      h('div', { class: `tape-foot${wait ? ' wait' : ''}` },
        h('div', { class: 'tape-sum' }, h('span', null, 'We add'), h('span', { class: 'num', 'data-sum': '' }, money(tie.extracted) || absent('not added'))),
        h('div', { class: 'tape-sum' }, h('span', null, 'Carrier prints'),
          tie.printed != null ? h('button', { type: 'button', class: `fig num${ui.pick && ui.pick.total ? ' picked' : ''}`, 'aria-label': `Carrier prints ${money(tie.printed)}, show the page`, onclick: () => show({ document_id: owner.id, total: true, field }) }, money(tie.printed)) : absent('no total')),
        h('div', { class: 'verdict', role: 'status' },
          !checked ? h('p', { class: 'unchecked' }, 'This run prints no total to check against.')
            : tie.ties ? [h('span', { key: 'w', class: 'verdict-word' }, 'Agrees'), h('span', { key: 'd', class: 'difference' }, tick('big'), '0.00')]
              : [h('span', { key: 'w', class: 'verdict-word' }, over ? 'We are over by' : 'We are short by'), h('span', { key: 'd', class: 'difference' }, money(String(tie.delta).replace('-', '')))])))
  }

  /** Re-add the column after a correction. The final text is already in place; this only plays over it. */
  function readd(owner) {
    if (stopAdding) stopAdding()
    const el = host.querySelector('[data-sum]')
    const foot = host.querySelector('.tape-foot')
    if (!el || !foot || reduced() || !win.requestAnimationFrame || !owner.tie) return
    const short = SHORT[owner.tie.field] || 'incurred'
    const amounts = (view.claims || []).filter((claim) => claim.document_id === owner.id).map((claim) => cents(claim[short]))
    const text = el.firstChild
    const final = money(owner.tie.extracted)
    if (!text || text.nodeType !== 3 || !final || amounts.length < 2) return
    const began = win.performance.now()
    let live = true
    const finish = () => {
      if (!live) return
      live = false
      clearTimeout(safety)
      text.data = money((documentOf(owner.id) || owner).tie.extracted)
      foot.classList.remove('adding')
      foot.classList.add('landed')
      stopAdding = null
    }
    const safety = setTimeout(finish, 800)
    stopAdding = finish
    foot.classList.remove('landed')
    foot.classList.add('adding')
    const frame = (now) => {
      if (!live) return
      const done = Math.min(1, (now - began) / 560)
      if (done >= 1) return finish()
      let sum = 0
      for (let i = 0; i < Math.ceil(done * amounts.length); i++) sum += amounts[i]
      text.data = fromCents(sum)
      win.requestAnimationFrame(frame)
    }
    win.requestAnimationFrame(frame)
  }

  /* ---------------------------------------------------------------- the page */

  function strip(proof, room) {
    const size = imageSize(proof.image)
    if (!proof.box || !size) return null
    const aspect = size.width / size.height
    const [x0, y0, x1, y1] = proof.box
    const cell = proof.cell_box
    // Magnified until 7pt type is readable on a shared screen, with the rows either side for context.
    const pad = aspect > 1 ? 0.06 : 0.026
    const y = Math.max(0, y0 - pad)
    const ht = Math.min(1, y1 + pad) - y
    const seen = (aspect > 1 ? 0.32 : 0.41) * room
    const marks = [cell || proof.box]
    if (x1 - x0 <= seen || !cell || cell[2] < x0 + seen) return h('div', { class: 'strip' }, crop(proof.image, Math.max(0, x0 - 0.005), y, seen, ht, aspect, 1, marks))
    // The row is wider than the strip: its start (which claim) and the figure itself. The second window is
    // kept to the figure so that no neighbouring amount is ever shown with its first digits cut off.
    const from = Math.max(0, cell[0] - 0.006)
    const wide = Math.min(seen * 0.6, Math.min(1, cell[2] + 0.02) - from)
    const share = wide / seen
    return h('div', { class: 'strip two' },
      crop(proof.image, Math.max(0, x0 - 0.002), y, seen - wide, ht, aspect, 1 - share, []),
      crop(proof.image, from, y, wide, ht, aspect, share, marks))
  }

  function caption(proof) {
    const pick = ui.pick || {}
    const claim = claimOf(pick.document_id, pick.row_id)
    const owner = documentOf(pick.document_id)
    if (!proof) return h('p', { class: 'caption' }, ui.asking ? 'Opening the page' : owner ? 'Click any figure to see the page it came from.' : 'The carriers\u2019 pages will show here.')
    let text
    if (proof.partial) text = 'Finding the row'
    else if (claim) {
      const show = (value) => (MONEY.has(pick.field) ? money(value) : pick.field === 'date_of_loss' ? date(value) : pick.field === 'claim_status' ? statusName(value) : value) || 'nothing'
      const edit = (claim.edits || {})[pick.field]
      const scan = claim.method === 'vision'
      const who = h('b', null, claim.number)
      if (edit) text = [who, ': read as ', h('b', null, show(edit.from)), ', corrected to ', h('b', null, show(edit.to)), '.']
      else if (proof.box) text = [who, `, ${FIELD_NAME[pick.field] || 'claim'}`, proof.printed_text ? [': the page prints ', h('b', null, proof.printed_text)] : '', '.']
      else text = [who, `, ${FIELD_NAME[pick.field] || 'claim'}: we read `, h('b', null, show(claim[SHORT[pick.field]])), '. ', scan ? 'This page is a scan, so the row is not marked.' : proof.note || 'The row could not be marked on this page.']
    } else if (pick.total) text = [proof.box ? 'The carrier\u2019s own total' : proof.note || 'The carrier\u2019s own total is on this page. It could not be marked.', proof.box && proof.printed_text ? [': ', h('b', null, proof.printed_text)] : '', proof.box ? '.' : '']
    else text = proof.note || `${owner ? owner.filename : 'The document'}, page ${proof.page}.`
    const canEdit = claim && !proof.partial && FIELD_NAME[pick.field] && !ui.edit
    const onTape = owner && owner.tie && owner.tie.field === pick.field && ui.tab !== 'claims'
    return h('p', { class: 'caption' }, h('span', null, text), canEdit && h('button', {
      type: 'button', class: 'btn', onclick: () => {
        if (onTape || ui.big) startEdit('tape', claim, (owner.tie && owner.tie.field) || pick.field)
        else { if (!shownClaims().includes(claim)) ui.filter = { line: '', year: '', open: false, large: false, row: uid(claim) }; ui.tab = 'claims'; startEdit('claims', claim, pick.field) }
      },
    }, (claim.edits || {})[pick.field] ? 'Change it again' : 'Correct this figure'))
  }

  function pane() {
    const proof = ui.proof
    const pick = ui.pick || {}
    const owner = documentOf(pick.document_id) || documentOf(ui.doc)
    const page = proof ? proof.page : 0
    const total = (proof && proof.pages) || (owner && owner.pages) || 0
    const turn = (by) => show({ document_id: owner.id, page: page + by })
    const withTape = ui.tab === 'history' || ui.tab === 'documents' || ui.big
    const zoom = (to) => { ui.zoom = Math.max(1, Math.min(3, to)); render() }
    return h('aside', { key: 'pane', class: `pane${withTape ? '' : ' no-tape'}`, 'aria-label': 'Proof' },
      h('div', { class: 'pane-head' },
        ui.big && h('button', { key: 'close', type: 'button', class: 'btn pane-close', onclick: () => enlarge(false) }, 'Back to the account'),
        h('span', { class: 'file', title: owner && owner.filename }, owner ? owner.filename : 'No document yet'),
        owner && h('span', { class: 'pager' },
          total > 0 && page > 0 && h('span', null, `Page ${page} of ${total}`),
          total > 1 && page > 0 && [
            h('button', { key: 'b', type: 'button', class: 'icon', 'aria-label': 'Previous page', disabled: page <= 1, onclick: () => turn(-1) }, chevron(true)),
            h('button', { key: 'f', type: 'button', class: 'icon', 'aria-label': 'Next page', disabled: page >= total, onclick: () => turn(1) }, chevron(false))],
          ui.big ? [
            h('button', { key: 'o', type: 'button', class: 'btn', disabled: ui.zoom <= 1, onclick: () => zoom(ui.zoom - 0.5) }, 'Smaller'),
            h('button', { key: 'i', type: 'button', class: 'btn', disabled: ui.zoom >= 3, onclick: () => zoom(ui.zoom + 0.5) }, 'Larger')]
            : h('button', { key: 'e', type: 'button', class: 'btn', 'data-id': 'enlarge', onclick: () => enlarge(true) }, 'Enlarge'))),
      h('div', { class: 'desk' },
        withTape && tape(),
        h('div', { key: 'sheet', class: 'proof' },
          caption(proof),
          !ui.big && proof && strip(proof, ui.tab === 'request' && ui.size === 'wide' ? 1.5 : 1),
          h('div', { class: 'sheet-scroll' },
            proof && proof.image ? h('div', { key: `${proof.document_id}|${proof.page}`, class: 'sheet', style: ui.big && ui.zoom !== 1 ? `width:${ui.zoom * 100}%` : null },
              h('img', { src: proof.image, alt: `Page ${proof.page} of ${owner ? owner.filename : 'the document'}` }),
              proof.box && h('i', { key: 'row' + keyOf(pick), class: 'row-mark', style: place(proof.box, 3) }))
              : proof && !ui.asking ? h('p', { key: 'no', class: 'empty' }, proof.note || 'This page cannot be shown.') : null))))
  }

  /* ------------------------------------------------------------------- paint */

  function render() {
    const body = { history, claims, documents, request }[ui.tab]()
    const alert = ui.error && h('p', { key: 'error', class: 'alert', role: 'alert' }, h('span', null, ui.error), h('button', { type: 'button', class: 'link', onclick: () => { ui.error = null; render() } }, 'Dismiss'))
    host.setAttribute('data-size', ui.size)
    host.setAttribute('data-tab', ui.tab)
    host.toggleAttribute('data-big', ui.big)
    patchKids(host, [
      h('main', { key: 'work', class: 'work', inert: ui.big ? true : undefined },
        header(), alert,
        ui.notice && h('p', { key: 'notice', class: 'notice', role: 'status' }, ui.notice),
        h('div', { key: 'body-' + ui.tab, class: 'scroll', id: 'll-panel', role: 'tabpanel', 'aria-labelledby': `ll-tab-${ui.tab}` }, body)),
      pane(),
    ], false)
    if (focusNext) {
      const { id, select } = focusNext
      focusNext = null
      const target = [...host.querySelectorAll('[data-id]')].find((el) => el.getAttribute('data-id') === id)
      if (target) {
        target.focus({ preventScroll: false })
        if (target.tagName === 'INPUT' && target.type === 'text') select ? target.select() : target.setSelectionRange(target.value.length, target.value.length)
      }
    }
  }

  function save(file) {
    if (!file || !file.b64 || !mine.has(file.nonce)) return
    mine.delete(file.nonce)
    const bytes = Uint8Array.from(atob(file.b64), (char) => char.charCodeAt(0))
    const url = win.URL.createObjectURL(new win.Blob([bytes], { type: file.mime || 'application/octet-stream' }))
    const link = doc.createElement('a')
    link.href = url
    link.download = file.name
    host.append(link)
    link.click()
    link.remove()
    setTimeout(() => win.URL.revokeObjectURL(url), 30000)
    ui.notice = `Saved ${file.name}`
  }

  function update(next) {
    let owner = null
    if (next.view) {
      const text = JSON.stringify(next.view)
      const changed = text !== viewText
      for (const item of ui.waiting) item.updates += 1
      const still = ui.waiting.filter((item) => (item.export ? false : !changed && item.updates < 2))
      // Only answered premiums are forgotten: one still being typed elsewhere is the person's, not ours.
      for (const item of ui.waiting) if (item.term && !still.includes(item)) delete ui.premium[item.term]
      ui.waiting = still
      if (changed) {
        const before = documentOf(ui.doc)
        view = next.view
        viewText = text
        const after = documentOf(ui.doc)
        if (before && after && before.tie && after.tie && before.tie.extracted !== after.tie.extracted) owner = after
        if (ui.edit && !claimAt(ui.edit.key)) ui.edit = null
        if (!after) { ui.doc = null; first() }
      }
    }
    if (next.evidence) takeProof(next.evidence)
    if (next.download) save(next.download)
    if (next.error && next.error.message && (next.error.nonce == null ? next.error.message !== lastError : mine.has(next.error.nonce))) {
      lastError = next.error.message
      mine.delete(next.error.nonce)
      ui.error = next.error.message
      ui.notice = null
      ui.waiting = []
      ui.asking = false
    }
    render()
    revealMark()
    if (owner) readd(owner)
  }

  /** What is on the desk when the account opens: the run that does not agree, else the first that was read. */
  function first() {
    const runs = (view.documents || []).filter((item) => item.outcome === 'accepted' && item.pages)
    const top = runs.find(fails) || runs.find((item) => item.tie) || runs[0]
    if (top) { ui.pick = null; show(top.tie && top.tie.printed != null ? { document_id: top.id, total: true, field: top.tie.field } : { document_id: top.id, page: 1 }) }
  }

  const measure = () => {
    const width = host.clientWidth || (win && win.innerWidth) || 1440
    const size = width >= 1320 ? 'wide' : width >= 1120 ? 'mid' : 'narrow'
    if (size !== ui.size) { ui.size = size; if (size !== 'narrow') ui.big = false; return true }
    return false
  }
  measure()
  const watcher = win && win.ResizeObserver ? new win.ResizeObserver(() => { if (measure()) render() }) : null
  if (watcher) watcher.observe(host)
  host.addEventListener('keydown', (event) => { if (event.key === 'Escape' && ui.big && !ui.edit) enlarge(false) })

  if (data.evidence) takeProof(data.evidence)
  if (data.error && data.error.message) ui.error = data.error.message
  const narrow = ui.size === 'narrow'
  if (!ui.pick) first()
  if (narrow) ui.big = false
  render()

  return { update, destroy() { if (watcher) watcher.disconnect(); clearTimeout(copyTimer); clearTimeout(hoverTimer); host.remove() } }
}

/* =================================================================== intake */

const READABLE = /\.(eml|pdf|xlsx)$/i

export function mountIntake(root, data, send) {
  loadFonts()
  const doc = root.ownerDocument
  const host = doc.createElement('div')
  host.className = 'll ll-intake'
  root.replaceChildren(host)
  let state = { ...data }
  let nonce = Date.now()
  let over = false
  let sent = null // names of the files on their way
  let refused = null

  const toBase64 = (buffer) => {
    const bytes = new Uint8Array(buffer)
    let text = ''
    for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000))
    return btoa(text)
  }
  async function take(list) {
    const files = [...list]
    const good = files.filter((file) => READABLE.test(file.name))
    const bad = files.filter((file) => !READABLE.test(file.name))
    refused = bad.length ? `${listed(bad.map((file) => file.name))} cannot be read here. Use an email saved as .eml, a PDF or an .xlsx workbook.` : null
    if (!good.length) return render()
    sent = good.map((file) => file.name)
    render()
    const packed = await Promise.all(good.map(async (file) => ({ name: file.name, b64: toBase64(await file.arrayBuffer()) })))
    send({ type: 'files', files: packed, nonce: ++nonce })
  }
  const choose = () => host.querySelector('input[type=file]').click()

  const waitingFiles = () => (state.busy && state.busy.files) || (sent || []).map((name) => ({ name }))
  function reading() {
    const busy = state.busy
    const files = waitingFiles()
    return h('div', { key: 'reading', class: 'door', role: 'status' },
      h('h1', null, typeof busy === 'string' ? busy : (busy && busy.message) || (files.length ? `Reading ${count(files.length, 'file')}` : 'Reading the submission')),
      h('p', { class: 'standing' }, 'Every claim is read, added up and checked against the total its carrier printed. Scanned pages take longest.'))
  }
  function door() {
    const recent = state.recent || []
    return h('div', { key: 'door', class: 'door' },
      h('h1', null, 'Open a submission'),
      h('p', { class: 'standing' }, 'LossLift reads the loss runs, adds up every claim, and shows you where a carrier\u2019s own total does not agree.'),
      (state.error || refused) && h('p', { key: 'err', class: 'alert', role: 'alert' }, refused || state.error.message || state.error),
      h('p', { class: 'ways' },
        h('button', { type: 'button', class: 'btn strong', onclick: choose }, 'Choose files'),
        state.sample_available && h('button', { key: 'sample', type: 'button', class: 'btn', onclick: () => { state.busy = state.busy || true; sent = null; refused = null; render(); send({ type: 'sample', nonce: ++nonce }) } }, 'Open the sample submission'),
        h('input', { type: 'file', multiple: true, accept: '.eml,.pdf,.xlsx', class: 'vh', tabindex: '-1', 'aria-hidden': 'true', onchange: (event) => { take(event.target.files); event.target.value = '' } })),
      state.sample_available && h('p', { key: 'about', class: 'about' }, 'The sample is an invented paving contractor. Every name and figure in it is made up.'),
      recent.length > 0 && h('section', { key: 'recent', class: 'recent' }, h('h2', null, 'Open again'),
        h('ul', null, recent.map((item, i) => h('li', { key: item.id || i }, h('button', { type: 'button', class: 'link', onclick: () => send({ type: 'recent', id: item.id, nonce: ++nonce }) }, item.name || item.id), h('span', { class: 'under' }, [item.status_label, date(item.received)].filter(Boolean).join(', ')))))))
  }
  /** The empty desk is where the papers go: the same half of the screen that will hold the tape and the page. */
  function desk(busy) {
    const files = waitingFiles()
    return h('div', { key: 'desk', class: `landing${over ? ' over' : ''}` },
      busy ? files.length > 0 && h('ul', { key: 'files', class: 'pile' }, files.map((file) => h('li', { key: file.name }, h('b', null, file.name), file.status && h('span', { class: 'under' }, file.status))))
        : h('p', { key: 'drop', class: 'drop' }, h('b', null, 'Drop the broker\u2019s email here'), h('span', null, 'or the loss runs themselves: .eml, .pdf or .xlsx')))
  }
  function render() {
    const busy = !!(state.busy || sent)
    patchKids(host, [h('main', {
      key: 'intake', class: 'intake',
      ondragover: (event) => { event.preventDefault(); if (!over && !busy) { over = true; render() } },
      ondragleave: (event) => { if (!event.currentTarget.contains(event.relatedTarget)) { over = false; render() } },
      ondrop: (event) => { event.preventDefault(); over = false; busy ? render() : take(event.dataTransfer.files) },
    }, h('div', { class: 'intake-text' }, h('span', { class: 'brand' }, 'LossLift'), busy ? reading() : door()), desk(busy))], false)
  }
  render()
  return {
    update(next) {
      if (next.error || ('busy' in next && !next.busy)) sent = null
      state = { ...state, ...next }
      render()
    },
    destroy() { host.remove() },
  }
}
