// SPDX-License-Identifier: GPL-3.0-or-later
import { h, fill, icon, phone, go, home, back, screen, sheet, confirm, toast, show, ib, button, card, head, row, toggle, chip, field, input, search, stepper, picker, progress, size, empty } from './kit/kit.js'

let pcs = { now: null, all: [] }
const STATE = { running: 'Running', starting: 'Starting', stopping: 'Stopping', stopped: 'Off', crashed: 'Stopped because of a problem' }
const on = s => ['running', 'starting', 'stopping'].includes(s)
const count = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`

class Away extends Error { }
/** Asks the computer; long work gets a sheet that shows how it's going. */
async function pc(what, args, title) {
  const r = await phone.call('pc', { do: what, ...args })
  if (r.away) throw new Away(r.gone ? 'gone' : 'away')
  if (!r.work) return r.ok
  const text = h('div', 'Starting…'), s = sheet(title || 'Working', text, progress(null), h('div.dim', 'It goes on when you close this.'))
  let shown = true
  s.done.then(() => { shown = false })
  phone.awake(true)
  try {
    for (;;) {
      await new Promise(r => setTimeout(r, 700))
      const w = await pc('work', { work: r.work })
      if (w.text) text.textContent = w.text
      if (w.done) {
        if (w.problem) throw Object.assign(new Error(w.problem), { plain: true })
        return w.result
      }
    }
  } catch (e) { if (e.plain) { s.close(); await confirm('That didn’t work', e.message, 'OK', { no: null }); return undefined } throw e } finally { phone.awake(false); shown && s.close() }
}
const quiet = e => { if (!(e instanceof Away)) throw e; toast(`${pcName()} doesn’t answer.`) }
const act = (...a) => pc(...a).catch(quiet)
const pcName = () => (pcs.all.find(p => p.id === pcs.now) || { name: 'The computer' }).name

/** Keeps a screen fresh every `every` ms while it's the one on top. */
function live(s, every, f) {
  let gone = false, going = false
  const turn = async () => {
    if (gone || going || document.hidden || s.classList.contains('under')) return
    going = true
    try { await f(); s.classList.remove('away') } catch (e) { if (!(e instanceof Away)) { gone = true; throw e } s.classList.add('away'); s.sleeping && s.sleeping(e.message) } finally { going = false }
  }
  const t = setInterval(turn, every)
  const left = s.left, returned = s.returned
  s.left = () => { gone = true; clearInterval(t); left && left() }
  s.returned = () => { returned && returned(); turn() }
  setTimeout(turn, 0)
  s.now = turn
  return s
}

// ---- connecting --------------------------------------------------------------------------------

function connect(first) {
  const list = h('div.gap')
  const s = screen({ title: first ? 'MC OS Server' : 'Connect a computer', big: first },
    h('div.card.pad.gap', h('div.title', 'Your computer’s servers, on your phone'),
      h('ol', h('li', 'On the computer, open MC OS Server.'), h('li', 'Press ☰, then ', h('b', 'Use from your phone'), ' and ', h('b', 'Connect a phone'), '.'), h('li', 'Tap your computer here and type the code.'))),
    list, button('It’s not in the list', other, { kind: 'plain wide' }))
  let known = ''
  const draw = found => {
    const now = JSON.stringify(found)
    if (now === known) return
    known = now
    fill(list, found.length ? card(found.map(f => row({ icon: 'dns', name: f.name, about: f.known ? 'Connected' : f.host, onclick: () => code(f.host, f.port, f.name) })))
      : h('div.card.pad.gap', h('div', 'Looking for computers on your Wi-Fi…'), progress(null)))
  }
  draw([])
  live(s, 3000, async () => draw(await phone.call('look')))
  first ? home(s) : go(s)
}
function other() {
  const where = input('', () => 0, { placeholder: '192.168.1.20', autocapitalize: 'none', autocomplete: 'off', spellcheck: false })
  const s = sheet('Type its address', h('div.dim', 'It’s the address in “How to join” on the server’s page on the computer, without the part after the colon.'), field('Address', where),
    button('Next', () => { const v = where.value.trim(); if (!v) return toast('Type the address first.'); s.close(); code(v) }, { kind: 'wide' }))
}
function code(host, port, name) {
  const given = input('', () => 0, { placeholder: 'ABCD-2345', autocapitalize: 'characters', autocomplete: 'off', spellcheck: false, class: 'code', maxLength: 9, onkeydown: e => { if (e.key === 'Enter') join() } })
  const join = async () => {
    const b = s.in.querySelector('.button')
    b.disabled = true
    try { pcs = await phone.call('pair', { host, code: given.value, ...port && { port } }) } catch (e) { b.disabled = false; return show(e) }
    s.close(); servers(); toast(`Connected to ${pcName()}`)
  }
  const s = sheet(name ? `The code ${name} shows` : 'The code the computer shows', given, button('Connect', join, { kind: 'wide' }))
  setTimeout(() => given.focus(), 250)
}
function computers() {
  const s = sheet('Computers', card(pcs.all.map(p => h('div.row.item', h('button.play', { onclick: async () => { s.close(); pcs = await phone.call('choose', { id: p.id }); servers() } },
    h('span.badge', icon('dns')), h('div.mid', h('div.name', p.name), p.id === pcs.now && h('div.dim', 'Shown now'))),
  ib('close', 'Disconnect', async () => { s.close(); if (!await confirm(`Disconnect ${p.name}?`, 'Its servers keep running. You need a new code to come back.', 'Disconnect')) return; pcs = await phone.call('forget', { id: p.id }); begin() })))),
  button('Connect another', () => { s.close(); connect() }, { kind: 'plain wide', icon: 'add' }))
}
const begin = () => pcs.now ? servers() : connect(true)

// ---- the servers ---------------------------------------------------------------------------------

const dot = s => h('span.dot', { class: s })
const asleep = (box, again) => why => {
  fill(box, empty('dns', why === 'gone' ? `${pcName()} forgot this phone` : `${pcName()} doesn’t answer`,
    why === 'gone' ? 'It was removed there. Connect it again with a new code.' : 'Is it on, and is this phone on the same Wi-Fi? This goes on by itself as soon as it answers.',
    why === 'gone' ? button('Connect again', () => connect(), { icon: 'link' }) : button('Try again', again, { kind: 'tonal', icon: 'refresh' })))
}
function servers() {
  const list = h('div.gap', progress(null))
  let known = ''
  const s = screen({ title: 'Servers', big: true, actions: ib('dns', 'Computers', computers) }, list, h('div.float', button('New server', create, { icon: 'add' })))
  s.sleeping = why => { if (known !== why) { known = why; asleep(list, () => s.now())(why) } }
  live(s, 2500, async () => {
    const v = await pc('home'), now = JSON.stringify(v.servers)
    if (now === known) return
    known = now
    s.heading.textContent = 'Servers'
    fill(list, h('div.dim.side', `On ${v.pc}`), v.servers.length ? v.servers.map(x => h('div.card.server', h('button.play', { onclick: () => server(x) }, h('div.mid', h('div.title', x.name), h('div.dim', `${x.kind} · Minecraft ${x.mc}`), h('div.state', dot(x.state), STATE[x.state]))),
      on(x.state) ? ib('stop', 'Stop', () => stop(x).then(s.now)) : ib('play_arrow', 'Start', () => act('start', { id: x.id }, 'Starting').then(s.now))))
      : empty('dns', 'No servers yet', 'Press New server. It takes about a minute, and friends can join it.'))
  })
  home(s)
}
async function stop(x) {
  if (await confirm(`Stop ${x.name}?`, 'The world is saved. Players on it are disconnected.', 'Stop')) return act('stop', { id: x.id })
}

function server(x) {
  const id = x.id, box = h('div.gap', progress(null))
  let known = '', bars = null
  const s = screen({ title: x.name, actions: ib('settings', 'Settings', () => settings(id, s)) }, box)
  s.sleeping = why => { if (known !== why) { known = why; asleep(box, () => s.now())(why) } }
  live(s, 2000, async () => {
    const v = await pc('server', { id })
    s.heading.textContent = v.name
    const now = JSON.stringify([v.name, v.state, v.lan, v.internet, v.sharing, v.linked, v.addons, v.backups, v.online, v.hint, v.most])
    if (now !== known) {
      known = now
      const cpu = progress(0), mem = progress(0), cpuText = h('span'), memText = h('span')
      bars = { cpu, mem, cpuText, memText }
      fill(box,
        h('div.card.pad.gap', h('div.state.big', dot(v.state), STATE[v.state]), h('div.dim', `${v.kind} · Minecraft ${v.mc}`),
          on(v.state) ? h('div.buttons', button('Stop', () => stop(v).then(s.now), { kind: 'tonal', icon: 'stop', disabled: v.state === 'stopping' }), v.state === 'running' && button('Restart', async () => { if (await confirm('Restart?', 'Players on it are disconnected for a moment.', 'Restart')) { await act('restart', { id }); s.now() } }, { kind: 'tonal', icon: 'restart_alt' }))
            : button('Start', () => act('start', { id }, 'Starting').then(s.now), { kind: 'wide', icon: 'play_arrow' })),
        v.state === 'crashed' && h('div.card.pad.gap.bad', h('div.title', 'What to do'), h('div', v.hint || 'Look at the last lines below. Often it’s a mod that doesn’t fit this Minecraft version, or not enough memory.'), h('details', h('summary', 'The last lines'), h('div.mono.copyable', v.log))),
        h('div.card.pad.gap', h('div.title', 'How to join'),
          v.internet && address('Friends anywhere', v.internet, !v.sharing && 'Sharing is off'),
          address('On your Wi-Fi', v.lan),
          !v.internet && h('div.dim', v.linked ? 'Turn on sharing in the settings, so friends can join over the internet.' : 'For friends over the internet, open Play with friends on the computer once.')),
        v.state === 'running' && h('div.card.pad.gap', h('div.meter', h('span', 'Processor'), cpuText), cpu, h('div.meter', h('span', 'Memory'), memText), mem),
        card(row({ icon: 'group', name: 'Players', about: v.online ? v.online.length ? `${v.online.length} of ${v.most} online: ${v.online.join(', ')}` : 'Nobody is online' : 'Who may join, admins, bans', onclick: () => people(id, v.name) }),
          row({ icon: 'terminal', name: 'Console', about: 'What the server says, and commands', onclick: () => talk(id) }),
          v.addons && row({ icon: 'extension', name: v.addons === 'mods' ? 'Mods' : 'Plugins', about: 'Add, update and remove', onclick: () => addons(id, v.addons) }),
          row({ icon: 'archive', name: 'Backups', about: v.backups ? count(v.backups, 'backup') : 'None yet', onclick: () => backups(id) })))
    }
    if (v.state === 'running') {
      bars.cpu.set((v.cpu || 0) / 100); bars.cpuText.textContent = v.cpu == null ? '' : v.cpu + '%'
      bars.mem.set((v.memory || 0) / v.limit); bars.memText.textContent = v.memory ? `${(v.memory / 1024).toFixed(1)} of ${(v.limit / 1024).toFixed(0)} GB` : ''
    }
  })
  go(s)
}
const address = (name, text, note) => h('div.address', h('div.mid', h('div.dim', note ? `${name} · ${note}` : name), h('b.copyable', text)), ib('content_copy', 'Copy', () => phone.copy(text, 'Copied. In Minecraft: Multiplayer, Add Server.')), ib('share', 'Send', () => phone.share(text)))

// ---- players ---------------------------------------------------------------------------------------

function people(id, name) {
  const box = h('div.gap', progress(null))
  let known = '', v
  const s = screen({ title: 'Players' }, box)
  const set = (name, which, on) => act('person', { id, name, which, on }).then(r => { r && toast(r); return s.now() })
  const ask = (title, which) => {
    const who = input('', () => 0, { placeholder: 'Minecraft name', autocapitalize: 'none', autocomplete: 'off', spellcheck: false, maxLength: 16 })
    const w = sheet(title, who, button('Add', () => { const n = who.value.trim(); if (!n) return toast('Type a Minecraft name.'); w.close(); return set(n, which, true) }, { kind: 'wide', icon: 'add' }))
    setTimeout(() => who.focus(), 250)
  }
  const list = (names, which, none) => names.length ? card(names.map(n => row({ icon: which === 'bans' ? 'cancel' : which === 'ops' ? 'verified' : 'person', name: n, end: ib('close', 'Remove', () => set(n, which, false)) }))) : h('div.dim.side', none)
  live(s, 4000, async () => {
    v = await pc('people', { id })
    const now = JSON.stringify(v)
    if (now === known) return
    known = now
    fill(box,
      v.online && [head('Online now'), v.online.length ? card(v.online.map(n => row({ icon: 'person', name: n, about: v.ops.includes(n) && 'Admin', onclick: () => {
        const line = (i, text, f) => row({ icon: i, name: text, end: null, onclick: () => { w.close(); return f() } })
        const w = sheet(n, card(!v.ops.includes(n) && line('verified', 'Make admin', () => set(n, 'ops', true)), line('logout', 'Kick', () => set(n, 'kick', true)),
          line('cancel', 'Ban', async () => { if (await confirm(`Ban ${n}?`, 'They can’t come back until you take the ban off.', 'Ban', { danger: true })) return set(n, 'bans', true) })))
      } }))) : h('div.dim.side', 'Nobody right now.')],
      card(toggle('Only people I allow', v.only, async on => { await act('only', { id, on }); if (on && !v.whitelist.length) await confirm('Now add players', 'Add yourself and your friends below, or nobody can join.', 'OK', { no: null }); s.now() }, 'Good when your address is on the internet.')),
      h('div.heading', head('Allowed'), button('Add', () => ask('Who may play?', 'whitelist'), { kind: 'plain small', icon: 'add' })), list(v.whitelist, 'whitelist', v.only ? 'Nobody yet, so nobody can join.' : 'Everyone can join.'),
      h('div.heading', head('Admins'), button('Add', () => ask('Who should be an admin?', 'ops'), { kind: 'plain small', icon: 'add' })), list(v.ops, 'ops', 'Admins can use commands in the game.'),
      h('div.heading', head('Banned'), button('Add', () => ask('Who should be banned?', 'bans'), { kind: 'plain small', icon: 'add' })), list(v.bans, 'bans', 'Nobody.'))
  })
  go(s)
}

// ---- console -----------------------------------------------------------------------------------------

function talk(id) {
  const out = h('div.log.mono.copyable'), pad = h('div.scroll', out)
  let file = null, at = 0
  const say = (text, kind) => { const end = pad.scrollHeight - pad.scrollTop - pad.clientHeight < 60; out.append(kind ? h('span', { class: kind }, text) : text); while (out.childNodes.length > 1500) out.firstChild.remove(); if (end) pad.scrollTop = pad.scrollHeight }
  const send = async text => {
    text = text.trim().replace(/^\//, '')
    if (!text) return
    say(`> ${text}\n`, 'mine')
    try { const r = await pc('command', { id, text }); r && say(r + '\n', 'answer') } catch (e) { if (e instanceof Away) return quiet(e); say(`${e.message}\n`, 'wrong') }
    s.now()
  }
  const line = input('', () => 0, { placeholder: 'Type a command, like say Hello', autocapitalize: 'none', autocomplete: 'off', spellcheck: false, enterKeyHint: 'send', onkeydown: e => { if (e.key === 'Enter') { const t = line.value; line.value = ''; send(t) } } })
  const s = screen({ title: 'Console', flush: true, foot: [h('div.chips.quick', [['Save the world', 'save-all'], ['Make it day', 'time set day'], ['Clear weather', 'weather clear']].map(([n, c]) => chip(n, false, () => send(c)))),
    h('div.sendline', line, ib('send', 'Send', () => { const t = line.value; line.value = ''; send(t) }))] }, pad)
  live(s, 1200, async () => {
    const v = await pc('log', { id, file, at })
    if (v.fresh) out.textContent = ''
    if (v.fresh && !v.text) say('Nothing yet. Start the server first.', 'answer')
    file = v.file; at = v.at
    if (v.text) say(v.text)
  })
  go(s)
}

// ---- mods and plugins ----------------------------------------------------------------------------------

function addons(id, word) {
  const box = h('div.gap', progress(null)), one = word.slice(0, -1)
  const load = async () => {
    const have = await pc('addons', { id })
    fill(box, have.length ? [card(have.map(a => row({ icon: 'extension', name: a.name, about: [a.version, a.ours && 'MC OS mod'].filter(Boolean).join(' · ') || 'Added by hand', end: ib('delete', 'Remove', async () => {
      if (await confirm(`Remove ${a.name}?`, 'It’s gone after the server restarts.', 'Remove')) { await act('remove_addon', { id, addon: a.id }); load().catch(quiet) }
    }) }))), button('Update all', async () => { const r = await act('update_addons', { id }, 'Looking for updates'); if (r) toast(r.length ? `Updated: ${r.join(', ')}. Restart the server to use them.` : 'Everything is up to date.'); load().catch(quiet) }, { kind: 'tonal wide', icon: 'refresh' })]
      : empty('extension', `No ${word} yet`, `Press Add ${word} to look for some that fit this server.`))
  }
  go(screen({ title: word === 'mods' ? 'Mods' : 'Plugins', returned: () => load().catch(quiet) }, box, h('div.float', button(`Add ${word}`, () => find(id, one, word), { icon: 'add' }))))
  load().catch(quiet)
}
function find(id, one, word) {
  const box = h('div.gap')
  let turn = 0, wait
  const look = async text => {
    const me = ++turn
    fill(box, progress(null))
    let found
    try { found = await pc('find_addons', { id, text }) } catch (e) { if (me !== turn) return; if (e instanceof Away) return quiet(e); return fill(box, empty('extension', 'Couldn’t look', e.message)) }
    if (me !== turn) return
    fill(box, found.length ? card(found.map(a => row({ image: a.icon, icon: 'extension', name: a.name, about: a.about, end: icon('download'), onclick: async () => {
      if (!await confirm(`Add ${a.name}?`, a.ours || one === 'plugin' ? 'It works after the server restarts.' : 'It works after the server restarts. If players need it too, they add it to their game.', 'Add')) return
      const r = await act('add_addon', { id, addon: a.id, name: a.name }, `Adding ${a.name}`)
      if (r) { toast(r.length ? `Added: ${r.join(', ')}` : 'You already have it.'); back() }
    } }))) : empty('search', 'Nothing found', `There’s no such ${one} for this server’s Minecraft version.`))
  }
  go(screen({ title: `Add ${word}` }, search('Search Modrinth and MC OS', v => { clearTimeout(wait); wait = setTimeout(() => look(v), 450) }), box))
  look('')
}

// ---- backups -------------------------------------------------------------------------------------------

function backups(id) {
  const box = h('div.gap', progress(null))
  const when = t => new Date(t * 1000).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
  const load = async () => {
    const v = await pc('backups', { id })
    fill(box, button('Back up now', async () => { if (await act('back_up', { id }, 'Making a backup') !== undefined) toast('Backup made.'); load().catch(quiet) }, { kind: 'wide', icon: 'archive' }),
      h('div.card.pad', field('By itself', picker('Back up', v.choices, v.every, how => act('every', { id, how }), { search: false }))),
      v.list.length ? card(v.list.map(b => row({ icon: 'archive', name: when(b.at), about: `${b.kind} · ${size(b.size)}`, onclick: () => {
        const w = sheet(when(b.at), card(row({ icon: 'undo', name: 'Bring this back', about: 'The world as it is now is backed up first.', end: null, onclick: async () => {
          w.close()
          if ((await pc('server', { id })).state === 'running') return confirm('Stop the server first', 'Then the world can be brought back.', 'OK', { no: null })
          if (await confirm('Bring it back?', `The world goes back to how it was on ${when(b.at)}.`, 'Bring back') && await act('restore', { id, file: b.file }, 'Bringing it back') !== undefined) toast('The world is back.')
          load().catch(quiet)
        } }), row({ icon: 'delete', name: 'Delete', end: null, onclick: async () => { w.close(); if (await confirm('Delete this backup?', when(b.at), 'Delete', { danger: true })) { await act('remove_backup', { id, file: b.file }); load().catch(quiet) } } })))
      } }))) : h('div.dim.side', 'No backups yet.'))
  }
  go(screen({ title: 'Backups' }, box))
  load().catch(quiet)
}

// ---- settings and new ------------------------------------------------------------------------------------

const MODES = [['survival', 'Survival'], ['creative', 'Creative'], ['adventure', 'Adventure'], ['spectator', 'Spectator']]
const HARD = [['peaceful', 'Peaceful'], ['easy', 'Easy'], ['normal', 'Normal'], ['hard', 'Hard']]
async function settings(id, from) {
  let v
  try { v = await pc('settings', { id }) } catch (e) { return quiet(e) }
  const now = await pc('server', { id }), new_ = {}
  const set = k => x => { new_[k] = x }
  const save = button('Save', async () => {
    if (await act('set', { id, ...new_ }) === undefined && !Object.keys(new_).length) return back()
    back()
    if (now.state === 'running' && await confirm('Restart now?', 'The server uses the changes after a restart. Players on it are disconnected for a moment.', 'Restart', { no: 'Later' })) await act('restart', { id })
    else toast('Saved')
    from.now()
  }, { kind: 'wide' })
  go(screen({ title: 'Settings', foot: save },
    h('div.card.pad.gap', field('Name', input(v.name, set('name'), { maxLength: 40 })), field('Message in the server list', input(v.motd, set('motd'))),
      field('Game mode', picker('Game mode', MODES, v.gamemode, set('gamemode'), { search: false })), field('Difficulty', picker('Difficulty', HARD, v.difficulty, set('difficulty'), { search: false })),
      field('Most players at once', stepper(v['max-players'], set('max-players'), { min: 1, max: 500 }))),
    card(toggle('Players can hurt each other', v.pvp, set('pvp')), toggle('Hardcore', v.hardcore, set('hardcore'), 'One life.'), toggle('Allow flying', v['allow-flight'], set('allow-flight'), 'Some mods need this.')),
    h('div.card.pad.gap', field('Memory in GB', stepper(v.memory, set('memory'), { min: 1, max: v.most_memory })), field('How far players see, in chunks', stepper(v['view-distance'], set('view-distance'), { min: 2, max: 32 }))),
    card(toggle('Start with the computer', v.autostart, set('autostart')),
      now.linked && toggle('Friends can join over the internet', now.sharing, on => act('share', { id, on }, 'Making its address'), 'For all servers on this computer.'))))
}

async function create() {
  let k
  try { k = await pc('kinds') } catch (e) { return quiet(e) }
  const want = { name: k.name, kind: 'vanilla', mc: null, gamemode: 'survival', difficulty: 'easy', hardcore: false, eula: false }
  const version = h('div'), kinds = h('div')
  const load = async () => {
    const kind = want.kind
    want.mc = null
    fill(version, progress(null))
    let list
    try { list = await pc('versions', { kind }) } catch (e) { if (e instanceof Away) return quiet(e); return fill(version, h('div.dim', e.message), button('Try again', load, { kind: 'tonal small' })) }
    if (kind !== want.kind) return
    want.mc = list[0]
    fill(version, picker('Minecraft version', list, list[0], v => { want.mc = v }))
  }
  const draw = () => fill(kinds, card(k.kinds.map(([id, name, about]) => h('button.row.kind', { class: id === want.kind ? 'on' : '', onclick: () => { want.kind = id; draw(); load() } }, h('div.mid', h('div.name', name), h('div.dim', about)), id === want.kind && icon('check_circle')))))
  draw(); load()
  go(screen({ title: 'New server', foot: button('Make server', async () => {
    if (!want.mc) return toast('Wait until the versions have loaded.')
    if (!want.eula) return toast('Accept the Minecraft EULA first.')
    const id = await act('create', want, 'Making your server')
    if (!id) return
    back(); server({ id, name: want.name })
    act('start', { id }, 'Starting')
  }, { kind: 'wide' }) },
  h('div.card.pad.gap', field('Name', input(want.name, v => { want.name = v }, { maxLength: 40 })), field('Minecraft version', version)),
  head('Kind'), kinds,
  h('div.card.pad.gap', field('Game mode', picker('Game mode', MODES.slice(0, 3), want.gamemode, v => { want.gamemode = v }, { search: false })), field('Difficulty', picker('Difficulty', HARD, want.difficulty, v => { want.difficulty = v }, { search: false }))),
  card(toggle('Hardcore', false, v => { want.hardcore = v }, 'One life.'), toggle('I accept the Minecraft EULA', false, v => { want.eula = v }, 'Mojang asks this of everyone who runs a server.')),
  button('Read the EULA', () => phone.open('https://aka.ms/MinecraftEULA'), { kind: 'plain wide', icon: 'open_in_new' })))
}

export const started = phone.call('start').then(v => { pcs = v; begin() })
