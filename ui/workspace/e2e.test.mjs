// The demo played end to end: the real server, the page it serves, the real reader.
// Run: node ui/workspace/e2e.test.mjs   (about 20 seconds; needs jsdom, no browser)
// PYTHON=... picks the interpreter. jsdom does not run module scripts, so the two
// files the page names are fetched from the server and run against its document.
import { createRequire } from 'node:module'
import { spawn } from 'node:child_process'
import { mkdtemp, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import assert from 'node:assert/strict'

let JSDOM
for (const from of [process.env.JSDOM_FROM, import.meta.url, '/home/claude/tools/']) {
  try { if (from) ({ JSDOM } = createRequire(from)('jsdom')); if (JSDOM) break } catch { /* try the next place */ }
}
if (!JSDOM) { console.log('skipped: jsdom is not installed'); process.exit(0) }

const REPO = fileURLToPath(new URL('../../', import.meta.url))
const work = await mkdtemp(join(tmpdir(), 'ui-e2e-'))
const times = {}
const running = new Set()

async function serve(port = 0) {
  const began = performance.now()
  const child = spawn(process.env.PYTHON || 'python3', ['-m', 'ui', '--no-browser', '--port', String(port)],
    { cwd: REPO, env: { ...process.env, TMPDIR: work, TEMP: work, TMP: work, GEMINI_API_KEY: '' } })
  running.add(child)
  const out = { said: '', wrong: '' }
  child.stderr.on('data', (text) => { out.wrong += text })
  const url = await new Promise((resolve, reject) => {
    child.stdout.on('data', (text) => { out.said += text; const found = /http:\/\/127\.0\.0\.1:\d+\//.exec(out.said); if (found) resolve(found[0]) })
    child.on('exit', () => reject(new Error(`the server did not start: ${out.wrong}`)))
  })
  times['server start'] ??= performance.now() - began
  const stop = () => new Promise((resolve) => { child.on('exit', () => { running.delete(child); resolve(out) }); child.kill('SIGINT') })
  return { url, stop }
}

async function until(test, what, limit = 40000) {
  const end = Date.now() + limit
  for (;;) {
    const found = await test()
    if (found) return found
    if (Date.now() > end) throw new Error(`waited too long for ${what}. On the page: ${document.body.textContent.slice(0, 900)}`)
    await new Promise((resolve) => setTimeout(resolve, 5))
  }
}
async function timed(name, act, test) {
  const began = performance.now()
  act()
  const found = await until(test, name)
  times[name] = performance.now() - began
  return found
}

let server = await serve()
const base = server.url
const dom = await JSDOM.fromURL(base, { pretendToBeVisual: true })
const { window } = dom
window.innerWidth = 1440
let reloads = 0
const events = []
const nodeFetch = globalThis.fetch
Object.assign(globalThis, {
  window, document: window.document, sessionStorage: window.sessionStorage, location: { reload: () => { reloads += 1 } },
  fetch: (path, options = {}) => {
    if (options.body) events.push(JSON.parse(options.body))
    return nodeFetch(new URL(path, base), { ...options, headers: { ...options.headers, Origin: base.slice(0, -1) } })
  },
})
const saved = []
window.URL.createObjectURL = (blob) => { saved.push(blob); return 'blob:x' }
window.URL.revokeObjectURL = () => {}
window.HTMLAnchorElement.prototype.click = function () { saved.at(-1).fileName = this.download }
const bytesOf = (blob) => new Promise((resolve) => { const reader = new window.FileReader(); reader.onload = () => resolve(Buffer.from(reader.result)); reader.readAsArrayBuffer(blob) })

const all = (query) => [...document.querySelectorAll(query)]
const one = (query) => document.querySelector(query)
const text = (query) => (one(query) ? one(query).textContent : '')
const button = (name, within = 'button') => all(within).find((el) => el.textContent.trim().startsWith(name))
const press = (el, key) => el.dispatchEvent(new window.KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
const type = (el, value) => { el.focus(); el.value = value; el.dispatchEvent(new window.Event('input', { bubbles: true })) }
const post = async (event) => (await fetch('/event', { method: 'POST', headers: { 'X-LossLift-Token': one('meta[name="losslift-token"]').content }, body: JSON.stringify(event) })).json()
const settled = () => !one('.wait') && !/Finding the row|Opening the page/.test(text('.caption'))
const staged = async () => (await readdir(work)).filter((name) => name.startsWith('losslift-') && !name.startsWith('losslift-sample-'))
async function figure(value) {
  button('Check the figure').click()
  await until(() => one('.ll').hasAttribute('data-big') && settled() && one('.sheet img'), 'the page of the figure')
  button('Correct this figure').click()
  type(one('.edit'), value)
  press(one('.edit'), 'Enter')
}

const steps = {
  async 'the page the server sends runs, and shows the door'() {
    const scripts = all('script')
    assert.deepEqual(scripts.map((el) => [el.type, el.getAttribute('src'), el.textContent]), [['module', '/static/host.js', '']])
    await writeFile(join(work, 'package.json'), '{"type":"module"}')
    for (const name of ['host.js', 'workspace.js']) {
      const reply = await nodeFetch(new URL(`/static/${name}`, base))
      assert.match(reply.headers.get('content-type'), /^text\/javascript/)
      await writeFile(join(work, name), await reply.text())
    }
    assert.equal((await nodeFetch(new URL(one('link[rel=stylesheet]').getAttribute('href'), base))).status, 200)
    await import(pathToFileURL(join(work, 'host.js')).href)
    await until(() => button('Open the sample submission'), 'the door')
    assert.match(text('h1'), /Open a submission/)
  },
  async 'the sample is read file by file, by name'() {
    const seen = new Set()
    const opened = await timed('sample load', () => button('Open the sample submission').click(), () => {
      for (const row of all('.letter li')) seen.add(row.textContent)
      return one('.history')
    })
    assert.ok(opened)
    const said = [...seen].join('\n')
    assert.match(said, /Reading/)
    assert.match(said, /\.pdf\d+ claims/)
    assert.match(said, /The same file again/)
    assert.match(said, /xlsx.*not read/)
    assert.match(text('.top .from'), /ynthetic/)
  },
  async 'the history says which run does not agree, and by how much'() {
    assert.match(text('.standing'), /Auto is 50,000\.00 over the carrier\u2019s own total/)
    assert.match(text('.verdict'), /over by50,000\.00/)
    await until(() => settled() && one('.sheet img'), 'the first page')
    assert.match(one('.sheet img').src, /^data:image\/(png|jpeg);base64,/)
    assert.match(one('.sheet img').getAttribute('style') || '', /aspect-ratio:16\d\d \/ /)
  },
  async 'typing 18400 makes the run agree, to the cent'() {
    await figure('18400')
    assert.match(events.findLast((event) => event.type === 'edit').value, /^18400\.00$/)
    await timed('edit', () => {}, () => /Agrees0\.00/.test(text('.verdict')) && settled())
    assert.match(text('.effect'), /Auto 2024/)
    assert.equal(all('.history .red').length, 0)
  },
  async 'undo puts back what was read, and it does not agree again'() {
    button('Undo', '.tape button').click()
    await until(() => /over by50,000\.00/.test(text('.verdict')) && settled(), 'the undo')
    // Twice over the same figure: its page has to come back each time.
    for (let i = 0; i < 2; i++) {
      await figure('18,400.00')
      await until(() => /Agrees/.test(text('.verdict')) && settled(), 'the second correction')
      button('Back to the account')?.click()
      one('.tape-line.on .fig').click()
      await until(settled, 'the page after the correction')
      if (one('.edit')) press(one('.edit'), 'Escape')
      if (!i) { button('Undo', '.tape button').click(); await until(() => /over by/.test(text('.verdict')) && settled(), 'the undo') }
    }
    button('Back to the account')?.click()
  },
  async 'a click on another figure shows its row on the page'() {
    button('Claims', '.tab').click()
    const amounts = all('.claims .claim').filter((el) => /QW/.test(el.textContent)).slice(0, 2).map((el) => [...el.querySelectorAll('.fig.num')].at(-1))
    await timed('evidence, page not seen', () => amounts[0].click(), () => settled() && one('.row-mark'))
    await timed('evidence, page kept', () => amounts[1].click(), () => settled() && one('.row-mark') && new RegExp(all('.claims .claim .fig.picked')[0].getAttribute('aria-label').split(',')[0]).test(text('.caption')))
    assert.match(text('.caption'), /the page prints/)
    button('Loss history', '.tab').click()
  },
  async 'a premium gives a loss ratio, and a bad one is refused in words'() {
    const field = all('.premium input').find((el) => el.getAttribute('aria-label').startsWith('Auto 2023'))
    const before = text('.expired')
    type(field, '100,000')
    press(field, 'Enter')
    await until(() => settled() && text('.expired') !== before, 'the premium')
    assert.equal(field.value, '100,000')
    const wrong = await post({ type: 'premium', nonce: 5, term_key: events.findLast((event) => event.type === 'premium').term_key, value: '1.2.3' })
    assert.match(wrong.error.message, /such as 48,500/)
  },
  async 'the file that is not a loss run is set aside'() {
    button('Documents', '.tab').click()
    all('.rest button').find((el) => el.textContent === 'Set aside').click()
    await until(() => button('Put back') && settled(), 'set aside')
    assert.match(text('.rest'), /Set aside\./)
  },
  async 'the broker request leaves out what is unticked and keeps what is written'() {
    button('Broker request', '.tab').click()
    const items = all('.ask input').length
    assert.ok(items > 1)
    const box = one('.ask input')
    box.checked = false
    box.dispatchEvent(new window.Event('change', { bubbles: true }))
    type(one('.message'), one('.message').value.replace(/^Hello/, 'Hi Dana'))
    assert.match(one('.message').value, /\n1\. /)
  },
  async 'every export downloads a file that is what it says'() {
    const written = one('.message').value
    for (const [name, kind, test] of [
      ['Excel workbook', 'xlsx', (data) => data.subarray(0, 4).equals(Buffer.from('PK\x03\x04')) && data.includes('xl/workbook.xml')],
      ['One-page summary', 'pdf', (data) => data.subarray(0, 5).equals(Buffer.from('%PDF-')) && data.subarray(-64).includes('%%EOF')],
      ['Loss history for application', 'xlsx', (data) => data.subarray(0, 4).equals(Buffer.from('PK\x03\x04')) && data.includes('xl/workbook.xml')],
      ['Broker request', 'txt', (data) => data.toString('utf8').startsWith('Subject: ') && data.toString('utf8').includes(written.trim())],
    ]) {
      const before = saved.length
      button('Export').click()
      await timed(`export ${name}`, () => button(name, '.menu-item').click(), () => saved.length > before)
      const file = saved.at(-1)
      assert.ok(file.fileName.endsWith(`.${kind}`), file.fileName)
      assert.ok(test(await bytesOf(file)), name)
      assert.match(text('.notice'), /^Saved /)
    }
    assert.equal(saved.length, 4)
  },
  async 'the full review says where it is done'() {
    const { view } = await post({ type: 'hello' })
    const answer = await post({ type: 'open_document', nonce: 1, document_id: view.documents[0].id })
    assert.match(answer.error.message, /streamlit run app\.py/)
  },
  async 'closing goes back to the door and deletes the staged files'() {
    assert.ok((await staged()).length > 0)
    one('.brand').click()
    await until(() => button('Open the sample submission'), 'the door')
    assert.deepEqual(await staged(), [])
  },
  async 'a loose file dropped on the door is an account too, and another tab can close it'() {
    const rows = 'Claim Number,Date of Loss,Status,Total Paid,Total Reserve,Total Incurred\nC-1,01/15/2022,Closed,100.00,0.00,100.00\nC-2,02/16/2022,Closed,50.00,0.00,50.00\n'
    const drop = new window.Event('drop', { bubbles: true, cancelable: true })
    drop.dataTransfer = { files: [{ name: 'run.csv', arrayBuffer: async () => new TextEncoder().encode(rows).buffer }] }
    one('.intake').dispatchEvent(drop)
    await until(() => button('Claims', '.tab') && settled(), 'the loose file')
    button('Claims', '.tab').click()
    assert.equal(all('.claims .claim').length, 2)
    await post({ type: 'close' })
    all('.claims .claim')[1].querySelector('.fig').click()
    await until(() => button('Open the sample submission'), 'the door')
    assert.match(text('.alert'), /no longer open/)
  },
  async 'a server that was stopped is said, looked for, and found again'() {
    const port = new URL(base).port
    const out = await server.stop()
    assert.match(out.said, /LossLift is closed\. Its copies of your files are deleted\./)
    assert.equal(out.wrong, '', 'nothing is logged')
    assert.deepEqual((await readdir(work)).filter((name) => name.startsWith('losslift-')), [], 'nothing is left behind')
    button('Open the sample submission').click()
    await until(() => /has stopped/.test(text('.alert')), 'the word that it stopped')
    assert.equal(reloads, 0)
    server = await serve(port)
    assert.equal(server.url, base)
    await until(() => reloads > 0, 'the page finding the new run', 10000)
    assert.match(window.sessionStorage.getItem('losslift-said'), /started again/)
  },
}

let failed = 0
for (const [name, run] of Object.entries(steps)) {
  try { await run(); console.log(`ok    ${name}`) } catch (error) {
    failed += 1
    console.log(`FAIL  ${name}\n      ${String(error.stack).split('\n').slice(0, 8).join('\n      ')}`)
    break // each step stands on the one before
  }
}
for (const child of running) child.kill('SIGINT')
await Promise.all([...running].map((child) => new Promise((resolve) => child.on('exit', resolve))))
await rm(work, { recursive: true, force: true })
console.log(Object.entries(times).map(([name, ms]) => `${name} ${Math.round(ms)} ms`).join(', '))
console.log(failed ? 'failed' : `${Object.keys(steps).length} passed`)
process.exit(failed ? 1 : 0)
