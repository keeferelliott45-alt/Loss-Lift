// Joins the screen to the local server (ui/server.py). It carries events one
// way and answers the other, in order, and decides nothing about an account.
//
// One event is on its way at a time. The answer to a change always reaches the
// screen before the next change is sent, so an older view never lands on top
// of a newer one.

import { mount, mountIntake } from './workspace.js'

const CHANGES = new Set(['edit', 'undo_edit', 'premium', 'settings', 'aside'])
const POLL = 200 // while files are being read
const RETRY = 1500 // while the server is away
const SAID = 'losslift-said' // carries one sentence over a reload

const meta = (name) => document.querySelector(`meta[name="losslift-${name}"]`)?.content || ''

function start(root) {
  const token = meta('token')
  const limit = Number(meta('limit')) || Infinity
  let screen = null // what is drawn: 'account', or 'intake' for the door and the reading
  let account = null
  let api = null
  let line = Promise.resolve()
  let polling = 0
  let away = false

  async function ask(event) {
    const body = JSON.stringify(account ? { ...event, account } : event)
    if (body.length > limit) return { refused: 'Those files are too large to open together. Open fewer at once.' }
    const reply = await fetch('/event', { method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json', 'X-LossLift-Token': token }, body })
    if (reply.status === 403) return { restarted: true }
    const answer = await reply.json()
    return reply.ok ? answer : { refused: answer.message || 'That could not be done.' }
  }

  /** Every event waits its turn. */
  function send(event) {
    line = line.then(() => exchange(event)).catch((error) => {
      console.error(error) // a fault of the screen's own: say so, and keep the line moving
      show(event, 'Something on this page went wrong. Reload it to go on; the submission stays open.')
    })
  }

  async function exchange(event) {
    let answer
    try { answer = await ask(event) } catch { return lost(event) }
    if (answer.restarted) return restarted()
    away = false
    if (answer.refused) return show(event, answer.refused)
    apply(answer, event)
  }

  function show(event, message) {
    if (!api) { root.textContent = message; return }
    // The door does not match errors to events; the account does, by nonce.
    api.update(screen === 'account' ? { error: { nonce: event.nonce ?? null, message } } : { busy: null, error: { message } })
  }

  function apply(answer, event = {}) {
    const next = answer.screen === 'account' ? 'account' : 'intake'
    if (next !== screen || (next === 'account' && answer.account !== account)) {
      if (next === 'account' && !answer.view) return send({ type: 'hello' })
      if (api) api.destroy()
      screen = next
      account = answer.account
      const said = remembered()
      if (said && !answer.error) answer.error = { nonce: null, message: said }
      api = next === 'account' ? mount(root, answer, send) : mountIntake(root, answer, send)
      if (next === 'account' && answer.error) api.update({ error: answer.error }) // opening asks for a page, which clears it
    } else {
      api.update(answer)
      // An answer that changes nothing is still an answer: stop waiting for it.
      if (answer.view && CHANGES.has(event.type)) api.update({ view: answer.view })
    }
    clearTimeout(polling)
    if (answer.screen === 'reading') polling = setTimeout(() => send({ type: 'progress' }), POLL)
  }

  /** The server does not answer: say so once, and look for it until it is back. */
  function lost(event) {
    if (!away) show(event, 'LossLift has stopped. Start it again with \u201cpython -m ui\u201d; this page finds it by itself.')
    away = true
    clearTimeout(polling)
    polling = setTimeout(() => send({ type: 'hello' }), RETRY)
  }

  /** Another run answers now. What was open lived in the old one\u2019s memory. */
  function restarted() {
    clearTimeout(polling)
    try { if (screen === 'account' || away) sessionStorage.setItem(SAID, 'LossLift was started again. It keeps nothing between runs, so open the submission again.') } catch { /* the reload is enough */ }
    location.reload()
  }
  function remembered() {
    try {
      const said = sessionStorage.getItem(SAID)
      sessionStorage.removeItem(SAID)
      return said
    } catch { return null }
  }

  // A file let go beside the place for it would make the browser leave the page.
  for (const type of ['dragover', 'drop']) window.addEventListener(type, (event) => event.preventDefault())
  send({ type: 'hello' })
}

const root = document.getElementById('losslift')
if (root) start(root)
