// Behaviour tests for the workspace screen. Run: node ui/workspace/workspace.test.mjs
// Needs jsdom, from NODE_PATH, a local install, or JSDOM_FROM=/dir/with/node_modules/.
import { createRequire } from 'node:module'
import assert from 'node:assert/strict'

let JSDOM
for (const from of [process.env.JSDOM_FROM, import.meta.url, '/home/claude/tools/']) {
  try { if (from) ({ JSDOM } = createRequire(from)('jsdom')); if (JSDOM) break } catch { /* try the next place */ }
}
if (!JSDOM) { console.log('skipped: jsdom is not installed'); process.exit(0) }
const { mount, mountIntake, readAmount } = await import('./workspace.js')

const PIXEL = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAABZYAAARRCAYAAAB3fBCuAAAA'
const copy = (value) => JSON.parse(JSON.stringify(value))
const claim = (doc, row, number, line, year, incurred, more = {}) => ({
  row_id: row, document_id: doc, run_id: null, number, line, carrier: 'Quillhaven Mutual', policy: 'P-1', year,
  date_of_loss: `${year}-03-04`, date_reported: null, status: 'CLOSED', description: 'Backed into gate', claimant: 'A. Person',
  paid: incurred, reserve: '0.00', recovery: null, incurred, valued_at: '2026-11-30', history: [], development: null,
  page: 1, method: 'digital', trusted: true, note: null, dropped: false, edits: {}, ...more,
})
const cell = (state, doc, term, incurred, more = {}) => ({ state, term_key: term, carrier: 'Quillhaven Mutual', policy: 'P-1', start: '2025-01-01', end: '2026-01-01',
  valued_at: '2026-11-30', age_days: 14, claims: 1, open: 0, paid: incurred, reserve: '0.00', recovery: null, incurred, premium: null, loss_ratio: null, note: null, document_ids: [doc], ...more })
const documentRow = (id, line, printed, extracted) => ({ id, attachment_id: `a-${id}`, position: 1, filename: `${id}.pdf`, outcome: 'accepted', reason: null, set_aside: false,
  status: printed === extracted ? 'clean' : 'needs_review', carrier: 'Quillhaven Mutual', line, policy: 'P-1', terms: [], valued_at: '2026-11-30', age_days: 14, current: true, method: 'mixed',
  pages: 2, runs: 1, claims: 2, tie: { field: 'incurred_total', printed, extracted, delta: (extracted - printed).toFixed(2), ties: printed === extracted, page: 2 }, blocking: 0 })
// Both documents have a row "p1r8": a row id is only unique inside its document.
const VIEW = {
  account: { name: 'Tidewater Grading & Paving LLC', status: 'incomplete', sender: 'Dana <dana@brokerage.example>', received: '2026-12-14T09:41:00-05:00', source: 'email' },
  settings: { as_of: '2026-12-14', lookback_years: 5, max_age_days: 90, large_loss: '25000.00' },
  metrics: { claims: 4, open: 0, incurred: '70000.00', premium: null, loss_ratio: null, years_complete: 0, years_required: 1 },
  lines: ['WC', 'AUTO', 'GL'],
  documents: [documentRow('wc', 'WC', '1500.00', '1500.00'), documentRow('auto', 'AUTO', '18500.00', '68500.00')],
  years: [{ key: '2025', label: '2025–26', start: '2025-01-01', end: '2026-01-01', claims: 4, open: 0, incurred: '70000.00', premium: null, loss_ratio: null,
    cells: { WC: cell('current', 'wc', 'WC|1', '1500.00'), AUTO: cell('review', 'auto', 'AUTO|1', '68500.00'), GL: cell('missing', null, null, null, { document_ids: [], claims: null }) } }],
  attention: [
    { id: 'm', kind: 'mismatch', level: 'blocking', title: 'Auto does not tie', detail: 'Off by 50,000.00.', document_id: 'auto', claim_row_id: 'p1r8', field: 'incurred_total', delta: '50000.00', page: 1, rule: 'R-04', request_id: null },
    { id: 'g', kind: 'missing', level: 'ask', title: 'GL 2025 is not in the file', detail: 'Ask.', document_id: null, claim_row_id: null, request_id: 'r1' }],
  claims: [claim('wc', 'p1r8', 'WC-1', 'WC', '2025', '1000.00'), claim('wc', 'p1r9', 'WC-2', 'WC', '2025', '500.00', { reserve: null }),
    claim('auto', 'p1r8', 'BA-1', 'AUTO', '2025', '68400.00', { method: 'vision' }), claim('auto', 'p1r9', 'BA-2', 'AUTO', '2025', '100.00')],
  requests: [{ id: 'r1', kind: 'missing', line: 'GL', term: '2025–26', text: 'GL 2025: please send a run.' }, { id: 'r2', kind: 'stale', line: 'WC', term: '2024', text: 'WC 2024: a newer run.' }],
  request_message: 'Hello,\n\n1. GL 2025: please send a run.\n2. WC 2024: a newer run.\n\nThank you.',
}
const corrected = () => {
  const view = copy(VIEW)
  view.claims[2].incurred = '18400.00'
  view.claims[2].edits = { incurred_total: { from: '68400.00', to: '18400.00' } }
  view.documents[1] = documentRow('auto', 'AUTO', '18500.00', '18500.00')
  view.years[0].cells.AUTO = cell('current', 'auto', 'AUTO|1', '18500.00')
  view.attention.shift()
  return view
}

