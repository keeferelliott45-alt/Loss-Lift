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
// The heading to look for on the carrier\u2019s page when the row cannot be marked.
const COLUMN = {
  claim_number: 'Claim Number', date_of_loss: 'Loss Date', loss_description: 'Description', claim_status: 'Status',
  paid_total: 'Paid', reserve_total: 'Reserve', recovery_total: 'Recovery', incurred_total: 'Total Incurred',
}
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
const unsigned = (value) => money(String(value).replace('-', '')) // an amount without its sign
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
const arrow = () => [h('span', { class: 'vh' }, ' to '), h('svg', { class: 'arrow', ...PEN, 'stroke-width': '1.8' }, h('path', { d: 'M2.5 10.5h14M11.5 5.5l5 5-5 5' }))]
const absent = (text = 'not printed') => h('span', { class: 'absent' }, text)

/* ------------------------------------------------------------- page geometry */

/** Pixel size of an image held in a data URL, read from its header. */
function imageSize(url) {
  if (/^data:image\/jpeg;base64,/.test(url || '')) return jpegSize(url.slice(23, 23 + 8192))
  const found = /^data:image\/png;base64,(.{44})/.exec(url || '')
  if (!found) return null
  const bytes = atob(found[1])
  const at = (i) => ((bytes.charCodeAt(i) << 24) | (bytes.charCodeAt(i + 1) << 16) | (bytes.charCodeAt(i + 2) << 8) | bytes.charCodeAt(i + 3)) >>> 0
  return { width: at(16), height: at(20) }
}
/** A JPEG says its size in the first frame header, after its tables. */
function jpegSize(head) {
  const bytes = atob(head.slice(0, head.length - (head.length % 4)))
  const at = (i) => bytes.charCodeAt(i)
  for (let i = 2; at(i) === 0xff; i += 2 + at(i + 2) * 256 + at(i + 3)) {
    if (at(i + 1) >= 0xc0 && at(i + 1) <= 0xc2) return { width: at(i + 7) * 256 + at(i + 8), height: at(i + 5) * 256 + at(i + 6) }
  }
  return null
}
const pct = (n) => `${(n * 100).toFixed(3)}%`
// The outline stands `gap` pixels clear of the figure it marks.
const place = ([x0, y0, x1, y1], gap = 0) => `left:calc(${pct(x0)} - ${gap}px);top:calc(${pct(y0)} - ${gap}px);width:calc(${pct(x1 - x0)} + ${2 * gap}px);height:calc(${pct(y1 - y0)} + ${2 * gap}px)`

/** One magnified window onto the page: `x`, `y`, `w`, `ht` are page fractions. */
function crop(url, { x, w }, y, ht, aspect, share, marks) {
  const inside = ([x0, y0, x1, y1]) => [(x0 - x) / w, (y0 - y) / ht, (x1 - x) / w, (y1 - y) / ht]
  return h('div', { class: 'crop', style: share === 1 ? 'width:100%' : `width:calc((100% - 6px) * ${share.toFixed(5)})` },
    h('div', { class: 'crop-box', style: `padding-bottom:${pct((ht / w) / aspect)}` },
      h('img', { src: url, alt: '', style: `width:${pct(1 / w)};left:${pct(-x / w)};top:${pct(-y / ht)}` }),
      marks.map((box) => h('i', { class: 'cell-mark', style: place(inside(box), 2) }))))
}

/** Where a page has ink, so that a window onto it can end between words and never through one. */
async function readInk(doc, url) {
  const img = new doc.defaultView.Image()
  img.src = url
  await img.decode()
  const width = img.naturalWidth
  const height = img.naturalHeight
  const canvas = doc.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const context = canvas.getContext('2d', { willReadFrequently: true })
  context.drawImage(img, 0, 0)
  const { data } = context.getImageData(0, 0, width, height)
  const dark = new Uint8Array(width * height)
  for (let i = 0; i < dark.length; i++) dark[i] = data[i * 4] + data[i * 4 + 1] + data[i * 4 + 2] < 480 ? 1 : 0
  return { width, height, dark }
}

/** Runs of the page with nothing printed in them, as [from, to] fractions along one axis. */
function blanks(ink, along, [x0, y0, x1, y1]) {
  const { width, height, dark } = ink
  const left = Math.max(0, Math.floor(x0 * width)), right = Math.min(width, Math.ceil(x1 * width))
  const top = Math.max(0, Math.floor(y0 * height)), bottom = Math.min(height, Math.ceil(y1 * height))
  const lines = [] // a ruled line crosses every column and is not a word
  for (let y = top; y < bottom; y++) {
    let n = 0
    for (let x = left; x < right; x++) n += dark[y * width + x]
    lines.push(n > (right - left) * 0.8 ? 0 : n)
  }
  const inked = along === 'y' ? lines : Array.from({ length: right - left }, (_, i) => {
    for (let y = top; y < bottom; y++) if (lines[y - top] && dark[y * width + left + i]) return 1
    return 0
  })
  const start = along === 'y' ? top : left
  const full = along === 'y' ? height : width
  const found = []
  let from = -1
  for (let i = 0; i <= inked.length; i++) {
    if (i < inked.length && !inked[i]) { if (from < 0) from = i } else if (from >= 0) { found.push([(start + from) / full, (start + i) / full]); from = -1 }
  }
  return found
}

