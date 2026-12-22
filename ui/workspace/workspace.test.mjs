// Behaviour tests for the workspace screen. Run: node ui/workspace/workspace.test.mjs
// Needs jsdom, from NODE_PATH, a local install, or JSDOM_FROM=/dir/with/node_modules/.
import { createRequire } from 'node:module'
import assert from 'node:assert/strict'

let JSDOM
for (const from of [process.env.JSDOM_FROM, import.meta.url, '/home/claude/tools/']) {
  try { if (from) ({ JSDOM } = createRequire(from)('jsdom')); if (JSDOM) break } catch { /* try the next place */ }
}
if (!JSDOM) { console.log('skipped: jsdom is not installed'); process.exit(0) }
const { closeUp, mount, mountIntake, readAmount } = await import('./workspace.js')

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
  account: { name: 'Marlowick Grading & Paving LLC', status: 'incomplete', sender: 'Dana <dana@brokerage.example>', received: '2026-12-14T09:41:00-05:00', source: 'email' },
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
    assert.match(s.one('.standing').textContent, /^Auto is 50,000.00 over the carrier’s own total. GL 2025 is not in the file\. $/)
  },
  'a missing amount says so and is never a zero'() {
    const s = open()
    s.button('Claims').click()
    const row = s.all('.claims .claim').find((el) => el.textContent.includes('WC-2'))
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
    assert.match(s.one('.caption').textContent, /Find BA-1, Total Incurred. We read 68,400.00.*scan/)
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
    assert.equal(s.all('.claims .claim').length, 2)
    s.all('.pick').find((el) => el.textContent.startsWith('25,000')).click()
    assert.equal(s.all('.claims .claim').length, 1)
    s.all('.pick').find((el) => el.textContent === 'Open').click()
    assert.match(s.one('.empty').textContent, /No claim matches/)
  },
  'an unticked item leaves the message and the rest is renumbered'() {
    const s = open()
    s.button('Broker request').click()
    const box = s.all('.ask input')[0]
    box.checked = false
    box.dispatchEvent(new s.window.Event('change', { bubbles: true }))
    assert.equal(s.one('.message').value, 'Hello,\n\n1. WC 2024: a newer run.\n\nThank you.')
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
  'an error is said beside the enlarged page, not behind it'() {
    const s = open()
    s.one('.act').click()
    s.one('.act').click()
    s.type(s.one('.edit'), '99')
    s.key(s.active(), 'Enter')
    s.api.update({ view: copy(VIEW), error: { nonce: s.sent.at(-1).nonce, message: 'Not saved.' } })
    assert.ok(s.one('.ll').hasAttribute('data-big'))
    assert.match(s.one('.pane .alert').textContent, /Not saved/)
    assert.equal(s.one('.work .alert'), null, 'and said once')
    s.button('Back').click()
    assert.match(s.one('.work .alert').textContent, /Not saved/, 'it is still there on the account')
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
    assert.equal(empty.sent.length, 0)
    assert.equal(empty.one('.tabs'), null, 'nothing to look through and nothing to export')
    assert.equal(empty.button('Export'), undefined)
    empty.button('Choose files').click()
    assert.equal(empty.sent.at(-1).type, 'close')
  },
  'the wordmark goes back to the submissions'() {
    const s = open()
    s.one('.brand').click()
    const { nonce, ...event } = s.sent.at(-1)
    assert.ok(nonce)
    assert.deepEqual(event, { type: 'close' })
  },
  'one button under the difference checks, corrects and saves'() {
    const s = open()
    const act = () => s.one('.act')
    assert.equal(act().textContent, 'Check the figure')
    act().click()
    assert.ok(s.one('.ll').hasAttribute('data-big'))
    assert.match(s.active().textContent, /68,400.00/, 'focus lands on the figure in question')
    const desk = [...s.one('.desk').children].map((el) => el.className.split(' ')[0])
    assert.deepEqual(desk, ['proof', 'tape'], 'the page is left of the tape')
    assert.equal(act().textContent, 'Correct this figure')
    act().click()
    assert.equal(s.active(), s.one('.edit'))
    s.type(s.one('.edit'), '18400')
    assert.equal(act().textContent, 'Save the figure')
    act().click()
    assert.deepEqual([s.sent.at(-1).type, s.sent.at(-1).value], ['edit', '18400.00'])
    assert.ok(act().hasAttribute('disabled'), 'a second press cannot start another edit')
  },
  'a correction says what it changed, from the figures before and after, and forgets it on undo'() {
    const before = copy(VIEW)
    Object.assign(before.years[0].cells.AUTO, { premium: '43900.00', loss_ratio: '156.0' })
    before.line_totals = { AUTO: { incurred: '68500.00', incurred_expired: '68500.00', premium_expired: '43900.00', loss_ratio_expired: '156.0', note: null } }
    const after = corrected()
    Object.assign(after.years[0].cells.AUTO, { premium: '43900.00', loss_ratio: '42.1', corrected: 1 })
    after.line_totals = { AUTO: { ...before.line_totals.AUTO, incurred: '18500.00', incurred_expired: '18500.00', loss_ratio_expired: '42.1' } }
    const s = open(before)
    s.button('Check the figure').click()
    assert.equal(s.one('.effect'), null)
    s.api.update({ view: after, evidence: { document_id: 'auto', row_id: 'p1r8', field: 'incurred_total', page: 1, pages: 2, image: PIXEL, box: null, cell_box: null, note: '', printed_text: null } })
    assert.deepEqual(s.all('.effect > span').map((el) => el.textContent), ['Auto 2025 loss ratio 156.0% to 42.1%', 'Auto, expired years 156.0% to 42.1%'])
    assert.match(s.one('.history .blue').textContent, /1 corrected/)
    s.api.update({ view: copy(after) })
    assert.equal(s.all('.effect > span').length, 2, 'it stays until the correction is taken back')
    s.api.update({ view: before })
    assert.equal(s.one('.effect'), null)
  },
  'only the figure in question is red; the rest of its run is not confirmed'() {
    const view = copy(VIEW)
    view.years.push({ ...copy(view.years[0]), key: '2024', label: '2024–25' })
    view.years[0].cells.AUTO.suspect = true
    view.years[1].cells.AUTO.suspect = false
    const s = open(view)
    assert.equal(s.all('.history tbody .wrong').length, 1)
    const other = s.all('.history tbody tr')[1].querySelector('.unsure .fig')
    assert.match(other.getAttribute('aria-label'), /not confirmed/)
    assert.doesNotMatch(s.one('.history tbody').textContent, /not confirmed/, 'the heading says it once; the cells are only lighter')
    assert.match(s.one('.history thead').textContent, /AutoOver by 50,000.00/)
    assert.equal(s.one('.history .final'), null, 'no double rule under a total that holds an open mismatch')
    s.api.update({ view: corrected() })
    assert.equal(s.one('.history .final'), null, 'nor while a year is missing')
    const whole = corrected()
    whole.account_total = { totals_final: true }
    s.api.update({ view: whole })
    assert.ok(s.one('.history .final'))
  },
  'a term still running shows its premium and no ratio'() {
    const view = copy(VIEW)
    Object.assign(view.years[0].cells.WC, { premium: '5000.00', loss_ratio: '30.0', in_force: true, months: 11 })
    const s = open(view)
    assert.doesNotMatch(s.one('.history tbody').textContent, /30.0%/)
    assert.match(s.one('.history tbody').textContent, /In force, 11 months/)
  },
  'a claims group adds to its cell in the loss history, and says when an amount is missing'() {
    const s = open()
    s.button('Claims').click()
    const group = (name) => s.all('.claims .group').find((el) => el.textContent.startsWith(name))
    assert.match(group('Auto 2025').textContent, /2 claims.*68,500.00$/)
    assert.equal(s.all('.claims thead th').some((el) => el.textContent === 'Recovered'), false, 'no column for what nobody printed')
    assert.match(group('Workers’ comp 2025').textContent, /0.001 not printed.*1,500.00$/)
  },
  'the message can be edited, and ticking an item then only touches its own line'() {
    const s = open()
    s.button('Broker request').click()
    s.type(s.one('.message'), VIEW.request_message.replace('Hello', 'Hi Dana'))
    s.one('.message').blur()
    const tickBox = (i, on) => { const box = s.all('.ask input')[i]; box.checked = on; box.dispatchEvent(new s.window.Event('change', { bubbles: true })) }
    tickBox(0, false)
    assert.equal(s.one('.message').value, 'Hi Dana,\n\n1. WC 2024: a newer run.\n\nThank you.')
    s.api.update({ view: corrected() })
    assert.match(s.one('.message').value, /^Hi Dana/, 'a refresh does not lose the edit')
    s.type(s.one('.subject input'), 'Two things')
    s.window.URL.createObjectURL = () => 'blob:x'
    s.button('Export').click()
    s.all('.menu-item').at(-1).click()
    const event = s.sent.at(-1)
    assert.deepEqual([event.kind, event.exclude, event.message, event.subject], ['request', ['r1'], s.one('.message').value, 'Two things'])
    tickBox(0, true)
    assert.equal(s.one('.message').value, 'Hi Dana,\n\n1. WC 2024: a newer run.\n2. GL 2025: please send a run.\n\nThank you.')
    s.button('Undo my changes').click()
    assert.equal(s.one('.message').value, VIEW.request_message)
  },
  async 'a copy the browser refuses is said, with the message selected'() {
    const s = open()
    s.button('Broker request').click()
    s.button('Copy message').click()
    await new Promise((resolve) => setTimeout(resolve, 5))
    assert.match(s.one('.alert').textContent, /did not allow the copy.*Ctrl\+C/)
    assert.equal(s.active(), s.one('.message'))
    assert.equal(s.one('.message').selectionEnd, VIEW.request_message.length)
    assert.equal(s.button('Copied'), undefined)
    Object.defineProperty(s.window.navigator, 'clipboard', { value: { writeText: async (text) => { s.copied = text } }, configurable: true })
    s.button('Copy message').click()
    await new Promise((resolve) => setTimeout(resolve, 5))
    assert.equal(s.copied, VIEW.request_message)
    assert.ok(s.button('Copied'))
  },
  'the broker request shows the page behind an item, or none, and gives the desk back'() {
    const view = copy(VIEW)
    view.attention.push({ id: 's', kind: 'stale', level: 'ask', title: 'WC is old', detail: '', document_id: 'wc', claim_row_id: null, page: null, request_id: 'r2' })
    const s = open(view)
    s.button('Broker request').click()
    assert.deepEqual([s.sent.at(-1).document_id, s.sent.at(-1).page], ['wc', 1])
    s.button('GL 2025').click()
    assert.match(s.one('.caption').textContent, /in none of the files/)
    assert.equal(s.one('.sheet'), null)
    s.api.update({ evidence: { document_id: 'wc', row_id: null, field: null, page: 1, pages: 2, image: PIXEL, box: null, cell_box: null, note: '', printed_text: null } })
    assert.equal(s.one('.sheet'), null, 'a late page does not appear under an item that has none')
    s.button('Loss history').click()
    assert.match(s.one('.file').textContent, /auto.pdf/)
  },
  'the as-of date reads in words and is changed in a date box'() {
    const s = open()
    assert.match(s.one('.settings').textContent, /As of Dec 14, 2026/)
    s.button('Dec 14').click()
    const box = s.active()
    assert.equal(box.type, 'date')
    box.value = '2026-11-30'
    s.key(box, 'Enter')
    assert.deepEqual([s.sent.at(-1).type, s.sent.at(-1).as_of], ['settings', '2026-11-30'])
    assert.equal(s.one('.settings input[type=date]'), null)
  },
  'rule numbers stay inside the checks'() {
    const view = copy(VIEW)
    view.attention[0].findings = [{ document_id: 'auto', rule: 'R-04', message: 'Off by 50,000.00.' }, { document_id: 'auto', rule: 'R-01', message: 'Paid and reserve do not add up.' }]
    const s = open(view)
    assert.doesNotMatch(s.one('.questions').textContent, /R-0/)
    s.button('All two checks').click()
    assert.match(s.one('.questions').textContent, /R-04.*R-01/)
  },
  'the close-up folds the page to its headings, claim numbers and every money column, and cuts through nothing'() {
    // A page of 400 x 300: a heading, eight rows, a total. Number, date, a long description, then paid, reserve and incurred.
    const width = 400, height = 300, dark = new Uint8Array(width * height)
    const block = (x0, x1, y0, y1) => { for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) dark[y * width + x] = 1 }
    const amount = (end, y) => { for (const [from, to] of [[24, 19], [18, 13], [10, 6], [5, 0]]) block(end - from, end - to, y, y + 5); block(end - 12, end - 11, y + 4, y + 5) }
    const columns = [[20, 56], [66, 96], [110, 230], [256, 280], [306, 330], [356, 380]]
    const rows = [30, ...Array.from({ length: 8 }, (_, i) => 60 + i * 14), 180]
    for (const y of rows) { for (const [a, b] of columns.slice(0, y === 180 ? 1 : 3)) block(a, b, y, y + 5); for (const [a, b] of columns.slice(3)) y === 30 ? block(a, b, y, y + 5) : amount(b, y) }
    const total = [0.05, 178 / height, 0.95, 187 / height]
    const cell = [354 / width, 178 / height, 382 / width, 187 / height]
    for (const room of [{ width: 420, height: 130 }, { width: 300, height: 500 }]) {
      const { columns: shown, bands } = closeUp({ width, height, dark: dark.slice() }, total, cell, width / height, room)
      const has = (list, [from, to], a, b) => list.some((part) => part[a] <= from + 1e-6 && part[a] + part[b] >= to - 1e-6)
      const cut = (list, [from, to], a, b) => list.some((part) => [part[a], part[a] + part[b]].some((edge) => edge > from + 0.0005 && edge < to - 0.0005))
      const across = columns.map(([a, b]) => [a / width, b / width])
      const down = rows.map((y) => [y / height, (y + 5) / height])
      for (const i of [0, 3, 4, 5]) assert.ok(has(shown, across[i], 'x', 'w'), `column ${i} is shown at ${room.width}`)
      for (const i of [0, 8, 9]) assert.ok(has(bands, down[i], 'y', 'ht'), `row ${i} is shown at ${room.width}`)
      assert.ok(![...across].some((word) => cut(shown, word, 'x', 'w')), 'no word is cut')
      assert.ok(!down.some((row) => cut(bands, row, 'y', 'ht')), 'no row is cut')
      assert.ok(!has(shown, across[2], 'x', 'w'), 'the description is folded away')
    }
  },
  async 'the pages of a document are one stack: the neighbours are fetched quietly and change nothing on screen'() {
    const s = open()
    const total = { document_id: 'auto', row_id: null, field: 'incurred_total', page: 2, pages: 2, image: PIXEL, box: [0.1, 0.5, 0.9, 0.52], cell_box: null, note: '', printed_text: '18,500.00' }
    s.api.update({ evidence: total })
    assert.equal(s.all('.sheet').length, 2)
    assert.equal(s.all('.sheet img').length, 1)
    assert.match(s.all('.sheet')[0].getAttribute('style'), /aspect-ratio/, 'a page still to come keeps its place')
    await new Promise((resolve) => setTimeout(resolve, 60))
    assert.deepEqual([s.sent.at(-1).type, s.sent.at(-1).page, s.sent.at(-1).row_id], ['evidence', 1, undefined])
    const said = s.one('.caption').textContent
    s.api.update({ evidence: { document_id: 'auto', row_id: null, field: null, page: 1, pages: 2, image: PIXEL + 'A', box: null, cell_box: null, note: 'Page 1', printed_text: null } })
    assert.equal(s.all('.sheet img').length, 2)
    assert.equal(s.one('.caption').textContent, said)
    assert.ok(s.all('.sheet')[1].querySelector('.row-mark'))
    assert.match(s.one('.pager').textContent, /Page 2 of 2/)
    const n = s.sent.length
    s.all('.pager .icon')[0].click()
    assert.match(s.one('.pager').textContent, /Page 1 of 2/)
    s.one('.sheet-scroll').dispatchEvent(new s.window.Event('scroll'))
    assert.match(s.one('.pager').textContent, /Page 1 of 2/, 'its own scrolling does not rename the page')
    await new Promise((resolve) => setTimeout(resolve, 60))
    assert.equal(s.sent.length, n, 'a page already here is not asked for again')
  },
  'the proof is said where the figure is checked, and the way back takes the place of the button when it agrees'() {
    const view = copy(VIEW)
    view.attention[0].proof = 'Paid 18,400.00 + reserve 0.00 \u2212 recovery 0.00 = 18,400.00. We read 68,400.00.'
    view.claims[2].paid = '18400.00'
    const s = open(view)
    assert.match(s.one('.tape-why').textContent, /Paid \+ reserve is 18,400.00/)
    const line = () => s.all('.tape-line').find((el) => el.textContent.includes('BA-1'))
    assert.ok(line().classList.contains('two'))
    s.button('Check the figure').click()
    s.api.update({ evidence: { document_id: 'auto', row_id: 'p1r8', field: 'incurred_total', page: 1, pages: 2, image: PIXEL, box: null, cell_box: null, note: '', printed_text: null } })
    assert.match(s.one('.caption').textContent, /^BA-1: paid 18,400.00 \+ reserve 0.00 \u2212 recovery 0.00 = 18,400.00. We read 68,400.00./)
    const after = corrected()
    after.years[0].cells.AUTO.incurred = '18500.00'
    s.api.update({ view: after })
    assert.ok(line().classList.contains('two'), 'the line keeps its height')
    assert.equal(s.one('.act').textContent, 'Back to the account')
    assert.match(s.one('.caption').textContent, /read as 68,400.00, corrected to 18,400.00/)
    s.one('.act').click()
    assert.match(s.one('.caption').textContent, /corrected to 18,400.00/, 'and still says so beside the account')
  },
  'open questions have one button, and notes have none'() {
    const view = copy(VIEW)
    view.attention.push({ id: 'x', kind: 'attachment', level: 'blocking', title: 'values.xlsx not reviewed', detail: '', attachment_id: 'a-wc' })
    view.notes = [{ text: 'Claim WC-1: nothing paid.', rule: 'R-09', document_ids: ['wc'], findings: [] }]
    const s = open(view)
    assert.deepEqual(s.all('.questions .btn').map((el) => el.textContent), ['Write the broker request (2)', 'Check the figure'])
    assert.ok(s.all('.questions .link').some((el) => el.textContent === 'Set aside'))
    assert.match(s.one('.noted').textContent, /WC-1: nothing paid. R-09/)
    assert.equal(s.one('.noted button'), null)
    s.button('Write the broker request').click()
    assert.ok(s.one('.message'))
  },
  'the footer splits off what the latest runs no longer list'() {
    const view = corrected()
    view.account_total = { totals_final: false, latest_runs_incurred: '57500.00', dropped_incurred: '12500.00' }
    assert.match(open(view).one('.latest').textContent, /^Latest runs 57,500.00 \+ 12,500.00 no longer listed$/)
    assert.equal(open().one('.latest'), null)
  },
  'a recovery and a movement stand on the second line of their claim'() {
    const view = copy(VIEW)
    Object.assign(view.claims[0], { paid: '1200.00', recovery: '200.00', development: '400.00', history: [{ valued_at: '2025-12-31', incurred: '600.00', document_id: 'wc' }, { valued_at: '2026-11-30', incurred: '1000.00', document_id: 'wc' }] })
    const s = open(view)
    s.button('Claims').click()
    const more = s.all('.claims .claim')[0].querySelector('.past')
    assert.match(more.textContent, /less 200.00 recovered, up 400.00 from 600.00 at Dec 31, 2025/)
    assert.equal(s.all('.claims thead th').length, 7)
    assert.match(s.all('.claims .group')[0].textContent, /less 200.00 recovered/)
  },
  'a premium box is as wide as what is in it'() {
    const s = open()
    const box = s.one('.premium input')
    const wide = () => Number(/--w:([\d.]+)em/.exec(box.getAttribute('style'))[1])
    assert.ok(wide() > 6.22, '"Add premium" is 6.22em in the bundled face')
    s.type(box, '1,254,000')
    assert.ok(wide() > 7 * 0.6 + 2 * 0.222 && wide() < 5.2)
  },
  'the request tab uses the names the view gives'() {
    const view = copy(VIEW)
    view.requests[0].ask_label = 'GL 2025\u201326 loss run'
    const s = open(view)
    s.button('Broker request').click()
    assert.equal(s.one('.ask-name').textContent, 'GL 2025\u201326 loss run')
  },
  'the sample letter stays while it is read, and its notes become what was found'() {
    const { window } = new JSDOM('<body><div id="r"></div></body>')
    const root = window.document.getElementById('r')
    const files = [{ name: 'a.pdf', note: 'Auto' }, { name: 'b.pdf', note: 'Comp' }]
    const api = mountIntake(root, { recent: [], sample_available: true, sample: { from: 'Dana', subject: 'Renewal', received: '2026-12-14', files } }, () => {})
    const letter = root.querySelector('.letter')
    const notes = () => [...root.querySelectorAll('.letter .what')].map((el) => el.textContent)
    ;[...root.querySelectorAll('button')].find((el) => el.textContent.includes('sample')).click()
    assert.deepEqual(notes(), ['Auto', 'Comp'])
    api.update({ busy: { message: 'Reading 2 files', files: [{ name: 'a.pdf', status: 'Read, 19 claims' }, { name: 'b.pdf', status: 'Reading' }] } })
    assert.deepEqual(notes(), ['19 claims', 'Reading'])
    assert.equal(root.querySelector('.letter'), letter, 'the same letter, not another one')
    assert.match(letter.textContent, /Renewal.*1 of 2 done/)
  },
  async 'intake sends files as base64, refuses what it cannot read, and says what it is reading'() {
    const { window } = new JSDOM('<body><div id="r"></div></body>')
    const root = window.document.getElementById('r')
    const sent = []
    const api = mountIntake(root, { recent: [], sample_available: true }, (event) => sent.push(event))
    assert.equal(root.querySelectorAll('.letter li').length, 7, 'the sample email shows what it holds')
    const drop = (files) => { const event = new window.Event('drop', { bubbles: true, cancelable: true }); event.dataTransfer = { files }; root.querySelector('.intake').dispatchEvent(event) }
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
