import { createAgent } from './agent.js'
import { createLibrary } from './library.js'
import { createOnline } from './online.js'
import { createProjects } from './projects.js'
import { $, connectPage, leavePage, request } from './shared.js'
import { speechPackets } from './stream.js'
import { createStudio } from './studio.js'
import { createTasks } from './tasks.js'

const app = { connected: false, managing: false, revision: 0, applyState }

const tabs = [
  ['agent', 'Agent 连接', 'plug'],
  ['studio', '语音室', 'chat'],
  ['music', '音乐室', 'presets'],
  ['library', '模型库', 'storage']
].map(([id, title, icon]) => ({ id, title, icon, hidden: id === 'music', nodes: [$(`#${id}View`)] }))
const terminal = window.DSSNexus.mount({
  title: '声音制作',
  themeKey: 'dss-voice-theme',
  tabs,
  toolbar: [$('#voiceTools'), $('#taskZone'), $('#offline'), $('#agentError')],
  extras: [...document.querySelectorAll('body > dialog')],
  onSelect(id) {
    if (location.hash !== `#${id}`) location.hash = id
  }
})
function showView() {
  const active = tabs.find((tab) => !tab.hidden && `#${tab.id}` === location.hash) || tabs[0]
  for (const tab of tabs) tab.nodes[0].hidden = tab !== active
  terminal.select(active.id)
  document.title = `${active.title} · 声音制作`
}
addEventListener('hashchange', showView)
showView()

$('#helpBtn').onclick = () => $('#helpDialog').showModal()
document.querySelectorAll('dialog .close').forEach((btn) => (btn.onclick = () => btn.closest('dialog').close()))

function applyState(next) {
  const changed = !app.state || app.state.active !== next.active
  const voicesChanged =
    JSON.stringify(next.online.voices) !== JSON.stringify(app.state?.online.voices) ||
    JSON.stringify(next.moss?.voices) !== JSON.stringify(app.state?.moss?.voices)
  app.library.onState(next, changed)
  app.studio.restoreOnline(next)
  app.agent.onState(next, changed || voicesChanged)
  app.state = next
  app.agent.render()
  if (changed || (voicesChanged && app.catalog[next.active]?.online)) app.studio.showTrack()
  app.library.render()
  app.studio.update()
}

function meter(id, percent, detail) {
  const row = $(id),
    bar = row.querySelector('progress')
  bar.hidden = !Number.isFinite(percent)
  if (!bar.hidden) bar.value = percent
  row.querySelector('strong').textContent = bar.hidden ? '—' : `${percent.toFixed(1)}%`
  row.querySelector('span').textContent = detail
}

const gib = (bytes) => (bytes / 2 ** 30).toFixed(2)
function memory(id, data) {
  if (!data) return meter(id, null, '不可用')
  meter(id, (100 * data.used) / data.total, `${gib(data.used)} / ${gib(data.total)} GiB`)
}

function setOnline(online) {
  if (app.connected === online) return
  app.connected = online
  $('#online').textContent = online ? '本机服务在线' : '本机服务中断'
  $('#online').classList.toggle('ok', online)
  if (app.state) {
    app.cloud.render()
    app.agent.render()
    app.studio.update()
  }
}

async function monitor() {
  if (!document.hidden) {
    try {
      const current = app.revision
      const response = await request('/api/resources', { signal: AbortSignal.timeout(5000) })
      if (!response.ok) throw new Error()
      const { cpu, threads, ram, gpu, service, state: next } = await response.json()
      setOnline(true)
      if (app.catalog && !app.managing && current === app.revision) {
        if (JSON.stringify(next) !== JSON.stringify(app.state)) applyState(next)
      }
      meter('#cpu', cpu, `${threads} 个逻辑处理器`)
      memory('#ram', ram)
      meter('#gpu', gpu?.usage, gpu ? gpu.name.replace(/^NVIDIA GeForce | GPU$/g, '') : '不可用')
      memory('#vram', gpu)
      $('#serviceCpu').textContent = `CPU ${service.cpu.toFixed(1)}%`
      const size = service.ram < 2 ** 30 ? `${Math.round(service.ram / 2 ** 20)} MiB` : `${gib(service.ram)} GiB`
      $('#serviceRam').textContent = `内存 ${size} (${((100 * service.ram) / ram.total).toFixed(1)}%)`
      $('#live').textContent = '实时更新'
      $('#live').className = 'ok'
    } catch {
      setOnline(false)
      for (const id of ['#cpu', '#ram', '#gpu', '#vram']) meter(id, null, '—')
      $('#serviceCpu').textContent = 'CPU —'
      $('#serviceRam').textContent = '内存 —'
      $('#live').textContent = '读取失败，正在重试'
      $('#live').className = ''
    }
  }
  setTimeout(monitor, 500)
}