/** The two windows of the close-up: which claim it is, and the figure, with the rows above and nothing cut. */
export function closeUp(ink, box, cell, aspect, tight) {
  const [x0, y0, x1, y1] = box
  const deep = aspect > 1 ? 0.15 : 0.085 // of the page's height: about four rows
  const middle = ([from, to]) => (from + to) / 2
  const rows = blanks(ink, 'y', [x0, Math.max(0, y1 - deep - 0.03), x1, Math.min(1, y1 + 0.03)])
  const below = rows.find(([, to]) => to > y1 - 0.002)
  const bottom = below ? Math.min(Math.max(below[0], y1) + 0.004, Math.max(middle(below), y1)) : y1
  const above = rows.filter(([from, to]) => to < y0 + 0.004 && to - from > 0.002 && middle([from, to]) >= bottom - deep)
  const between = above.find(([from, to]) => to - from > 0.007) || above[0] // between two rows, not between the lines of one
  const top = between ? Math.max(middle(between), between[1] - 0.012) : Math.max(0, y0 - 0.004)
  const band = [Math.max(0, x0 - 0.01), top, Math.min(1, x1 + 0.01), bottom]
  const gaps = blanks(ink, 'x', band)
  const edge = Math.max(0, x0 - 0.006)
  if (!cell) return { y: top, ht: bottom - top, left: { x: edge, w: Math.min(1, x1 + 0.006) - edge }, right: null }
  const reach = gaps.filter(([from, to]) => from > x0 + 0.05 && from < x0 + (aspect > 1 ? 0.26 : 0.32) * (tight ? 0.65 : 1) && to < cell[0] + 0.01)
  const wide = reach.filter(([from, to]) => to - from > 0.009)
  const cut = (wide.length ? wide : reach).at(-1)
  // The gap just left of the widest amount in the column; the gaps inside an amount are far narrower.
  const before = gaps.filter(([from, to]) => to - from > 0.006 && to < cell[2] - 0.008 && to > cell[0] - 0.06).at(-1)
  const from = before ? Math.max(before[0] + 0.002, before[1] - 0.012) : cell[0] - 0.004
  const end = Math.min(1, cell[2] + 0.01)
  const stop = cut ? Math.min(middle(cut), cut[0] + 0.012) : null
  if (stop == null || stop >= from) return { y: top, ht: bottom - top, left: { x: edge, w: end - edge }, right: null }
  return { y: top, ht: bottom - top, left: { x: edge, w: stop - edge }, right: { x: from, w: end - from } }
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
  const inks = new Map() // page image -> where it has ink, or null when it cannot be read
  const priced = new Set() // terms whose premium was typed in this sitting
  const effects = new Map() // document -> what correcting it changed
  let lastProof = ''
  let kept = null // what was on the desk before the broker request took it
  let bare = null // a printed total with no recorded row: the page to show beside the reason
  let lastError = ''
  let copyTimer = 0
  let hoverTimer = 0
  let focusNext = null
  let stopAdding = null

  const ui = {
    tab: 'history', doc: null, pick: null, proof: null, asking: false, big: false, zoom: 1, size: 'wide',
    edit: null, premium: {}, waiting: [], error: null, notice: null, exporting: false, redact: false, copied: null, dating: false,
    off: new Set(), open: new Set(), filter: { line: '', year: '', open: false, large: false, row: '' }, active: null,
    asked: null, blank: null, message: null, subject: null,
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
  const mismatchOf = (id) => (view.attention || []).find((item) => item.kind === 'mismatch' && item.document_id === id)
  const waitingOn = (test) => ui.waiting.some((item) => item.all || test(item))
  const docWaits = (id) => waitingOn((item) => item.doc === id)
  const cellWaits = (cell) => waitingOn((item) => (item.doc && (cell.document_ids || []).includes(item.doc)) || (item.term && [cell, ...(cell.terms || [])].some((term) => term.term_key === item.term)))
  const typed = (claim, field) => {
    const found = ui.waiting.find((item) => item.row === uid(claim) && item.field === field)
    return found ? found.value : undefined
  }
  const keyOf = (pick) => pick && [pick.document_id, pick.row_id || '', pick.total ? 'total' : '', pick.field || '', pick.row_id || pick.total ? '' : pick.page].join('|')

  /* ---- showing proof */
  function show(pick, { force, quiet } = {}) {
    if (!pick || !pick.document_id) return
    ui.pick = pick
    ui.blank = null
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
    if (ui.size === 'narrow' && !quiet) ui.big = true
    render()
    revealMark()
  }

  function takeProof(proof) {
    if (!proof || !proof.document_id) return
    const stamp = [proof.document_id, proof.row_id, proof.field, proof.page, proof.note, (proof.image || '').length].join('|')
    if (stamp === lastProof && !ui.asking) return // the same answer sent twice
    lastProof = stamp
    if (proof.image) pages.set(`${proof.document_id}|${proof.page}`, proof.image)
    const total = !proof.row_id && !!proof.field
    const answer = { document_id: proof.document_id, row_id: proof.row_id || undefined, total, field: proof.field || undefined, page: proof.page }
    proofs.set(keyOf(answer), proof)
    if (!ui.pick) {
      if (ui.blank) return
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

  /** Bring the marked row, and its line on the tape, into view. The sheet has its height before its image arrives. */
  function revealMark() {
    const center = (frame, el) => {
      if (!frame || !el || !el.offsetParent) return
      const top = el.getBoundingClientRect().top - frame.getBoundingClientRect().top + frame.scrollTop
      if (top < frame.scrollTop || top + el.offsetHeight > frame.scrollTop + frame.clientHeight) frame.scrollTop = top - (frame.clientHeight - el.offsetHeight) / 2
    }
    center(host.querySelector('.sheet-scroll'), host.querySelector('.sheet .row-mark'))
    center(host.querySelector('.tape-lines'), host.querySelector('.tape-line.on'))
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
        ui.notice = null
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
    blank ? priced.delete(cell.term_key) : priced.add(cell.term_key)
    emit({ type: 'premium', term_key: cell.term_key, value }, { term: cell.term_key })
    render()
  }

  /* ---- layout moves */
  const go = (tab) => {
    const from = ui.tab
    ui.tab = tab
    ui.exporting = false
    ui.edit = null
    if (tab === 'request' && from !== 'request') {
      kept = ui.pick
      const items = view.requests || []
      openAsk(items.find((item) => item.id === ui.asked) || items.find(proofOfAsk) || items[0])
    } else if (from === 'request' && tab !== 'request' && kept) {
      const pick = kept
      kept = null
      show(pick, { quiet: true })
    } else render()
  }
  const seeClaims = (filter) => {
    ui.filter = { line: '', year: '', open: false, large: false, row: '', ...filter }
    go('claims')
    const scroller = host.querySelector('.scroll')
    if (scroller) scroller.scrollTop = 0
  }
  const askFor = (id) => { ui.asked = id; go('request') }
  /** The page an item in the broker request is about, when there is one. */
  function proofOfAsk(item) {
    const source = (view.attention || []).find((entry) => entry.request_id === item.id)
    if (!source || !source.document_id || !documentOf(source.document_id)) return null
    return source.claim_row_id ? { document_id: source.document_id, row_id: source.claim_row_id, field: source.field || 'claim_number' } : { document_id: source.document_id, page: source.page || 1 }
  }
  function openAsk(item, asked) {
    ui.asked = item ? item.id : null
    const pick = item && proofOfAsk(item)
    if (pick) return show(pick, { quiet: !asked })
    ui.pick = null
    ui.proof = null
    ui.asking = false
    ui.blank = !item ? 'Nothing is waiting on the broker.' : item.kind === 'missing' ? `${lineShort(item.line)} ${item.term || ''} is in none of the files, so there is no page to show.` : 'No single page answers this one.'
    render()
  }
  const enlarge = (on) => {
    ui.big = on
    ui.zoom = 1
    render()
    // Straight to the figure in question: type over it, or press Enter.
    const target = on ? host.querySelector('.tape-line.on .fig') || host.querySelector('.pane-close') : host.querySelector('[data-id="enlarge"]')
    if (target) target.focus()
    revealMark()
  }
  const close = () => emit({ type: 'close' })
  const provesFor = (cell) => (cell.document_ids || []).map(documentOf).filter(Boolean).find((item) => item.valued_at === cell.valued_at) || documentOf((cell.document_ids || [])[0])

  /* ------------------------------------------------------------- the account */

  /** Where the account stands: what is wrong, then what to ask for, then what is settled. */
  function standing() {
    const years = view.years || []
    const lines = view.lines || []
    if (!years.length) return (view.documents || []).length ? 'No policy year could be read from these files yet.' : 'No loss runs yet.'
    const wrong = []
    const unsure = []
    const gone = []
    const old = []
    const good = []
    for (const line of lines) {
      const cells = years.map((year) => [year, (year.cells || {})[line]]).filter(([, cell]) => cell && cell.state !== 'not_expected')
      if (cells.length && cells.every(([, cell]) => cell.state === 'current')) good.push(lineName(line))
      const missing = cells.filter(([, cell]) => cell.state === 'missing').map(([year]) => year.key).reverse()
      if (missing.length) gone.push(`${lineShort(line)} ${listed(missing)}`)
      const stale = cells.filter(([, cell]) => cell.state === 'stale').length
      if (stale) old.push(`${word(stale)} ${lineShort(line)} ${stale === 1 ? 'year is' : 'years are'} out of date`)
      const failing = (view.documents || []).find((item) => item.line === line && fails(item))
      if (failing) wrong.push(`${lineName(line)} is ${unsigned(failing.tie.delta)} ${over(failing.tie) ? 'over' : 'short of'} the carrier\u2019s own total.`)
      else if (cells.some(([, cell]) => cell.state === 'review')) unsure.push(lineName(line))
    }
    if (unsure.length) wrong.push(`${sentence(listed(unsure))} still ${unsure.length === 1 ? 'needs' : 'need'} review.`)
    if (gone.length) gone.splice(0, gone.length, `${listed(gone)} ${gone.length === 1 && !/ and /.test(gone[0]) ? 'is' : 'are'} not in the file`)
    const asks = [...gone, ...old]
    const span = years.length === 1 ? 'one policy year' : `${word(years.length)} policy years`
    if (!wrong.length && !asks.length) {
      const open = (view.attention || []).filter((item) => item.level !== 'watch').length
      return `${years.length === 1 ? 'The' : 'All'} ${span} ${years.length === 1 ? 'is' : 'are'} here, current, and ${years.length === 1 ? 'agrees' : 'agree'} with the carriers\u2019 own totals.${open ? ` ${sentence(word(open))} other ${open === 1 ? 'question is' : 'questions are'} still open.` : ''}`
    }
    return [wrong.length > 0 && h('b', { key: 'wrong' }, `${wrong.join(' ')} `), asks.length > 0 && `${sentence(listed(asks))}. `,
      good.length > 0 && `${sentence(listed(good.map((name, i) => (i ? name.toLowerCase() : name))))} ${good.length === 1 ? 'is' : 'are'} complete for ${years.length === 1 ? 'the' : 'all'} ${span}.`]
  }
  const over = (tie) => cents(tie.extracted) > cents(tie.printed)

  const sampleNote = () => view.sample_note || (view.account || {}).sample_note
  function sentBy() {
    const account = view.account || {}
    const who = account.sender && (account.sender.replace(/\s*<[^>]*>/, '') || account.sender)
    const from = [who && `Sent by ${who}`, account.received && `${who ? '' : 'Received '}${date(account.received)}`].filter(Boolean).join(', ')
    return `${from ? `${from}. ` : ''}${count((view.documents || []).length, 'file')}.`
  }

  function header() {
    const account = view.account || {}
    const files = (view.documents || []).length
    const tabs = [
      ['history', 'Loss history', null], ['claims', 'Claims', (view.claims || []).length],
      ['documents', 'Documents', files], ['request', 'Broker request', (view.requests || []).length],
    ]
    const nothing = !files && !(view.claims || []).length
    return h('header', { key: 'head', class: 'head' },
      h('div', { class: 'top' },
        h('button', { type: 'button', class: 'brand', 'aria-label': 'LossLift, back to all submissions', onclick: close }, 'LossLift'),
        !nothing && h('span', { class: 'from' }, sampleNote() || sentBy())),
      h('h1', { title: account.name }, account.name || (nothing ? 'Nothing opened yet' : 'Insured not named')),
      !nothing && h('p', { key: 'standing', class: 'standing', 'aria-live': 'polite' }, standing()),
      !nothing && h('div', { key: 'bar', class: 'bar' },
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

  const EXPORTS = [['workbook', 'Excel workbook'], ['summary', 'One-page summary'], ['acord', 'Loss history for application'], ['request', 'Broker request']]
  function exportsMenu() {
    return h('div', { class: 'export', onkeydown: (event) => { if (event.key === 'Escape' && ui.exporting) { event.stopPropagation(); ui.exporting = false; focusNext = { id: 'export' }; render() } } },
      h('button', { type: 'button', class: 'btn', 'data-id': 'export', 'aria-expanded': String(ui.exporting), onclick: () => { ui.exporting = !ui.exporting; render() } }, 'Export'),
      ui.exporting && h('div', { key: 'menu', class: 'menu' },
        EXPORTS.map(([kind, name]) => h('button', {
          type: 'button', class: 'menu-item', onclick: () => {
            emit({ type: 'export', kind, redact: ui.redact, ...(kind === 'request' ? { exclude: [...ui.off], message: message(), subject: subject() } : {}) }, { export: kind })
            ui.notice = `Preparing the ${name.replace(/^[A-Z](?!xcel)/, (letter) => letter.toLowerCase())}`
            ui.exporting = false
            focusNext = { id: 'export' }
            render()
          },
        }, name)),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: ui.redact, onchange: (event) => { ui.redact = event.target.checked; render() } }), 'Leave claimant names out')))
  }

  /* --------------------------------------------------------- the loss history */

  function settingsLine() {
    const settings = view.settings || {}
    const save = (name, value) => {
      if (!value || String(settings[name]) === String(value)) return
      emit({ type: 'settings', as_of: settings.as_of, lookback_years: settings.lookback_years, max_age_days: settings.max_age_days, [name]: name === 'as_of' ? value : Number(value) }, { all: true })
      render()
    }
    const number = (name, label, max, wide) => h('input', { type: 'number', min: '1', max, class: wide ? 'wide' : null, value: String(settings[name] ?? ''), 'aria-label': label, onchange: (event) => save(name, event.target.value) })
    // A date box shows the browser's own date order, so the date reads as text until it is being changed.
    const dated = (event) => {
      const value = event.target.value
      ui.dating = false
      focusNext = event.type === 'blur' ? null : { id: 'as-of' }
      if (/^(19|20)\d\d-/.test(value) && value !== settings.as_of) save('as_of', value)
      else render()
    }
    return h('p', { class: 'settings' }, 'As of ',
      ui.dating ? h('input', {
        key: 'date', type: 'date', 'data-id': 'as-of-date', 'aria-label': 'As of date', value: settings.as_of || '',
        onkeydown: (event) => { ui.dating = 'typing'; if (event.key === 'Enter') dated(event); else if (event.key === 'Escape') { event.stopPropagation(); ui.dating = false; focusNext = { id: 'as-of' }; render() } },
        onchange: (event) => { if (ui.dating !== 'typing') dated(event) }, // picked from the calendar; a typed date is done at Enter
        onblur: (event) => { if (ui.dating) dated(event) },
      }) : h('button', { key: 'day', type: 'button', class: 'link day', 'data-id': 'as-of', 'aria-label': `As of ${date(settings.as_of) || 'no date'}, change the date`, onclick: () => {
        ui.dating = true
        focusNext = { id: 'as-of-date' }
        render()
        const box = host.querySelector('[data-id="as-of-date"]')
        try { if (box) box.showPicker() } catch { /* typing works without the calendar */ }
      } }, date(settings.as_of) || 'no date'),
      ', going back ', number('lookback_years', 'Years to go back', '15'), ' years. A run is out of date after ',
      number('max_age_days', 'Days before a run is out of date', '999', true), ' days.')
  }

  /** Does this cell hold the figure an open mismatch points at? */
  function isSuspect(cell, line, year) {
    if (cell.suspect != null) return cell.suspect
    return (view.attention || []).some((item) => {
      const claim = item.kind === 'mismatch' && claimOf(item.document_id, item.claim_row_id)
      return claim && claim.line === line && String(claim.year) === year.key
    })
  }
  const lineOff = (line) => (view.documents || []).some((item) => item.line === line && fails(item))
  const inForce = (cell) => (cell && cell.in_force ? `In force${cell.months != null ? `, ${count(cell.months, 'month')}` : ''}` : null)
  /** What the whole year is, said once beside it when every line would say the same. */
  const yearInForce = (year) => {
    const said = (view.lines || []).map((line) => (year.cells || {})[line]).filter((cell) => cell && !['missing', 'not_expected'].includes(cell.state)).map(inForce)
    return said.length && said.every((text) => text && text === said[0]) ? said[0] : null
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
    const off = cell.state === 'review' && fails(owner)
    const wrong = isSuspect(cell, line, year)
    const mismatch = wrong && owner && mismatchOf(owner.id)
    const note = (key, text, cls = '') => h('div', { key, class: `ln small ${cls}` }, text)
    const running = inForce(cell)
    return h('td', { key: line, class: `cell ${cell.state}${cellWaits(cell) ? ' wait' : ''}`, title: cell.note },
      h('div', { class: 'ln' }, h('button', {
        type: 'button', class: `fig num total${wrong ? ' wrong' : ''}`, 'aria-label': `${name} total incurred ${money(cell.incurred) || 'not printed'}${wrong ? ', does not agree' : off ? ', not confirmed' : ''}, show the carrier\u2019s page`,
        onclick: () => (mismatch && mismatch.claim_row_id ? openProof(mismatch) : owner && show({ document_id: owner.id, total: true, field: (owner.tie && owner.tie.field) || 'incurred_total' })),
      }, wrong && cross(), money(cell.incurred) || absent())),
      cell.state === 'stale' && note('age', `${cell.age_days} days old`, 'strong'),
      cell.state === 'review' && !off && note('review', cell.valued_at ? 'Needs review' : 'No valuation date', 'strong'),
      off && !wrong && note('off', 'not confirmed'),
      h('div', { key: 'n', class: 'ln small' }, cell.claims != null && h('button', { type: 'button', class: 'link quiet', onclick: () => seeClaims({ line, year: year.key }) }, cell.claims ? `${count(cell.claims, 'claim')}${cell.open ? `, ${cell.open} open` : ''}` : 'No claims')),
      cell.dropped_count > 0 && note('gone', cell.dropped_incurred != null ? `Includes ${whole(cell.dropped_incurred)} not on the latest run` : `${count(cell.dropped_count, 'claim')} not on the latest run`, 'fold'),
      cell.corrected > 0 && note('fixed', `${cell.corrected} corrected`, 'blue'),
      running && !yearInForce(year) && note('force', running),
      ((cell.terms || []).length > 1 ? cell.terms : [cell]).map((term, i, all) => premium(term, all.length > 1 ? `${name}, ${term.carrier || 'term'} from ${date(term.start)}` : name)))
  }

  function premium(term, name) {
    const draft = ui.premium[term.term_key]
    // A term still running has part of its losses against all of its premium: no ratio until it is over.
    const ratio = !term.in_force && term.loss_ratio != null
    return h('div', { key: 'p' + term.term_key, class: `ln small premium${priced.has(term.term_key) ? ' typed' : ''}`, title: `${name} premium` },
      ratio ? h('span', { key: 'r', class: 'ratio' }, `${term.loss_ratio}% of `) : term.premium != null && h('span', { key: 'r', class: 'ratio' }, 'Premium '),
      h('input', {
        key: 'in', type: 'text', inputmode: 'decimal', autocomplete: 'off', placeholder: 'Add premium', 'aria-label': `${name} premium`,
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

  /** The two totals rows: finished years with their ratio, then every claim. */
  function totals(lines) {
    const metrics = view.metrics || {}
    const byLine = view.line_totals || {}
    const account = view.account_total || {}
    const many = lines.length > 1
    const wait = ui.waiting.some((item) => item.all || item.doc || item.term) ? ' wait' : ''
    const said = (total) => String((total && total.note) || '').split(/(?<=\.)\s+/).filter(Boolean)
    const shared = said(byLine[lines[0]]).filter((note) => lines.every((line) => said(byLine[line]).includes(note)))
    const settled = !(view.documents || []).some(fails)
    const ratioed = lines.some((line) => (byLine[line] || {}).loss_ratio_expired != null)
    const ended = (total, sum) => h('td', { key: sum ? 'all' : total.line, class: `cell${sum ? ' sum' : ''}${wait}` },
      total.incurred_expired == null ? h('div', { class: 'ln' }, absent('no premium yet')) : [
        h('div', { key: 'i', class: 'ln' }, h('span', { class: 'num total' }, money(total.incurred_expired))),
        h('div', { key: 'r', class: `ln small${sum ? '' : ' result'}` }, total.loss_ratio_expired != null && [h('b', null, `${total.loss_ratio_expired}%`), ` of ${whole(total.premium_expired)}`]),
        sum && h('div', { key: 'ref', class: 'ln small' }, 'for reference')],
      !sum && said(total).filter((note) => !shared.includes(note)).map((note) => h('div', { key: note, class: 'ln small fold' }, /under review/.test(note) ? 'not confirmed' : note.replace(/\.$/, ''))))
    return h('tfoot', null,
      view.line_totals && h('tr', { key: 'expired', class: 'expired' },
        h('th', { scope: 'row' }, h('span', { class: 'y' }, 'Expired years'), h('span', { class: 'since' }, ratioed ? 'Loss ratio, incurred to premium, not developed' : 'Type a premium to see a loss ratio')),
        lines.map((line) => ended({ ...byLine[line], line })), many && ended(account, true)),
      h('tr', { key: 'all', class: 'every' },
        h('th', { scope: 'row' }, h('span', { class: 'y' }, 'All years')),
        many && lines.map((line) => h('td', { key: line, class: `cell${wait}` }, h('div', { class: 'ln' }, h('span', { class: 'num total' }, money((byLine[line] || {}).incurred) || (view.line_totals ? absent('none') : null))))),
        h('td', { key: 'sum', class: `cell${many ? ' sum' : ''}${wait}` }, h('div', { class: 'ln' }, h('span', { class: `num total${settled ? ' final' : ''}` }, money(metrics.incurred) || absent())))))
  }

  function history() {
    const lines = view.lines || []
    const years = view.years || []
    if (!years.length) {
      const files = (view.documents || []).length
      return h('div', { key: 'none', class: 'empty' },
        h('p', null, files ? 'No policy year could be read from these files. Open Documents to see what each one is.' : 'Choose the broker\u2019s email, or the loss runs themselves, and the loss history is built from them.'),
        !files && h('button', { key: 'choose', type: 'button', class: 'btn strong', onclick: close }, 'Choose files'))
    }
    const anyWait = ui.waiting.some((item) => item.all || item.doc || item.term)
    return [
      h('table', { key: 'table', class: `history${lines.length === 1 ? ' single' : ''}` },
        h('caption', { class: 'vh' }, 'Total incurred, premium and loss ratio by policy year and line'),
        h('thead', null, h('tr', null, h('th', { scope: 'col', class: 'yr' }, 'Policy year'),
          lines.map((line) => h('th', { key: line, scope: 'col' }, lineName(line), lineOff(line) && h('span', { class: 'red' }, cross(), 'Does not agree'))),
          lines.length > 1 && h('th', { key: 'all', scope: 'col', class: 'sum' }, 'All lines'))),
        h('tbody', null, years.map((year) => h('tr', { key: year.key },
          h('th', { scope: 'row', class: 'yr' }, h('span', { class: 'y' }, year.label), h('span', { class: 'since' }, date(year.start) || 'date not printed'),
            yearInForce(year) && h('span', { key: 'force', class: 'since' }, yearInForce(year))),
          lines.map((line) => historyCell(year, line)),
          lines.length > 1 && h('td', { key: 'all', class: `cell sum${anyWait && lines.some((line) => year.cells && year.cells[line] && cellWaits(year.cells[line])) ? ' wait' : ''}` },
            h('div', { class: 'ln' }, h('span', { class: 'num total' }, money(year.incurred) || absent('nothing yet'))),
            h('div', { class: 'ln small' }, h('button', { type: 'button', class: 'link quiet', onclick: () => seeClaims({ year: year.key }) }, `${count(year.claims || 0, 'claim')}${year.open ? `, ${year.open} open` : ''}`)))))),
        totals(lines)),
      questions(),
      large(),
      settingsLine(),
    ]
  }

  /* -------------------------------------------------------- the large claims */

  function large() {
    const limit = (view.settings || {}).large_loss
    const refs = view.large_claims || (limit ? (view.claims || []).filter((claim) => claim.incurred != null && cents(claim.incurred) >= cents(limit)).sort((a, b) => cents(b.incurred) - cents(a.incurred)) : [])
    const rows = refs.map((ref) => [claimOf(ref.document_id, ref.row_id), ref.movement]).filter(([claim]) => claim)
    if (!rows.length) return null
    const amount = (claim, field) => {
      const wrong = suspect(claim, field)
      return h('td', { class: 'r' }, h('button', { type: 'button', class: `fig num${wrong ? ' wrong' : ''}${(claim.edits || {})[field] ? ' typed' : ''}${cents(claim[SHORT[field]]) === 0 ? ' zero' : ''}`, 'aria-label': `${claim.number}, ${FIELD_NAME[field]} ${money(claim[SHORT[field]]) || 'not printed'}${wrong ? ', does not agree' : ''}, show the page`, onclick: () => showClaim(claim, field) },
        wrong && cross(), h('span', { class: 'now' }, money(claim[SHORT[field]]) || absent())))
    }
    return h('section', { key: 'large', class: 'large', 'aria-labelledby': 'll-large' },
      h('h2', { id: 'll-large' }, `Claims of ${whole(limit)} and over`),
      h('table', { class: 'claims' },
        h('colgroup', null, ['number', 'description', 'status', 'paid', 'reserve', 'incurred'].map((name) => h('col', { class: `c-${name}` }))),
        h('thead', null, h('tr', null, ['Claim', 'Description', 'Status'].map((label) => h('th', { scope: 'col' }, label)), ['Paid', 'Reserve', 'Incurred'].map((label) => h('th', { scope: 'col', class: 'r' }, label)))),
        rows.map(([claim, moved], i) => h('tbody', { key: uid(claim), class: `claim${i % 2 ? '' : ' band'}${docWaits(claim.document_id) ? ' wait' : ''}` },
          h('tr', null,
            h('th', { scope: 'row' }, h('button', { type: 'button', class: 'fig', onclick: () => showClaim(claim, 'incurred_total') }, claim.number), h('span', { class: 'under' }, `${lineShort(claim.line)} ${claim.year || ''}`)),
            h('td', null, claim.description || absent()),
            h('td', null, statusName(claim.status)), amount(claim, 'paid_total'), amount(claim, 'reserve_total'), amount(claim, 'incurred_total')),
          moved && h('tr', { key: 'more', class: 'past' }, h('td', { colspan: '6', class: 'r' }, whole(moved.from), arrow(), h('b', null, whole(moved.to)), ` since ${date(moved.since) || 'the earlier run'}`)))))) 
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
  /** The same remark about several runs is one line that names them. */
  function grouped(notes) {
    const found = new Map()
    for (const note of notes) {
      if (!found.has(note.message)) found.set(note.message, [note.message, note.rule, []])
      const owner = documentOf(note.document_id)
      if (owner) found.get(note.message)[2].push(owner.filename)
    }
    return [...found.values()]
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
            h('p', null, item.detail, ' ',
              hasProof(item) && h('button', { key: 'page', type: 'button', class: 'link', onclick: () => openProof(item) }, 'Show page'),
              act && notes.length > 1 && [' ', h('button', { key: 'notes', type: 'button', class: 'link more', 'aria-expanded': String(open), onclick: toggle }, open ? 'Hide checks' : `All ${word(notes.length)} checks`)]),
            open && h('ul', { key: 'list', class: 'notes' }, grouped(notes).map(([message, rule, files]) => h('li', { key: message }, message, h('span', { class: 'rule' }, ` ${[rule, !item.document_id && listed(files)].filter(Boolean).join(', ')}`))))),
          h('div', { class: 'q-do' }, act || (notes.length > 0 && h('button', { type: 'button', class: 'btn', 'aria-expanded': String(open), onclick: toggle }, open ? 'Hide' : 'Read them'))))
      })))
  }

  /* -------------------------------------------------------------- the claims */

  const ALL_COLUMNS = [['number', 'Claim'], ['date_of_loss', 'Loss date'], ['description', 'Description'], ['status', 'Status'], ['paid', 'Paid'], ['reserve', 'Reserve'], ['recovery', 'Recovered'], ['incurred', 'Incurred']]
  // Recoveries are in the arithmetic (paid + reserve - recovered), so the column appears as soon as one is printed.
  const columns = (rows) => (rows.some((claim) => cents(claim.recovery)) ? ALL_COLUMNS : ALL_COLUMNS.filter(([name]) => name !== 'recovery'))
  /** Claims under the line and year they sit in, in the order of the loss history. */
  function grouping(rows) {
    const found = new Map()
    for (const claim of rows) {
      const key = `${claim.line}|${claim.year ?? ''}`
      if (!found.has(key)) found.set(key, { key, line: claim.line, year: claim.year, rows: [] })
      found.get(key).rows.push(claim)
    }
    const order = view.lines || []
    const rank = (line) => (order.includes(line) ? order.indexOf(line) : order.length)
    return [...found.values()].sort((a, b) => rank(a.line) - rank(b.line) || String(b.year ?? '').localeCompare(String(a.year ?? '')))
  }
  function shownClaims() {
    const { line, year, open, large, row } = ui.filter
    const limit = cents((view.settings || {}).large_loss)
    return (view.claims || []).filter((claim) => (row ? uid(claim) === row
      : (!line || claim.line === line) && (!year || String(claim.year) === year) && (!open || isOpen(claim)) && (!large || (claim.incurred != null && cents(claim.incurred) >= limit))))
  }

  function claims() {
    const all = view.claims || []
    if (!all.length) return h('p', { key: 'none', class: 'empty' }, 'No claims were read from these files.')
    const groups = grouping(shownClaims())
    const rows = groups.flatMap((group) => group.rows)
    const COLUMNS = columns(rows)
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
        rows.length === all.length ? `${count(all.length, 'claim')}. Click a figure to see its page, and again to correct it.` : `${rows.length} of ${count(all.length, 'claim')}. `,
        rows.length !== all.length && h('button', { type: 'button', class: 'link', onclick: () => seeClaims({}) }, 'Show all'),
        common.map(([note, n]) => ` ${count(n, 'claim')}: ${note.charAt(0).toLowerCase()}${note.slice(1)}`)),
      rows.length === 0 ? h('p', { key: 'none', class: 'empty' }, 'No claim matches.') : h('table', { key: 'claims', class: 'claims' },
        h('caption', { class: 'vh' }, 'Claims'),
        h('colgroup', null, COLUMNS.map(([name]) => h('col', { class: `c-${name}` }))),
        h('thead', null, h('tr', null, COLUMNS.map(([name, label]) => h('th', { scope: 'col', class: MONEY.has(FIELD[name]) ? 'r' : null }, label)))),
        groups.map((group) => [groupRow(group, COLUMNS), group.rows.map((claim, i) => claimRows(claim, COLUMNS, i % 2 === 0, common.every(([note]) => note !== claim.note)))]))]
  }

  /** A line and year, with what its claims add to: the same figure as its cell in the loss history. */
  function groupRow(group, COLUMNS) {
    const year = (view.years || []).find((item) => item.key === String(group.year))
    const every = (view.claims || []).filter((claim) => claim.line === group.line && claim.year === group.year).length
    const sum = (name) => {
      const known = group.rows.filter((claim) => claim[name] != null)
      return h('td', { class: 'r num' }, known.length ? fromCents(known.reduce((total, claim) => total + cents(claim[name]), 0)) : absent(),
        known.length > 0 && known.length < group.rows.length && h('span', { class: 'under' }, `${group.rows.length - known.length} not printed`))
    }
    const amounts = COLUMNS.filter(([name]) => MONEY.has(FIELD[name]))
    return h('tbody', { key: `group ${group.key}`, class: `group${group.rows.some((claim) => docWaits(claim.document_id)) ? ' wait' : ''}` }, h('tr', null,
      h('th', { scope: 'rowgroup', colspan: String(COLUMNS.length - amounts.length) }, `${lineName(group.line)} ${year ? year.label : group.year || 'year not known'}`,
        h('span', { class: 'n' }, group.rows.length === every ? count(every, 'claim') : `${group.rows.length} of ${count(every, 'claim')}`)),
      amounts.map(([name]) => sum(name))))
  }

  function claimRows(claim, COLUMNS, band, own) {
    const past = claim.development == null || cents(claim.development) === 0 ? [] : claim.history || []
    const wait = docWaits(claim.document_id)
    const edits = Object.keys(claim.edits || {})
    return h('tbody', { key: uid(claim), class: `claim${band ? ' band' : ''}${claim.dropped ? ' dropped' : ''}` },
      h('tr', { 'data-row': `claims|${uid(claim)}` }, COLUMNS.map(([name]) => {
        const field = FIELD[name]
        const cell = figure('claims', claim, field)
        if (name === 'number') return h('th', { scope: 'row' }, cell)
        return h('td', { class: MONEY.has(field) ? 'r' : null }, cell,
          edits.includes(field) && !wait && h('button', { type: 'button', class: 'link quiet undo', 'aria-label': `Put back the ${FIELD_NAME[field]} we read for ${claim.number}`, onclick: () => undo(claim, field) }, 'Undo'))
      })),
      past.length > 1 && h('tr', { key: 'past', class: 'past' }, h('td', { colspan: String(COLUMNS.length), class: 'r' },
        past.map((point, i) => [i > 0 && arrow(), h('button', { type: 'button', class: 'fig', onclick: () => pastProof(claim, point) }, h('b', null, money(point.incurred) || absent()), ` at ${date(point.valued_at) || 'a date not printed'}`)]),
        `, ${cents(claim.development) < 0 ? 'down' : 'up'} `, h('b', null, unsigned(claim.development)))),
      own && claim.note && h('tr', { key: 'note', class: 'past' }, h('td', { colspan: String(COLUMNS.length) }, h('span', { class: 'note' }, claim.note))))
  }
  function pastProof(claim, point) {
    const twin = (view.claims || []).find((item) => item.document_id === point.document_id && item.number === claim.number)
    if (twin) showClaim(twin, 'incurred_total')
    else if (point.document_id === claim.document_id) showClaim(claim, 'incurred_total')
    else show({ document_id: point.document_id, page: 1 })
  }

  /* ----------------------------------------------------------- the documents */

  /** What the run says its amounts include. */
  function basis(item) {
    if (!item.basis) return null
    const { alae, deductible } = item.basis
    const known = (value) => value && value !== 'not stated'
    if (!known(alae) && !known(deductible)) return 'ALAE and deductible treatment not stated.'
    return `${known(alae) ? `ALAE ${alae}` : 'ALAE not stated'}, ${known(deductible) ? `${deductible} of deductible` : 'deductible not stated'}.`
  }
  function documents() {
    const items = view.documents || []
    if (!items.length) return h('p', { key: 'none', class: 'empty' }, 'No files yet.')
    const read = items.filter((item) => item.tie || item.claims)
    const rest = items.filter((item) => !read.includes(item))
    const said = new Set(read.map(basis))
    const same = read.length > 1 && said.size === 1 ? basis(read[0]) : null // the same for every run: said once
    return [
      h('p', { key: 'sent', class: 'counted' }, sentBy(), same && ` Every run: ${same.replace(/^(?!ALAE)[A-Z]/, (letter) => letter.toLowerCase())}`),
      read.length > 0 && h('table', { key: 'ties', class: 'ties' },
        h('caption', { class: 'vh' }, 'Each run, added up against its carrier\u2019s printed total'),
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, 'Loss run'), h('th', { scope: 'col', class: 'r' }, 'We add'), h('th', { scope: 'col', class: 'r' }, 'Carrier prints'), h('th', { scope: 'col', class: 'r' }, 'Difference'), h('th', { scope: 'col', class: 'mark' }, h('span', { class: 'vh' }, 'Result')))),
        h('tbody', null, read.map((item) => {
          const tie = item.tie || {}
          const checked = tie.printed != null
          return h('tr', { key: item.id, class: docWaits(item.id) ? 'wait' : null, 'aria-current': ui.doc === item.id ? 'true' : null },
            h('th', { scope: 'row' },
              h('button', { type: 'button', class: 'link strong', onclick: () => (checked ? show({ document_id: item.id, total: true, field: tie.field }) : show({ document_id: item.id, page: 1 })) }, `${lineName(item.line)}, ${item.carrier || 'carrier not printed'}`),
              h('span', { class: 'under' }, item.filename),
              h('span', { class: 'under' }, `${count(item.claims || 0, 'claim')}. `, item.valued_at ? `Valued ${date(item.valued_at)}${item.current ? '' : `, ${item.age_days} days old`}.` : 'No valuation date.', item.reason ? ` ${item.reason}` : ''),
              !same && basis(item) && h('span', { key: 'basis', class: 'under' }, basis(item)),
              item.status !== 'clean' && h('button', { type: 'button', class: 'link quiet', onclick: () => emit({ type: 'open_document', document_id: item.id }) }, item.status === 'mapping' ? 'Match its columns' : 'Open full review')),
            h('td', { class: 'r num' }, money(tie.extracted) || absent('not added')),
            h('td', { class: 'r num' }, money(tie.printed) || absent('no total printed')),
            h('td', { class: 'r num' }, !checked ? absent('not checked') : tie.ties ? '0.00' : h('span', { class: 'red' }, unsigned(tie.delta))),
            h('td', { class: 'mark' }, checked && [tie.ties ? tick() : cross(), h('span', { key: 'says', class: 'vh' }, tie.ties ? 'Agrees' : 'Does not agree')]))
        }))),
      rest.length > 0 && h('section', { key: 'rest', class: 'rest' }, h('h2', null, read.length ? 'Not loss runs, or not read' : 'Files'),
        h('ul', null, rest.map((item) => h('li', { key: item.id },
          h('div', null, h('b', null, item.filename), h('span', { class: 'under' }, item.set_aside ? 'Set aside. ' : '', item.reason || (item.outcome === 'duplicate' ? 'The same file twice.' : item.status === 'mapping' ? 'Its columns need matching before it can be read.' : 'Not read.'))),
          item.status === 'mapping' && item.outcome === 'accepted' ? h('button', { type: 'button', class: 'btn', onclick: () => emit({ type: 'open_document', document_id: item.id }) }, 'Match its columns')
            : (item.outcome === 'rejected' || item.outcome === 'failed') && h('button', { type: 'button', class: 'btn', onclick: () => { emit({ type: 'aside', attachment_id: item.attachment_id, aside: !item.set_aside }, { all: true }); render() } }, item.set_aside ? 'Put back' : 'Set aside')))))]
  }

  /* ------------------------------------------------------- the broker request */

  /** The message with some of its numbered items left out, and the rest renumbered. */
  function without(text, items) {
    let n = 0
    return text.split('\n').filter((row) => !items.some((item) => row.includes(item.text))).map((row) => row.replace(/^\d+\. /, () => `${++n}. `)).join('\n')
  }
  function composed() {
    const items = view.requests || []
    const off = items.filter((item) => ui.off.has(item.id))
    const text = view.request_message || ''
    if (text && off.every((item) => text.includes(item.text))) return without(text, off)
    return items.filter((item) => !ui.off.has(item.id)).map((item, i) => `${i + 1}. ${item.text}`).join('\n')
  }
  const message = () => ui.message ?? composed()
  const subject = () => {
    const sent = (view.account || {}).subject
    return ui.subject ?? (sent ? (/^re:/i.test(sent) ? sent : `Re: ${sent}`) : `Loss runs for ${(view.account || {}).name || 'your submission'}`)
  }
  /** Ticking an item keeps whatever the person has written: only that item's own line comes or goes. */
  function askToggle(item, on) {
    on ? ui.off.delete(item.id) : ui.off.add(item.id)
    ui.copied = null
    if (ui.message != null) {
      if (!on) ui.message = without(ui.message, [item])
      else if (!ui.message.includes(item.text)) {
        const rows = ui.message.split('\n')
        const last = rows.findLastIndex((row) => /^\d+\. /.test(row))
        rows.splice(last < 0 ? rows.length : last + 1, 0, `0. ${item.text}`)
        ui.message = without(rows.join('\n'), [])
      }
    }
    render()
  }
  async function copy() {
    const box = host.querySelector('.message')
    let done = true
    try { await win.navigator.clipboard.writeText(message()) } catch {
      box.focus()
      box.select()
      try { done = doc.execCommand('copy') === true } catch { done = false }
    }
    ui.copied = done ? 'yes' : 'no'
    render()
    clearTimeout(copyTimer)
    if (done) copyTimer = setTimeout(() => { ui.copied = null; render() }, 2400)
  }
  function request() {
    const items = view.requests || []
    if (!items.length) return h('p', { key: 'none', class: 'empty' }, tick(), 'Nothing to ask the broker for. Every policy year is here and current.')
    const on = items.filter((item) => !ui.off.has(item.id))
    return h('div', { key: 'request', class: 'request' },
      h('fieldset', null, h('legend', null, 'Ask for'),
        items.map((item) => h('div', { key: item.id, class: `ask${ui.asked === item.id ? ' on' : ''}` },
          h('input', { type: 'checkbox', id: `ll-ask-${item.id}`, checked: !ui.off.has(item.id), 'aria-label': requestTitle(item), onchange: (event) => askToggle(item, event.target.checked) }),
          h('button', { type: 'button', class: 'ask-name', 'aria-current': ui.asked === item.id ? 'true' : null, onclick: () => openAsk(item, true) }, requestTitle(item)),
          h('span', { class: 'ask-who' }, item.kind === 'basis' ? null : item.carrier)))),
      h('section', { 'aria-labelledby': 'll-message' },
        h('div', { class: 'message-head' }, h('h2', { id: 'll-message' }, 'Message to the broker'),
          h('span', null, ui.message != null && h('button', { key: 'reset', type: 'button', class: 'link', onclick: () => { ui.message = null; ui.subject = null; render() } }, 'Undo my changes'),
            h('button', { key: 'copy', type: 'button', class: 'btn strong', disabled: !on.length && ui.message == null, onclick: copy }, ui.copied === 'yes' ? 'Copied' : 'Copy message'))),
        ui.copied === 'no' && h('p', { key: 'blocked', class: 'alert', role: 'alert' }, 'The browser did not allow the copy. The message is selected: press Ctrl+C, or Cmd+C on a Mac.'),
        h('label', { class: 'subject' }, h('span', null, 'Subject'), h('input', { type: 'text', value: subject(), oninput: (event) => { ui.subject = event.target.value } })),
        on.length || ui.message != null ? h('textarea', {
          key: 'box', class: 'message', 'aria-labelledby': 'll-message', spellcheck: 'true', value: message(),
          rows: String(message().split('\n').reduce((rows, row) => rows + Math.max(1, Math.ceil(row.length / 78)), 1)),
          oninput: (event) => { ui.message = event.target.value; ui.copied = null; render() },
        }) : h('p', { key: 'box', class: 'empty' }, 'Tick at least one item to write the message.')))
  }
  const requestTitle = (item) => {
    const where = [lineShort(item.line), item.term].filter(Boolean).join(' ')
    const is = /,| and /.test(item.term || '') ? 'are' : 'is'
    return { missing: `${where} ${is} not in the file`, stale: `${where} ${is} out of date`, dropped: `A ${lineShort(item.line)} claim is gone from the latest run`, basis: 'What the amounts include is not stated', unread: 'A file could not be read' }[item.kind] || where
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
        h('div', { class: `tape-sum${ui.pick && ui.pick.total && ui.pick.document_id === owner.id ? ' on' : ''}` }, h('span', null, 'Carrier prints'),
          tie.printed != null ? h('button', { type: 'button', class: `fig num${ui.pick && ui.pick.total ? ' picked' : ''}`, 'aria-label': `Carrier prints ${money(tie.printed)}, show the page`, onclick: () => show({ document_id: owner.id, total: true, field }) }, money(tie.printed)) : absent('no total')),
        h('div', { class: 'verdict', role: 'status' },
          !checked ? h('p', { class: 'unchecked' }, 'This run prints no total to check against.')
            : tie.ties ? [h('span', { key: 'w', class: 'verdict-word' }, 'Agrees'), h('span', { key: 'd', class: 'difference' }, tick('big'), '0.00')]
              : [h('span', { key: 'w', class: 'verdict-word' }, over(tie) ? 'We are over by' : 'We are short by'), h('span', { key: 'd', class: 'difference' }, unsigned(tie.delta))]),
        checked && !tie.ties && tapeAction(owner, wait),
        checked && tie.ties && effects.has(owner.id) && h('dl', { key: 'effect', class: 'effect' }, effects.get(owner.id).map((row) => h('div', { key: row.label }, h('dt', null, row.label), h('dd', null, row.from, arrow(), h('b', null, row.to)))))))
  }

  /** One button under the difference, which never moves: check the figure, correct it, save it. */
  function tapeAction(owner, wait) {
    const item = mismatchOf(owner.id)
    if (!item) return null
    const claim = claimOf(item.document_id, item.claim_row_id)
    const field = item.field || 'incurred_total'
    const at = claim && ui.edit && ui.edit.where === 'tape' && ui.edit.key === uid(claim)
    const here = claim && isPicked(claim) && ui.pick.field === field
    const [key, label, act] = at ? ['save', 'Save the figure', () => endEdit(true)]
      : claim && here && ui.big ? ['fix', 'Correct this figure', () => startEdit('tape', claim, field)]
        : claim ? ['check', 'Check the figure', () => { openProof(item); enlarge(true) }]
          : ui.big ? [] : ['find', 'Find the figure', () => { openProof(item); enlarge(true) }]
    return label && h('button', { key, type: 'button', class: 'btn strong act', disabled: wait, onmousedown: at ? (event) => event.preventDefault() : undefined, onclick: act }, label)
  }

  /** What a correction changed further up, as the view gave it before and gives it now. */
  function noteEffect(before, after, id) {
    if (!(after.claims || []).some((claim) => claim.document_id === id && Object.keys(claim.edits || {}).length)) { effects.delete(id); return }
    const rows = []
    const add = (label, from, to, shown) => {
      const earlier = (effects.get(id) || []).find((row) => row.label === label)
      if (from != null && to != null && from !== to) rows.push({ label, from: earlier ? earlier.from : shown(from), to: shown(to) })
      else if (earlier) rows.push(earlier)
    }
    const percent = (value) => `${value}%`
    const touched = new Set()
    for (const year of after.years || []) {
      const was = (before.years || []).find((item) => item.key === year.key)
      for (const line in year.cells || {}) {
        const cell = year.cells[line]
        const old = was && (was.cells || {})[line]
        if (!old || !(cell.document_ids || []).includes(id)) continue
        touched.add(line)
        if (cell.loss_ratio != null && !cell.in_force) add(`${lineShort(line)} ${year.key} loss ratio`, old.loss_ratio, cell.loss_ratio, percent)
        else add(`${lineShort(line)} ${year.key} incurred`, old.incurred, cell.incurred, whole)
      }
    }
    for (const line of touched) add(`${lineShort(line)}, expired years`, ((before.line_totals || {})[line] || {}).loss_ratio_expired, ((after.line_totals || {})[line] || {}).loss_ratio_expired, percent)
    if (rows.length) effects.set(id, rows)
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

  /** The close-up needs to know where the words are; it is drawn as soon as the page has been looked at. */
  function look(image) {
    if (inks.has(image)) return
    inks.set(image, undefined)
    if (inks.size > 8) inks.delete(inks.keys().next().value)
    readInk(doc, image).then((ink) => inks.set(image, ink), () => inks.set(image, null)).then(() => { if (host.isConnected) render() })
  }
  function strip(proof) {
    const size = imageSize(proof.image)
    if (!proof.box || !size) return null
    look(proof.image)
    const ink = inks.get(proof.image)
    if (ink === undefined) return h('div', { class: 'strip waiting' })
    const aspect = size.width / size.height
    const cell = proof.cell_box
    const part = ink ? closeUp(ink, proof.box, cell, aspect, ui.size === 'mid' && ui.tab !== 'request') : { y: Math.max(0, proof.box[1] - 0.06), ht: 0.08, left: { x: proof.box[0], w: proof.box[2] - proof.box[0] }, right: null }
    const marks = [cell || proof.box]
    if (!part.right) return h('div', { class: 'strip' }, crop(proof.image, part.left, part.y, part.ht, aspect, 1, marks))
    const share = part.left.w / (part.left.w + part.right.w)
    return h('div', { class: 'strip two' }, crop(proof.image, part.left, part.y, part.ht, aspect, share, []), crop(proof.image, part.right, part.y, part.ht, aspect, 1 - share, [[Math.max(cell[0], part.right.x + 0.004), ...cell.slice(1)]]))
  }

  function caption(proof) {
    const pick = ui.pick || {}
    const claim = claimOf(pick.document_id, pick.row_id)
    const owner = documentOf(pick.document_id)
    if (ui.blank) return h('p', { class: 'caption' }, ui.blank)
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
      else if (scan) text = ['Find ', who, ', ', h('b', null, COLUMN[pick.field] || 'the row'), '. We read ', h('b', null, show(claim[SHORT[pick.field]])), '. ', h('span', { class: 'aside' }, 'This page is a scan, so nothing is marked on it.')]
      else text = [who, `, ${FIELD_NAME[pick.field] || 'claim'}: we read `, h('b', null, show(claim[SHORT[pick.field]])), '. ', proof.note || 'The row could not be marked on this page.']
    } else if (pick.total) text = [proof.box ? 'The carrier\u2019s own total' : proof.note || 'The carrier\u2019s own total is on this page. It could not be marked.', proof.box && proof.printed_text ? [': ', h('b', null, proof.printed_text)] : '', proof.box ? '.' : '']
    else text = proof.note || (owner && (owner.carrier || owner.line) ? `${[owner.line && lineName(owner.line), owner.carrier].filter(Boolean).join(', ')}. ${owner.valued_at ? `Valued ${date(owner.valued_at)}${owner.current === false ? `, ${owner.age_days} days old` : ''}.` : 'No valuation date.'}` : '')
    const open = claim && mismatchOf(pick.document_id)
    // The figure in question is corrected from the tape, where the difference is.
    const onTapeButton = open && withTape() && open.claim_row_id === claim.row_id
    const canEdit = claim && !proof.partial && FIELD_NAME[pick.field] && !ui.edit && !onTapeButton && !docWaits(pick.document_id)
    const onTape = owner && owner.tie && owner.tie.field === pick.field && ui.tab !== 'claims'
    return h('p', { class: 'caption' }, h('span', null, text), canEdit && h('button', {
      type: 'button', class: 'btn', onclick: () => {
        if (onTape || ui.big) startEdit('tape', claim, (owner.tie && owner.tie.field) || pick.field)
        else { if (!shownClaims().includes(claim)) ui.filter = { line: '', year: '', open: false, large: false, row: uid(claim) }; ui.tab = 'claims'; startEdit('claims', claim, pick.field) }
      },
    }, (claim.edits || {})[pick.field] ? 'Change it again' : 'Correct this figure'))
  }

  const withTape = () => ui.tab === 'history' || ui.tab === 'documents' || (ui.big && ui.tab !== 'request')

  function pane() {
    const proof = ui.proof
    const pick = ui.pick || {}
    const owner = ui.blank ? null : documentOf(pick.document_id) || documentOf(ui.doc)
    const page = proof ? proof.page : 0
    const total = (proof && proof.pages) || (owner && owner.pages) || 0
    const turn = (by) => show({ document_id: owner.id, page: page + by })
    const taped = withTape()
    const zoom = (to) => { ui.zoom = Math.max(1, Math.min(3, to)); render() }
    return h('aside', { key: 'pane', class: `pane${taped ? '' : ' no-tape'}`, 'aria-label': 'Proof' },
      h('div', { class: 'pane-head' },
        ui.big && h('button', { key: 'close', type: 'button', class: 'btn pane-close', onclick: () => enlarge(false) }, 'Back to the account'),
        h('span', { class: 'file', title: owner && owner.filename }, owner ? owner.filename : ''),
        ui.big && sampleNote() && h('span', { key: 'sample', class: 'from' }, sampleNote()),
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
        h('div', { key: 'sheet', class: 'proof' },
          caption(proof),
          !ui.big && proof && proof.image && strip(proof),
          h('div', { class: 'sheet-scroll' },
            proof && proof.image ? h('div', { key: `${proof.document_id}|${proof.page}`, class: 'sheet', style: ui.big && ui.zoom !== 1 ? `width:${ui.zoom * 100}%` : null },
              // Its shape is known before it has loaded, so the marked row can be scrolled to straight away.
              h('img', { src: proof.image, style: shape(proof.image), alt: `Page ${proof.page} of ${owner ? owner.filename : 'the document'}` }),
              proof.box && h('i', { key: 'row' + keyOf(pick), class: 'row-mark', style: place(proof.box, 3) }))
              : proof && !ui.asking ? h('p', { key: 'no', class: 'empty' }, proof.note || 'This page cannot be shown.') : null)),
        taped && tape()))
  }
  const shape = (image) => {
    const size = imageSize(image)
    return size ? `aspect-ratio:${size.width} / ${size.height}` : null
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
        const earlier = view
        view = next.view
        viewText = text
        const after = documentOf(ui.doc)
        for (const item of view.documents || []) {
          const old = (earlier.documents || []).find((entry) => entry.id === item.id)
          if (old && old.tie && item.tie && old.tie.extracted !== item.tie.extracted) noteEffect(earlier, view, item.id)
        }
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
    const size = width >= 1320 ? 'wide' : width >= 1100 ? 'mid' : 'narrow'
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

const READABLE = /\.(eml|pdf|xlsx|csv)$/i

// What the sample email holds, unless the host says otherwise in `sample`.
const SAMPLE = {
  from: 'Dana Whitlock', subject: 'Marlowick Grading & Paving - 1/1/27 renewal submission', received: '2026-12-14',
  files: [
    ['Quillhaven WC loss run 2022-2026.pdf', 'Workers\u2019 comp, five years'],
    ['Dunmarrow auto losses.pdf', 'Auto, five years, one page a scan'],
    ['GL loss run - prior carrier.pdf', 'General liability, 2022 and 2024'],
    ['Fennick GL 2025-2026.pdf', 'General liability, 2025 and 2026'],
    ['Fennick GL 2025 at year end.pdf', 'The same policy, valued a year ago'],
    ['WC loss run (copy).pdf', 'The first file again'],
    ['Schedule of values 2027.xlsx', 'Not a loss run'],
  ].map(([name, note]) => ({ name, note })),
}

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
    refused = bad.length ? `${listed(bad.map((file) => file.name))} cannot be read here. Use an email saved as .eml, a PDF, or a spreadsheet saved as .xlsx or .csv.` : null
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
      h('p', { class: 'standing' }, 'LossLift reads the loss runs a broker sends, adds up every claim, and shows where a carrier\u2019s own total does not agree.'),
      (state.error || refused) && h('p', { key: 'err', class: 'alert', role: 'alert' }, refused || state.error.message || state.error),
      h('p', { class: 'ways' }, h('b', null, 'Drop the broker\u2019s email anywhere on this screen,'), ' or ',
        h('button', { type: 'button', class: 'link choose', onclick: choose }, 'choose files'), '.',
        h('input', { type: 'file', multiple: true, accept: '.eml,.pdf,.xlsx,.csv', class: 'vh', tabindex: '-1', 'aria-hidden': 'true', onchange: (event) => { take(event.target.files); event.target.value = '' } })),
      h('p', { class: 'about' }, 'From an email, LossLift reads PDF loss runs. Upload a spreadsheet loss run on its own.'),
      recent.length > 0 && h('section', { key: 'recent', class: 'recent' }, h('h2', null, 'Open again'),
        h('ul', null, recent.map((item, i) => h('li', { key: item.id || i }, h('button', { type: 'button', class: 'link', onclick: () => send({ type: 'recent', id: item.id, nonce: ++nonce }) }, item.name || item.id), h('span', { class: 'under' }, [item.status_label, date(item.received)].filter(Boolean).join(', ')))))))
  }
  /** The other half is the desk: the sample email lies on it, then the files being read. */
  function desk(busy) {
    if (busy) {
      const files = waitingFiles()
      return h('div', { key: 'desk', class: 'landing' }, files.length > 0 && h('ul', { key: 'files', class: 'pile' }, files.map((file, i) => h('li', { key: `${i} ${file.name}` }, h('b', null, file.name), file.status && h('span', { class: 'under' }, file.status)))))
    }
    const sample = { ...SAMPLE, ...state.sample }
    return h('div', { key: 'desk', class: 'landing' }, state.sample_available && h('section', { key: 'sample', class: 'letter', 'aria-labelledby': 'll-sample' },
      h('p', { class: 'letter-from' }, `${sample.from}, ${date(sample.received) || sample.received}`),
      h('h2', { id: 'll-sample' }, sample.subject),
      h('p', { class: 'letter-count' }, sentence(`${word(sample.files.length)} ${sample.files.length === 1 ? 'attachment' : 'attachments'}`)),
      h('ul', null, sample.files.map((file) => h('li', { key: file.name }, h('span', null, file.name), h('span', { class: 'what' }, file.note)))),
      h('div', { class: 'letter-do' },
        h('button', { type: 'button', class: 'btn strong', onclick: () => { state.busy = state.busy || true; sent = null; refused = null; render(); send({ type: 'sample', nonce: ++nonce }) } }, 'Open the sample submission'),
        h('p', null, 'A synthetic sample: every name and figure is invented, and one figure on the scanned page is planted wrong.'))))
  }
  function render() {
    const busy = !!(state.busy || sent)
    patchKids(host, [h('main', {
      key: 'intake', class: `intake${over ? ' over' : ''}`,
      ondragover: (event) => { event.preventDefault(); if (!over && !busy) { over = true; render() } },
      ondragleave: (event) => { if (!event.currentTarget.contains(event.relatedTarget)) { over = false; render() } },
      ondrop: (event) => { event.preventDefault(); over = false; busy ? render() : take(event.dataTransfer.files) },
    }, h('div', { class: 'intake-text' }, h('span', { class: 'brand' }, 'LossLift'), busy ? reading() : door()), desk(busy),
      over && h('p', { key: 'over', class: 'let-go', role: 'status' }, 'Let go to read it'))], false)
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