function open(view = VIEW, { shadow = false, width = 1440 } = {}) {
  const { window } = new JSDOM('<!doctype html><body><div id="host"></div></body>', { pretendToBeVisual: true })
  window.innerWidth = width
  globalThis.document = window.document
  const outer = window.document.getElementById('host')
  const root = shadow ? outer.attachShadow({ mode: 'open' }).appendChild(window.document.createElement('div')) : outer
  const sent = []
  const api = mount(root, { view: copy(view) }, (event) => sent.push(event))
  const all = (query) => [...root.querySelectorAll(query)]
  return {
    window, root, api, sent, all, one: (query) => root.querySelector(query),
    button: (text) => all('button').find((el) => el.textContent.trim().startsWith(text)),
    key: (el, key) => el.dispatchEvent(new window.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })),
    type: (el, value) => { el.focus(); el.value = value; el.dispatchEvent(new window.Event('input', { bubbles: true })) },
    active: () => root.getRootNode().activeElement,
  }
}

const tests = {
  'amounts are read the way people type them'() {
    for (const [text, value] of [['18400', '18400.00'], ['$18,400.5', '18400.50'], ['(1,200.00)', '-1200.00'], ['0', '0.00'], ['.5', '0.50'], ['1,23', null], ['12a', null], ['', null], ['-', null], ['1.234', null]]) assert.equal(readAmount(text), value, text)
  },
  'opens on the run that does not agree and asks for its printed total'() {
    const s = open()
    assert.deepEqual([s.sent[0].type, s.sent[0].document_id, s.sent[0].total_field], ['evidence', 'auto', 'incurred_total'])
    assert.match(s.one('.verdict').textContent, /over by50,000.00/)
    assert.match(s.one('.standing').textContent, /Workers’ comp is complete.*Auto is 50,000.00 away.*GL 2025 is not in the file/)
  },
  'a missing amount says so and is never a zero'() {
    const s = open()
    s.button('Claims').click()
    const row = s.all('.claims tbody')[1]
    assert.match(row.textContent, /not printed/)
    assert.doesNotMatch(row.textContent, /(^|[^\d])0\.00/)
  },
  'correcting a figure on the tape sends the right document and row, then the tape ties'() {
    const s = open()
    s.button('Check the figure').click()
    const figure = s.all('.tape .fig').find((el) => el.textContent.includes('68,400.00'))
    figure.focus()
    s.key(figure, 'Enter')
    assert.equal(s.active(), s.one('.edit'))
    s.type(s.one('.edit'), '18,400')
    s.key(s.one('.edit'), 'Enter')
    const { nonce, ...event } = s.sent.at(-1)
    assert.ok(nonce)
    assert.deepEqual(event, { type: 'edit', document_id: 'auto', row_id: 'p1r8', field: 'incurred_total', value: '18400.00' })
    assert.ok(s.one('.tape-foot').classList.contains('wait'), 'figures that will change are dimmed')
    assert.match(s.one('.tape .typed').textContent, /68,400.00 18,400.00/)
    const focused = s.active()
    s.api.update({ view: corrected() })
    assert.equal(s.active(), focused, 'focus stays on the corrected figure')
    assert.ok(!s.one('.tape-foot').classList.contains('wait'))
    assert.match(s.one('.verdict').textContent, /Agrees0.00/)
    assert.ok(s.one('.verdict .tick'))
    s.button('Back to the account').click()
    assert.equal(s.all('.history .red').length, 0)
    s.all('button').find((el) => el.textContent === 'Undo').click()
    assert.equal(s.sent.at(-1).type, 'undo_edit')
  },
  'a figure that is not an amount is refused in place, Escape puts it back'() {
    const s = open()
    s.button('Claims').click()
    const figure = s.all('.claims .fig.num')[2]
    figure.focus()
    s.key(figure, '9')
    assert.equal(s.one('.edit').value, '9', 'typing over a figure replaces it')
    const before = s.sent.length
    s.type(s.one('.edit'), 'abc')
    s.key(s.one('.edit'), 'Enter')
    assert.match(s.one('.edit-bad').textContent, /amount/)
    s.key(s.one('.edit'), 'Escape')
    assert.equal(s.one('.edit'), null)
    assert.equal(s.sent.length, before)
    assert.match(s.active().textContent, /1,000.00/)
  },
  'arrow keys walk the figures'() {
    const s = open()
    s.button('Claims').click()
    const start = s.all('.claims .fig.num')[0]
    start.focus()
    s.key(start, 'ArrowRight')
    assert.match(s.active().getAttribute('aria-label'), /WC-1, total reserve/)
    s.key(s.active(), 'ArrowDown')
    assert.match(s.active().getAttribute('aria-label'), /WC-2, total reserve not printed/)
    assert.equal(s.all('.claims .fig[tabindex="0"]').length, 1, 'the table is one tab stop')
  },
  'a premium being typed survives a refresh and is sent on Enter'() {
    const s = open()
    const input = s.one('input[aria-label="WC 2025–26 premium"]')
    s.type(input, '54,000')
    const refreshed = copy(VIEW)
    s.api.update({ view: refreshed, evidence: { document_id: 'auto', row_id: null, field: 'incurred_total', page: 2, pages: 2, image: PIXEL, box: [0.1, 0.5, 0.9, 0.52], cell_box: [0.8, 0.5, 0.9, 0.52], note: '', printed_text: '18,500.00' } })
    assert.equal(s.active(), input)
    assert.equal(input.value, '54,000')
    s.key(input, 'Enter')
    assert.deepEqual([s.sent.at(-1).type, s.sent.at(-1).term_key, s.sent.at(-1).value], ['premium', 'WC|1', '54000.00'])
    const priced = copy(VIEW)
    Object.assign(priced.years[0].cells.WC, { premium: '54000.00', loss_ratio: '2.8' })
    s.api.update({ view: priced })
    assert.match(s.one('.history').textContent, /2.8% of/)
    const other = s.one('input[aria-label="AUTO 2025–26 premium"]') || s.one('input[aria-label="Auto 2025–26 premium"]')
    s.type(other, '61,2')
    s.api.update({ view: corrected() })
    s.type(other, '61,200')
    other.blur()
    assert.equal(s.sent.at(-1).value, '61200.00', 'a draft in another cell is not lost to a refresh')
  },
  'late evidence for another figure does not replace the one on screen'() {
    const s = open()
    const reply = (row, box) => ({ evidence: { document_id: 'auto', row_id: row, field: 'incurred_total', page: 1, pages: 2, image: PIXEL + row, box, cell_box: null, note: '', printed_text: null } })
    const line = (number) => s.all('.tape-line').find((el) => el.textContent.includes(number)).querySelector('.fig')
    line('BA-1').click()
    line('BA-2').click()
    s.api.update(reply('p1r9', [0, 0.4, 1, 0.42]))
    s.api.update(reply('p1r8', null))
    assert.ok(s.one('.row-mark'), 'the mark for BA-2 is still there')
    assert.match(s.one('.caption').textContent, /BA-2/)
    line('BA-1').click()
    assert.equal(s.one('.row-mark'), null)
    assert.match(s.one('.caption').textContent, /68,400.00.*scan, so the row is not marked/)
    const n = s.sent.length
    line('BA-2').click()
    assert.equal(s.sent.length, n, 'a page already seen is not asked for again')
  },
  'nodes are patched, not rebuilt, and scroll is kept'() {
    const s = open()
    const table = s.one('.history')
    s.one('.scroll').scrollTop = 40
    s.api.update({ view: corrected() })
    assert.equal(s.one('.history'), table)
    assert.equal(s.one('.scroll').scrollTop, 40)
  },
  'claims filter by year, line, open and size'() {
    const s = open()
    s.button('Claims').click()
    s.all('.pick').find((el) => el.textContent === 'Auto').click()
    assert.equal(s.all('.claims tbody').length, 2)
    s.all('.pick').find((el) => el.textContent.startsWith('25,000')).click()
    assert.equal(s.all('.claims tbody').length, 1)
    s.all('.pick').find((el) => el.textContent === 'Open').click()
    assert.match(s.one('.empty').textContent, /No claim matches/)
  },
  'an unticked item leaves the message and the rest is renumbered'() {
    const s = open()
    s.button('Broker request').click()
    const box = s.all('.ask input')[0]
    box.checked = false
    box.dispatchEvent(new s.window.Event('change', { bubbles: true }))
    assert.equal(s.one('.message').textContent, 'Hello,\n\n1. WC 2024: a newer run.\n\nThank you.')
  },
  'an error is said once and stops the waiting'() {
    const s = open()
    s.type(s.one('input[aria-label="WC 2025–26 premium"]'), '100')
    s.key(s.active(), 'Enter')
    assert.ok(s.one('.cell.wait'))
    s.api.update({ view: copy(VIEW), error: { nonce: s.sent.at(-1).nonce, message: 'Not saved.' } })
    assert.match(s.one('.alert').textContent, /Not saved/)
    assert.equal(s.one('.wait'), null)
    s.button('Dismiss').click()
    assert.equal(s.one('.alert'), null)
  },
  'a download is saved once, and only if this screen asked for it'() {
    const s = open()
    let saved = 0
    s.window.URL.createObjectURL = () => 'blob:x'
    s.window.URL.revokeObjectURL = () => {}
    s.window.HTMLAnchorElement.prototype.click = () => { saved += 1 }
    s.button('Export').click()
    s.button('Excel workbook').click()
    const file = { nonce: s.sent.at(-1).nonce, name: 'x.xlsx', mime: 'a/b', b64: 'aGk=' }
    s.api.update({ view: copy(VIEW), download: { ...file, nonce: 1 } })
    s.api.update({ view: copy(VIEW), download: file })
    s.api.update({ view: copy(VIEW), download: file })
    assert.equal(saved, 1)
  },
  'works in a shadow root, when narrow, and with nothing in it'() {
    const s = open(VIEW, { shadow: true })
    s.type(s.one('.premium input'), '5')
    s.api.update({ view: corrected() })
    assert.equal(s.active().value, '5')
    const n = open(VIEW, { width: 1024 })
    assert.equal(n.one('.ll').getAttribute('data-size'), 'narrow')
    assert.ok(!n.one('.ll').hasAttribute('data-big'))
    n.one('.history .fig').click()
    assert.ok(n.one('.ll').hasAttribute('data-big'), 'the page takes the screen when there is no room beside it')
    n.key(n.one('.pane'), 'Escape')
    assert.ok(!n.one('.ll').hasAttribute('data-big'))
    const empty = open({ account: {}, settings: {}, metrics: {}, lines: [], documents: [], years: [], attention: [], claims: [], requests: [], request_message: '' })
    for (const tab of ['Claims', 'Documents', 'Broker request', 'Loss history']) empty.button(tab).click()
    assert.equal(empty.sent.length, 0)
  },
  async 'intake sends files as base64, refuses what it cannot read, and says what it is reading'() {
    const { window } = new JSDOM('<body><div id="r"></div></body>')
    const root = window.document.getElementById('r')
    const sent = []
    const api = mountIntake(root, { recent: [], sample_available: true }, (event) => sent.push(event))
    const drop = (files) => { const event = new window.Event('drop', { bubbles: true, cancelable: true }); event.dataTransfer = { files }; root.querySelector('.landing').dispatchEvent(event) }
    const file = (name) => ({ name, arrayBuffer: async () => new TextEncoder().encode('hi').buffer })
    drop([file('notes.docx')])
    assert.match(root.querySelector('.alert').textContent, /notes.docx cannot be read/)
    drop([file('mail.EML'), file('auto.pdf')])
    await new Promise((resolve) => setTimeout(resolve, 5))
    assert.deepEqual(sent[0].files, [{ name: 'mail.EML', b64: 'aGk=' }, { name: 'auto.pdf', b64: 'aGk=' }])
    assert.match(root.textContent, /Reading 2 files.*mail.EML/)
    api.update({ busy: null, error: { message: 'That email holds no loss runs.' } })
    assert.match(root.querySelector('.alert').textContent, /no loss runs/)
    ;[...root.querySelectorAll('button')].find((el) => el.textContent.includes('sample')).click()
    assert.equal(sent.at(-1).type, 'sample')
  },
}

let failed = 0
for (const [name, run] of Object.entries(tests)) {
  try { await run(); console.log(`ok    ${name}`) } catch (error) { failed += 1; console.log(`FAIL  ${name}\n      ${String(error.stack).split('\n').slice(0, 6).join('\n      ')}`) }
}
console.log(failed ? `${failed} failed` : `${Object.keys(tests).length} passed`)
process.exit(failed ? 1 : 0)
