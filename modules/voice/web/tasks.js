import { $, request, sendSettings, voiceName, voice, agentVoice, fillVoices, voiceSlot, voiceSlotForId } from './shared.js'
import { LiveAudio, clock, draw, packetBytes, playbackOutput } from './stream.js'

const modes = { preview: '音色试听', clone: '在线克隆预览', song: '合成歌曲', speak: '仅播放', both: '播放并返回 WAV', message: '仅返回 WAV' }
const states = {
  queued: '排队中',
  generating: '生成中',
  waiting: '待播放',
  playing: '播放中',
  paused: '已暂停',
  stopping: '停止中',
  stopped: '已停止',
  failed: '失败',
  finished: '已完成'
}
const stages = {
  load: '载入模型',
  plan: '编曲',
  song: '生成人声',
  synthesize: '合成',
  decode: '解码',
  separate: '分离人声',
  reference: '朗读参考',
  sing: '角色演唱',
  mix: '混音'
}

async function createVolume(app) {
  const open = $('#volumeOpen'),
    panel = $('#volumePanel'),
    picker = $('#volumeVoice')
  const speech = $('#speechLevel'),
    role = $('#voiceLevel'),
    music = $('#musicLevel'),
    balance = $('#levelSpeech')
  const key = 'dss.voice.volume'
  let context, output, active, paused, saved
  try {
    context = new AudioContext({ latencyHint: 'interactive' })
    output = await playbackOutput(context)
  } catch {
    if (context) {
      output = context.createGain()
      output.connect(context.destination)
    }
    for (const slider of [speech, role, music]) slider.max = 100
    balance.disabled = true
    panel.querySelector('p').textContent = '浏览器不支持音频处理，暂时只能调低播放音量。文件不受影响。'
  }
  try {
    saved = JSON.parse(localStorage.getItem(key))
  } catch {
    /* Use defaults. */
  }
  const levels = new Map(Object.entries(saved?.roles || {}))
  const percent = (value) => (Number.isFinite(value) ? Math.max(0, Math.min(value, +speech.max)) : 100)
  speech.value = percent(saved?.speech)
  music.value = percent(saved?.music)
  balance.checked = !balance.disabled && saved?.balance !== false

  function apply(start = false) {
    const song = active?.song
    const volume = song ? music.value / 100 : (speech.value * percent(levels.get(active?.id))) / 10000
    if (active) {
      const resume = active.audio && paused === active.audio.src && active.audio.currentTime > 0
      if (output?.port) output.port.postMessage({ volume, balance: !song && balance.checked, start, reset: start && !resume })
      else if (output) {
        if (start) output.gain.setValueAtTime(volume, context.currentTime)
        else output.gain.setTargetAtTime(volume, context.currentTime, 0.01)
      } else if (active.audio) active.audio.volume = volume
    }
    for (const slider of [speech, role, music]) {
      const label = `${slider.value}%`
      panel.querySelector(`output[for="${slider.id}"]`).value = label
      slider.setAttribute('aria-valuetext', label)
    }
    const master = song ? music : speech
    open.querySelector('span').textContent = `${master.value}%`
    open.querySelector('use').setAttribute('href', volume ? '#speaker' : '#muted')
    open.setAttribute('aria-label', `播放音量，${song ? '音乐音量 ' : '语音总音量 '}${master.value}%`)
  }

  function selectVoice() {
    role.disabled = picker.disabled = !picker.value
    role.value = percent(levels.get(picker.value))
  }
  picker.onchange = () => {
    selectVoice()
    apply()
  }
  function show(visible) {
    panel.hidden = !visible
    open.setAttribute('aria-expanded', visible)
    if (visible) {
      const inAgent = !$('#agentView').hidden
      const id = active?.id || (inAgent ? agentVoice : voice).value
      const key = (inAgent && $('#profileModel').value) || app.state.active
      fillVoices(picker, app.state, id, id ? voiceSlotForId(id) : voiceSlot(app.catalog[key]))
      selectVoice()
      apply()
    } else if (panel.contains(document.activeElement)) open.focus()
  }
  open.onclick = () => show(panel.hidden)
  $('#volumeClose').onclick = () => show(false)
  document.addEventListener('click', (event) => {
    if (!panel.hidden && !event.composedPath().includes(panel) && !open.contains(event.target)) show(false)
  })
  // 终端音色菜单先在 document 处理 Esc，下一次再收起音量面板。
  window.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !event.isComposing && !event.defaultPrevented && !panel.hidden) show(false)
  })
  function save() {
    if (picker.value) levels.set(picker.value, +role.value)
    apply()
    try {
      localStorage.setItem(key, JSON.stringify({ speech: +speech.value, music: +music.value, balance: balance.checked, roles: Object.fromEntries(levels) }))
    } catch {
      /* Session only. */
    }
  }
  for (const control of [speech, role, music, balance]) control.oninput = save
  $('#volumeReset').onclick = () => {
    speech.value = role.value = music.value = 100
    balance.checked = !balance.disabled
    save()
  }
  apply()

  function connect(audio) {
    if (context) context.createMediaElementSource(audio).connect(output)
  }
  document.querySelectorAll('audio').forEach(connect)

  function start(id, audio, song = audio?.hasAttribute('data-music')) {
    if (audio && context?.state === 'suspended') context.resume().catch(() => audio.pause())
    active = { id, audio, song }
    if (id && !panel.hidden) {
      fillVoices(picker, app.state, id, voiceSlotForId(id))
      selectVoice()
    }
    apply(true)
    paused = null
  }
  function stop(audio) {
    if (active?.audio === audio) {
      paused = audio && !audio.ended ? audio.src : null
      active = null
      apply()
    }
  }
  return { context, output, connect, start, stop }
}