async function init() {
  if (!app.tasks) {
    app.studio = createStudio(app)
    app.agent = createAgent(app)
    app.library = createLibrary(app)
    app.tasks = await createTasks(app)
  }
  $('#offline').hidden = true
  app.studio.update()
  try {
    const response = await request('/api/models')
    if (!response.ok) throw new Error()
    const data = await response.json()
    app.catalog = data.catalog
    $('#musicVolume').hidden = !data.catalog.yue2
    app.runtime = data.runtime
    app.cloud = createOnline(app, data.doubleUnits)
    if (data.catalog.yue2) {
      const { createMusic } = await import('./music.js')
      app.music = createMusic(app)
      terminal.show('music')
      $('#musicModels').hidden = false
      showView()
    }
    app.agent.configure(data.mcp, data.mcpName, data.autoRule)
    if (!window.AudioContext || !window.TextDecoderStream || !crypto.randomUUID) {
      $('#stream').checked = false
      $('#stream').disabled = true
      $('#liveOption').hidden = true
    }
    const example = await request('/api/example')
    if (!example.ok) throw new Error()
    app.studio.load(await example.json())
    app.projects = createProjects(app)
    app.library.load()
    setOnline(true)
    applyState(data.state)
    $('#volumeOpen').disabled = false
    monitor()
  } catch {
    $('#online').textContent = $('#mcpStatus').textContent = '未连接'
    $('#agentConfig').textContent = '暂时无法获取配置，请启动本机语音服务后刷新。'
    $('#offline').hidden = false
    $('#live').textContent = '未连接'
  }
  app.studio.update()
}

let leaving = false,
  attached = false
addEventListener('pagehide', () => {
  leaving = true
  if (attached) leavePage().catch(() => {})
})
addEventListener('pageshow', (event) => {
  if (event.persisted) location.reload()
})

async function openStudio() {
  const reload = performance.getEntriesByType('navigation')[0]?.type === 'reload'
  // Rotate a copied tab's identity before any network wait. Only a reload keeps it.
  const recovery = (reload && sessionStorage.getItem('studioPage')) || crypto.randomUUID().replaceAll('-', '')
  sessionStorage.setItem('studioPage', recovery)
  let retryUntil = performance.now() + 2000
  while (!leaving) {
    try {
      const response = await connectPage(recovery)
      if (response.status === 409 && ((!reload && !app.tasks) || performance.now() >= retryUntil)) {
        sessionStorage.removeItem('studioPage')
        if (app.tasks) return location.reload()
        removeEventListener('hashchange', showView)
        const message = $('#offline')
        message.textContent = await response.text()
        message.hidden = false
        // 单页锁冲突时保留终端外壳，不再展示无权操作的业务控件。
        $('.dss-nexus-module').hidden = true
        $('#taskZone').hidden = true
        $('#online').textContent = '页面已占用'
        return
      }
      if (response.ok) {
        attached = true
        if (!app.state) await init()
        setOnline(true)
        for await (const packet of speechPackets(response)) app.tasks?.receive(packet)
      }
    } catch {
      setOnline(false)
    }
    if (attached) {
      attached = false
      app.tasks?.detach()
      retryUntil = performance.now() + 10000
    }
    if (performance.now() >= retryUntil) {
      $('#offline').hidden = false
      return
    }
    await new Promise((resolve) => setTimeout(resolve, 150))
  }
}
openStudio()