export async function createTasks(app) {
  const volume = await createVolume(app)
  const { context, output } = volume
  const open = $('#jobOpen'),
    panel = $('#queue'),
    pin = $('#pinTask'),
    recent = $('#recent')
  const list = $('#taskItems'),
    history = $('#historyFeed'),
    error = $('#taskError')
  const player = $('#agentPlayer'),
    toggle = $('#agentPause')
  const preference = 'dss.voice.pinned'
  let jobs = [],
    maxHistory = 20,
    pinned = false
  let live = null,
    last = null,
    timer,
    pending = [],
    sequence = 0,
    loading
  if (context) context.onstatechange = render

  function show(value, fixed = pinned) {
    pinned = value && fixed
    panel.hidden = !value
    panel.classList.toggle('pinned', pinned)
    open.setAttribute('aria-expanded', value)
    pin.setAttribute('aria-pressed', pinned)
    pin.querySelector('span').textContent = pinned ? '取消固定' : '固定'
    try {
      localStorage.setItem(preference, pinned ? '1' : '0')
    } catch {
      /* Session only. */
    }
    if (!value && panel.contains(document.activeElement)) open.focus()
  }
  try {
    if (localStorage.getItem(preference) === '1') show(true, true)
  } catch {
    /* Start collapsed. */
  }
  open.onclick = () => show(panel.hidden)
  pin.onclick = () => show(true, !pinned)
  $('#hideQ').onclick = () => show(false)
  document.addEventListener('click', (event) => {
    if (!panel.hidden && !pinned && !event.composedPath().includes(panel) && !open.contains(event.target)) show(false)
  })
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !panel.hidden && !pinned && !document.querySelector('dialog[open]')) show(false)
  })
  recent.onclick = () => {
    history.hidden = !history.hidden
    recent.setAttribute('aria-expanded', !history.hidden)
    if (!history.hidden) renderHistory()
  }

  function title(job) {
    const multiple = job.host && jobs.some((j) => j.host === job.host && j.source !== job.source)
    const song = job.mode === 'song'
    const source = job.host ? job.host + (multiple ? ` ${job.source}` : '') : song ? '音乐室' : '语音室'
    const name = job.voice && voiceName(app.state, job.voice)
    return `${source} · ${song ? (name ? `${name} 演唱` : 'YuE2 原唱') : name}`
  }

  function label(job) {
    if (job.wait === 'memory' && job.status === 'queued') return '等待显存'
    if (job.status !== 'queued') return states[job.status]
    let ahead = 0
    for (const item of jobs) {
      if (item === job) break
      if ((item.mode === 'song') === (job.mode === 'song') && (item.generating || ['queued', 'stopping'].includes(item.status))) ahead++
    }
    return ahead ? `前面 ${ahead} 项` : '排队中'
  }

  async function handle(button, job, kind) {
    button.disabled = true
    error.textContent = ''
    try {
      if (kind === 'replay') return await playTask(job)
      if (kind === 'stop' && live?.replay && live.job.id === job.id) {
        loading = null
        close()
        flush()
        return
      }
      if (kind === 'stop') return await sendSettings('stop', { id: job.id })
      const response = await request(`/api/${kind}/${job.id}`)
      if (!response.ok) throw new Error(await response.text())
      const link = document.createElement('a')
      link.href = URL.createObjectURL(await response.blob())
      link.download = `DSS-${job.model}-${job.id.slice(0, 8)}${kind === 'score' ? '.abc' : '.wav'}`
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 10000)
    } catch (err) {
      error.textContent = err instanceof TypeError ? '连接中断，请检查语音室。' : err.message
    } finally {
      button.disabled = false
    }
  }

  function row(job, container) {
    let el = container.querySelector(`[data-id="${job.id}"]`)
    if (!el) {
      el = $('#taskTemplate').content.firstElementChild.cloneNode(true)
      el.dataset.id = job.id
      el.dataset.mode = job.mode
      const icon = job.mode === 'song' ? 'musicNote' : job.host ? 'link' : 'wave'
      el.querySelector('use').setAttribute('href', `#${icon}`)
      for (const [selector, kind] of [
        ['.jobPlay', 'replay'],
        ['.jobStop', 'stop'],
        ['.jobDownload', 'result'],
        ['.jobScore', 'score']
      ]) {
        const button = el.querySelector(selector)
        button.onclick = () => handle(button, job, kind)
      }
    }
    el.classList.toggle('waiting', job.status === 'queued')
    el.classList.toggle('failed', job.status === 'failed')
    el.querySelector('strong').textContent = title(job)
    const model = job.voiceModel ? `YuE2 + SoulX · ${app.catalog[job.voiceModel].name}` : app.catalog[job.model].name
    const mode = job.project ? (job.mode === 'song' ? '分轨作品' : '台本配音') : modes[job.delivery || job.mode]
    const detail = `${model} · ${mode} · ${job.id.slice(0, 6)}`
    el.querySelector('.jobTxt small').textContent = detail
    el.querySelector('.jobIdentity').title = `${title(job)} · ${detail}`
    const current = live?.job.id === job.id
    const playing = current && !live.paused
    el.querySelector('.jobState span').textContent = current && live.replay ? (playing ? '重播中' : '已暂停') : label(job)
    const play = el.querySelector('.jobPlay')
    play.hidden = !job.replayable && !current
    play.textContent = playing ? '暂停' : current || (job.resume && last?.job.id !== job.id) ? '继续' : '播放'
    play.setAttribute('aria-label', `${play.textContent} ${title(job)} ${job.id.slice(0, 6)}`)
    play.classList.toggle('current', current)
    const { stage, done, total } = job.progress
    const percent = job.generating && total > 0 ? Math.min(1, done / total) : null
    const bar = el.querySelector('progress')
    bar.hidden = percent === null
    if (!bar.hidden) bar.value = percent
    el.querySelector('.jobState small').textContent =
      job.generating && stage
        ? stages[stage] + (bar.hidden ? '' : ` ${Math.round(100 * percent)}%`)
        : job.generating && job.play && job.status !== 'generating'
          ? '生成中'
          : ''
    const stop = el.querySelector('.jobStop')
    stop.hidden = !job.active && !current
    stop.disabled = job.status === 'stopping'
    stop.textContent = job.status === 'queued' ? '取消' : '停止'
    el.querySelector('.jobDownload').hidden = !job.download
    el.querySelector('.jobScore').hidden = !job.score
    const note = el.querySelector('.jobNote')
    note.textContent = job.error || (job.truncated ? '歌曲达到生成长度上限，可能未唱完。' : job.notice || '')
    note.hidden = !note.textContent
    return el
  }

  function renderHistory() {
    const past = jobs.filter((j) => !j.active).reverse()
    const rows = past.slice(0, maxHistory).map((j) => row(j, history))
    if (past.length > maxHistory) {
      const more = document.createElement('button')
      more.textContent = '查看更早记录'
      more.onclick = () => {
        maxHistory += 20
        renderHistory()
      }
      rows.push(more)
    }
    history.replaceChildren(...rows)
    if (!past.length) history.textContent = '还没有已结束的任务。'
  }

  function render() {
    const active = jobs.filter((j) => j.active)
    $('#jobCount').textContent = active.length
    recent.textContent = `本次记录 · ${jobs.length - active.length}`
    const counts = new Map()
    for (const job of active) {
      const status = states[job.status]
      counts.set(status, (counts.get(status) || 0) + 1)
    }
    $('#taskSummary').textContent = [...counts].map(([s, n]) => `${n} ${s}`).join('　')
    for (const el of [...list.children]) {
      if (!active.some((j) => j.id === el.dataset.id)) el.remove()
    }
    if (!active.length) list.textContent = '暂无进行中的任务'
    else {
      if (!list.childElementCount) list.textContent = ''
      for (const job of active) {
        const item = row(job, list)
        if (!item.isConnected) list.append(item)
      }
    }
    if (!history.hidden) renderHistory()
  }

  function status() {
    const clip = live || last
    $('#agentLabel').textContent = clip ? title(clip.job) : '语音播放器'
    const waiting = live?.first && !live.complete && live.played >= live.duration
    const blocked = live?.paused && !live.manualPause
    const message = !live
      ? last
        ? '播放完毕'
        : pending.length
          ? '等待播放'
          : '等待语音'
      : blocked
        ? '待播放'
        : live.paused
          ? '已暂停'
          : waiting
            ? '等待下一段'
            : !live.first
              ? '正在缓冲'
              : live.complete
                ? '播放中'
                : '边生成边播'
    if ($('#agentProgress').textContent !== message) $('#agentProgress').textContent = message
    toggle.hidden = !clip
    toggle.textContent = !live ? '重播' : blocked ? '点击开始播放' : live.paused ? '继续' : '暂停'
    $('#agentTime').textContent = clip ? `${clock(clip.played)} / ${clock(clip.duration)}` : ''
    draw({ canvas: player.querySelector('canvas'), pcm: clip?.peaks || clip?.pcm }, clip?.played / clip?.duration || 0)
    if (live?.job.mode === 'preview') app.studio.showLive(live, message)
  }

  function report(clip, state) {
    if (clip.replay) return
    const frames = state === 'ended' ? clip.pcm.length / clip.channels : Math.floor(clip.played * clip.rate) || 0
    const data = { id: clip.job.id, state, offset: frames, sequence: ++sequence }
    sendSettings('playback', data).catch(async () => {
      if (state !== 'ended' || !jobs.some((j) => j.id === data.id && j.play)) return
      try {
        await sendSettings('playback', data)
      } catch {
        $('#agentProgress').textContent = '播放进度未同步，请刷新页面'
      }
    })
  }

  function close(complete = false) {
    const clip = live
    if (!clip) return
    live = null
    clearInterval(timer)
    clip.close()
    volume.stop()
    if (complete) {
      last = clip
      report(clip, 'ended')
    }
    if (clip.job.mode === 'preview') app.studio.endLive(clip)
    status()
    render()
  }

  function start(job, offset = 0, waited = 0, replay = false) {
    loading = null
    const clip = new LiveAudio(job, context, offset, output)
    volume.start(job.voice, undefined, job.mode === 'song')
    live = Object.assign(clip, { replay, manualPause: !replay && job.play === 'paused', started: performance.now() - waited * 1000 })
    if (job.mode === 'preview' && !replay) app.studio.sync(jobs)
    if (!replay) last = null
    if (clip.manualPause) context.suspend()
    else if (context.state === 'suspended') context.resume().catch(status)
    render()
    clip.drained.then(() => {
      if (clip === live) {
        close(true)
        flush()
      }
    })
    let next = 0
    timer = setInterval(() => {
      status()
      if (performance.now() >= next && clip.first && !clip.paused) {
        next = performance.now() + 400
        report(clip, 'playing')
      }
    }, 150)
    return clip
  }

  function replay(job, pcm, offset = 0) {
    if (manualPlaying() || pending.length || (live && !live.replay)) {
      throw new Error('请等待当前播放结束，或先暂停手动播放的音频。')
    }
    if (live) close()
    const clip = start(job, offset, 0, true)
    try {
      clip.queue(pcm, clip.started, true)
      clip.finish(clip.started)
      status()
    } catch (err) {
      close()
      throw err
    }
  }

  async function readPcm(job) {
    const response = await request(`/api/replay/${job.id}`)
    if (!response.ok) throw new Error(await response.text())
    return new Int16Array(await response.arrayBuffer())
  }

  async function playSong(clip) {
    try {
      const pcm = await readPcm(clip.job)
      if (live !== clip) return
      clip.queue(pcm, clip.started, true)
      clip.finish(clip.started)
    } catch {
      if (live !== clip) return
      close()
      report(clip, 'failed')
    }
  }

  async function playTask(job) {
    if (live?.job.id === job.id) return togglePlay()
    if (last?.job.id === job.id) return replay(job, last.pcm)
    // A newer selection, including a cached clip, takes priority over a late response.
    const token = (loading = {})
    const pcm = await readPcm(job)
    if (loading === token) replay(job, pcm, job.resume)
  }

  async function togglePlay() {
    loading = null
    if (!live && last) {
      if (manualPlaying() || pending.length) return
      replay(last.job, last.pcm)
    } else if (live) {
      const clip = live
      clip.manualPause = !clip.paused
      if (clip.paused) await context.resume()
      else await context.suspend()
      if (clip === live) report(clip, clip.paused ? 'paused' : 'playing')
    }
    status()
  }
  toggle.onclick = togglePlay

  function manualPlaying() {
    return [...document.querySelectorAll('audio')].some((audio) => !audio.paused && !audio.ended)
  }

  function flush() {
    if (!pending.length || live?.replay || manualPlaying()) return
    const packets = pending
    pending = []
    for (const packet of packets) {
      const job = jobs.find((j) => j.id === (packet.begin || packet.id || packet.end) && j.play)
      if (!job) continue
      try {
        if (packet.begin) start(job, packet.offset, packet.waited)
        if (live?.job.id !== job.id) continue
        if (job.mode === 'song') {
          playSong(live)
          continue
        }
        if (packet.pcm) live.queue(new Int16Array(packetBytes(packet.pcm).buffer), live.started)
        if (packet.end) {
          if (live.pcm.length) live.finish(live.started)
          else close(true)
        }
      } catch {
        close()
        report({ job, offset: 0, played: 0 }, 'failed')
      }
    }
    status()
  }

  function receive(packet) {
    if (packet.tasks) {
      jobs = packet.tasks
      if (pending.length && !jobs.some((j) => j.id === pending[0].begin && j.play)) pending = []
      if (live && !live.replay && !jobs.some((j) => j.id === live.job.id && j.play)) close()
      render()
      app.studio.sync(jobs)
      app.cloud.onJobs()
      app.music?.sync(jobs)
      app.projects?.sync(jobs)
      app.library.render()
    }
    if (packet.begin || packet.pcm || packet.end) pending.push(packet)
    flush()
  }

  function detach() {
    loading = null
    pending = []
    close()
    for (const audio of document.querySelectorAll('audio')) audio.pause()
  }

  function forgetVoice(key) {
    const affected = (clip) => clip?.job.voice?.toLowerCase() === key.toLowerCase()
    loading = null
    if (affected(last)) last = null
    if (affected(live)) close()
    app.studio.forgetVoice(key)
    status()
  }

  document.addEventListener(
    'pause',
    (event) => {
      volume.stop(event.target)
      flush()
      app.studio.sync(jobs)
      app.music?.sync(jobs)
      app.projects?.sync(jobs)
    },
    true
  )
  document.addEventListener(
    'play',
    (event) => {
      const audio = event.target
      if (!(audio instanceof HTMLAudioElement) || audio.paused) return
      if (live) audio.pause()
      else volume.start(audio.dataset.voice, audio)
    },
    true
  )
  window.addEventListener('pagehide', detach)
  new ResizeObserver(status).observe(player)
  return {
    receive,
    detach,
    forgetVoice,
    togglePlay,
    connectAudio: volume.connect,
    get jobs() {
      return jobs
    },
    get live() {
      return live
    }
  }
}
