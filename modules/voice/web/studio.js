import { quality } from './projects.js'
import { $, request, sendSettings, voice, voices, notice, fillVoices, voiceName, voiceSlot } from './shared.js'
import { canvasSize, clock, draw, songPeaks } from './stream.js'

export function createStudio(app) {
  const script = $('#script'),
    direction = $('#performance'),
    generate = $('#generate')
  const examples = [
    '欢迎回来。窗边那本书，还翻在昨天那一页呢。',
    '等一下……这句再说一遍，我刚才差点笑出声。',
    '周三下午三点半，场景 B 的第 12 个镜头换成 Live2D。'
  ]
  const exampleButtons = [...document.querySelectorAll('#examples button')]
  const tracks = new Map()
  let currentTrack = null
  const preferred = { voice: '', onlineVoice: '', mossVoice: '' }
  let oldVoice
  script.value = examples[0]

  // Decorative standing waves in the editor. The playback waveform uses PCM samples.
  function ribbon() {
    const { ctx, width, height } = canvasSize($('#ribbon'))
    const span = Math.min(490, width * 0.55),
      left = width - span
    const ink = ctx.createLinearGradient(left, 0, width, 0)
    const accent = getComputedStyle(ctx.canvas).getPropertyValue('--dss-whale-accent').trim()
    ink.addColorStop(0, `${accent}00`)
    ink.addColorStop(0.54, `${accent}44`)
    ink.addColorStop(0.8, `${accent}85`)
    ink.addColorStop(1, `${accent}5e`)
    ctx.strokeStyle = ink
    ctx.lineWidth = 0.85
    for (let i = 0; i < 52; i++) {
      const t = i / 51
      ctx.beginPath()
      for (let x = 0; x <= span; x += 1) {
        const u = x / span
        const y = Math.sin(u * 11 - 1.6 + t * 2.4) * (0.11 + 0.11 * u) + Math.sin(u * 20 + t * 4) * 0.06 + (t - 0.5) * 0.17
        ctx.lineTo(left + x, height * (0.51 + y * 0.84))
      }
      ctx.stroke()
    }
  }
  new ResizeObserver(ribbon).observe($('#ribbon'))

  function showTrack(selected) {
    const key = app.state.active
    const model = app.catalog[key],
      slot = voiceSlot(model)
    $('#studioVoiceLabel').textContent = slot === 'mossVoice' ? 'MOSS 音色' : model?.online ? '在线音色' : '本地音色'
    const item = fillVoices(voice, app.state, selected ?? preferred[slot], slot)
    $('#clone').hidden = !!model?.online
    $('#liveOption').hidden = $('#stream').disabled || model?.supportsStreaming === false
    $('#wholeOnly').hidden = model?.supportsStreaming !== false
    app.music?.updateVoices(voice.options, slot)
    if (currentTrack && currentTrack.key === key && currentTrack.voice === item?.id) return
    if (currentTrack) {
      currentTrack.audio.pause()
      currentTrack.el.hidden = true
    }
    const canDirect = !!app.catalog[key]?.supportsPerformance
    direction.disabled = !canDirect
    direction.hidden = $('#directionCount').hidden = !!key && !canDirect
    $('#directionHint').hidden = !direction.hidden
    $('#reference').textContent = item?.seconds ? `${item.seconds.toFixed(2)} 秒` : ''
    $('#empty').hidden = !!key
    currentTrack = null
    if (!key || !item) {
      notice.textContent = !key ? '请先选择模型' : '请先选择音色'
      return
    }
    const id = `${item.id}:${key}`
    if (!tracks.has(id)) {
      const track = makeTrack(key, item)
      tracks.set(id, track)
      if (item.samples?.includes(key)) {
        request(`/sample/${encodeURIComponent(item.id)}/${key}`)
          .then((response) => {
            if (!track.generated) return display(track, response, examples[0], true)
          })
          .catch(() => {
            if (!track.lastText && !track.generated) track.error.textContent = '示例无法读取，可以重新生成。'
          })
      }
    }
    currentTrack = tracks.get(id)
    currentTrack.el.hidden = false
    notice.textContent = currentTrack.status
    sync(app.tasks.jobs)
  }

  const preference = 'dss.voice.studio'
  function persist() {
    try {
      localStorage.setItem(preference, JSON.stringify({ ...preferred, stream: $('#stream').checked }))
    } catch {
      /* Browser storage is optional. */
    }
  }
  function restoreOnline(state) {
    if (oldVoice && state.online.connected) {
      preferred.onlineVoice ||= state.online.legacy?.[oldVoice] || ''
      oldVoice = null
      persist()
    }
  }
  function remember() {
    if (voice.value) preferred[voiceSlot(app.catalog[app.state.active])] = voice.value
    persist()
  }
  voice.onchange = () => {
    remember()
    showTrack()
    update()
  }
  $('#stream').onchange = remember

  const cloneDialog = $('#cloneDialog'),
    recording = $('#recording'),
    preview = $('#preview')
  const cloneStatus = $('#cloneStatus'),
    chooseRecording = $('#chooseRecording')
  $('#clone').onclick = () => {
    currentTrack?.audio.pause()
    cloneDialog.showModal()
  }
  $('#cloneDialog .dismiss').onclick = () => cloneDialog.close()
  chooseRecording.onclick = () => recording.click()
  recording.oninvalid = (event) => {
    event.preventDefault()
    cloneStatus.textContent = '请选择参考录音。'
    chooseRecording.focus()
  }

  function resetPreview() {
    chooseRecording.textContent = '选择录音'
    preview.pause()
    if (preview.src) URL.revokeObjectURL(preview.src)
    preview.removeAttribute('src')
    preview.hidden = true
    $('#qualityHint').textContent = ''
    cloneStatus.textContent = ''
  }

  cloneDialog.onclose = () => {
    resetPreview()
    $('#cloneForm').reset()
  }
  recording.onchange = () => {
    resetPreview()
    const file = recording.files[0]
    if (!file) return
    if (file.size > 16 * 1024 * 1024 || !file.size) {
      recording.value = ''
      cloneStatus.textContent = '请选择不超过 16 MB 的有效录音。'
      return
    }
    chooseRecording.textContent = file.name
    preview.src = URL.createObjectURL(file)
    preview.hidden = false
  }
  preview.onloadedmetadata = async () => {
    const file = recording.files[0]
    if (!file) return
    if (!Number.isFinite(preview.duration) || preview.duration < 5 || preview.duration > 30) {
      $('#qualityHint').textContent = '请选择 5 至 30 秒的录音。'
      return
    }
    try {
      const context = new OfflineAudioContext(1, 1, 24000)
      const decoded = await context.decodeAudioData(await file.arrayBuffer())
      if (recording.files[0] === file) $('#qualityHint').textContent = quality(decoded)
    } catch {
      if (recording.files[0] === file) $('#qualityHint').textContent = '浏览器无法初检，请先试听录音。'
    }
  }

  function readAudio(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(reader.result.split(',')[1])
      reader.onerror = () => reject(new Error('无法读取录音，请重新选择。'))
      reader.readAsDataURL(file)
    })
  }

  cloneDialog.oncancel = (event) => {
    if ($('#createVoice').disabled) event.preventDefault()
  }
  $('#cloneForm').onsubmit = async (event) => {
    event.preventDefault()
    const form = event.currentTarget
    const data = { name: $('#voiceName').value.trim(), text: $('#transcript').value.trim(), authorized: $('#authorized').checked }
    const file = recording.files[0]
    preview.pause()
    cloneStatus.textContent = '正在本机处理录音…'
    for (const control of form.elements) control.disabled = true
    try {
      data.audio = await readAudio(file)
      const item = await sendSettings('voices', data)
      voices.set(item.id, item)
      showTrack(item.id)
      remember()
      app.agent.onState(app.state, true)
      app.agent.render()
      update()
      cloneDialog.close()
      voice.focus()
    } catch (error) {
      cloneStatus.textContent = error instanceof TypeError ? '本机连接中断，请检查启动窗口。' : error.message
    } finally {
      for (const control of form.elements) control.disabled = false
    }
  }

  function makeTrack(key, item) {
    const song = app.catalog[key].music
    const name = song ? 'YuE2' : `${app.catalog[key].name} · ${item.name}`
    const el = $('#track').content.firstElementChild.cloneNode(true)
    const find = (selector) => el.querySelector(selector)
    const audio = find('audio'),
      play = find('.play'),
      seek = find('.seek input')
    const save = find('.save'),
      error = find('.progress')
    const track = { el, key, voice: item?.id, audio, play, seek, save, error, canvas: find('canvas'), status: '等待生成' }
    app.tasks.connectAudio(audio)
    if (song) audio.dataset.music = ''
    else audio.dataset.voice = item.id
    el.dataset.model = key
    el.setAttribute('aria-label', name)
    find('h3').textContent = name
    find('.variant').textContent = song ? '48 kHz · 立体声' : app.catalog[key].online ? '在线' : key === 'kitten' ? 'CPU' : 'CPU + GPU'
    play.setAttribute('aria-label', `播放 ${name}`)
    seek.setAttribute('aria-label', `${name} 播放进度`)
    save.setAttribute('aria-label', `下载 ${name} WAV`)
    save.download = song ? 'DSS-YuE2.wav' : `DSS-${item.name}-${key}.wav`
    play.onclick = async () => {
      const clip = app.tasks.live
      if (sameTrack(clip?.job, track)) return app.tasks.togglePlay()
      if (!audio.paused) return audio.pause()
      if (clip) {
        error.textContent = '当前语音结束或停止后可手动播放。'
        return
      }
      error.textContent = ''
      if (song) pause()
      else app.music?.pause()
      try {
        await audio.play()
      } catch {
        error.textContent = '浏览器未能播放音频，请下载 WAV 试听。'
      }
    }
    track.playing = (active) => {
      if (el.classList.contains('playing') === active) return
      play.querySelector('use').setAttribute('href', active ? '#pause' : '#play')
      play.setAttribute('aria-label', (active ? '暂停 ' : '播放 ') + find('h3').textContent)
      el.classList.toggle('playing', active)
    }
    audio.onplay = audio.onpause = () => {
      if (!sameTrack(app.tasks.live?.job, track)) track.playing(!audio.paused)
    }
    audio.ontimeupdate = () => {
      if (sameTrack(app.tasks.live?.job, track)) return
      seek.value = audio.currentTime
      seek.setAttribute('aria-valuetext', clock(audio.currentTime))
      find('.position').textContent = clock(audio.currentTime)
      draw(track)
    }
    seek.oninput = () => {
      audio.currentTime = Number(seek.value)
    }
    $(song ? '#songTrack' : '#tracks').append(el)
    new ResizeObserver(() => draw(track)).observe(track.canvas)
    return track
  }

  function update() {
    app.music?.update()
    const text = script.value.trim()
    $('#counter').textContent = `${script.value.length} / 120`
    $('#directionCount').textContent = `${direction.value.length} / 120`
    $('#clearBtn').disabled = !script.value && !direction.value
    exampleButtons.forEach((button, i) => button.setAttribute('aria-pressed', text === examples[i]))
    voice.disabled = app.managing || !voice.querySelector('option:not([disabled])')
    $('#clone').disabled = !app.connected || app.managing
    const issue = app.state && app.cloud.preview(app.state.active, text)
    generate.disabled = !app.connected || app.managing || !currentTrack || !text || !!issue
    for (const { el, lastText } of tracks.values()) {
      el.querySelector('.caption').textContent = lastText && lastText !== text ? `上次结果 · ${lastText}` : ''
    }
  }

  async function display(track, response, text, sample = false, id) {
    const { el, audio, play, seek } = track
    if (!response.ok) throw new Error((await response.text()).slice(0, 150))
    const buffer = await response.arrayBuffer()
    if ((sample && track.generated) || (id && track.result !== id)) return
    if (!audio.paused) {
      track.result = null
      return
    }
    // Both writers use a 44-byte header followed by interleaved PCM16.
    const view = new DataView(buffer)
    const rate = view.getUint32(24, true)
    const channels = view.getUint16(22, true)
    const song = app.catalog[track.key].music
    if (channels !== (song ? 2 : 1) || (song && rate !== 48000) || view.getUint16(34, true) !== 16 || view.getUint32(40, true) !== buffer.byteLength - 44)
      throw new Error('音频数据不完整，请重新生成。')
    const duration = (buffer.byteLength - 44) / (2 * channels * rate)
    const elapsed = Number(response.headers.get('X-Synthesis'))
    if (view.getUint32(0) !== 0x52494646 || !rate || !(duration > 0) || !elapsed) throw new Error('返回的 WAV 或计时数据不完整。')
    const pcm = new Int16Array(buffer, 44)
    // Keep only the peaks for the waveform of a full-length stereo song.
    track.pcm = song ? songPeaks(pcm) : pcm
    audio.pause()
    if (audio.src) URL.revokeObjectURL(audio.src)
    audio.src = URL.createObjectURL(new Blob([buffer], { type: 'audio/wav' }))
    track.rendered = id
    syncDownload(track)
    seek.max = duration
    seek.value = 0
    play.disabled = seek.disabled = false
    el.querySelector('.position').textContent = '0:00'
    el.querySelector('.duration').textContent = clock(duration)
    const load = Number(response.headers.get('X-Load'))
    const metrics = el.querySelectorAll('dd')
    ;[duration, track.first?.id && track.first.id === id ? track.first.seconds : null, load, elapsed, elapsed / duration].forEach((value, i) => {
      metrics[i].textContent = value === null ? '—' : value.toFixed(2) + (i < 4 ? ' s' : '')
    })
    track.lastText = text
    track.status = sample ? '本机问候样音' : song ? '歌曲已生成' : `已生成 · ${rate / 1000} kHz`
    if (sameTrack(app.tasks.live?.job, track)) showLive(app.tasks.live, $('#agentProgress').textContent)
    else {
      if (track === currentTrack) notice.textContent = track.status
      draw(track)
    }
    update()
  }

  function sameTrack(job, track) {
    return track && job?.mode === 'preview' && !job.project && job.model === track.key && job.voice === track.voice
  }

  function syncDownload(track) {
    const { audio, save } = track,
      job = app.tasks.live?.job
    if (audio.src && (!sameTrack(job, track) || track.rendered === job.id)) {
      if (save.href !== audio.src) save.href = audio.src
      save.removeAttribute('aria-disabled')
    } else if (save.hasAttribute('href')) {
      save.removeAttribute('href')
      save.setAttribute('aria-disabled', 'true')
    }
  }

  function showLive(clip, message) {
    if (!sameTrack(clip.job, currentTrack)) return
    const track = currentTrack
    syncDownload(track)
    notice.textContent = message
    track.play.disabled = false
    track.playing(!clip.paused && !!clip.first)
    track.seek.disabled = true
    track.el.querySelector('.position').textContent = clock(clip.played)
    track.el.querySelector('.duration').textContent = clock(clip.duration)
    draw({ canvas: track.canvas, pcm: clip.pcm }, clip.played / clip.duration || 0)
    if (clip.first && !clip.replay) track.first = { id: clip.job.id, seconds: clip.first }
  }

  function endLive(clip) {
    const track = tracks.get(`${clip.job.voice}:${clip.job.model}`)
    if (!track) return
    syncDownload(track)
    track.playing(false)
    track.play.disabled = track.seek.disabled = !track.pcm
    track.el.querySelector('.position').textContent = clock(track.audio.currentTime)
    track.el.querySelector('.duration').textContent = clock(track.audio.duration || 0)
    draw(track)
    if (track === currentTrack) notice.textContent = track.status
  }

  async function restore(track, job) {
    if (!job || track.result === job.id || !track.audio.paused) return
    track.generated = true
    track.result = job.id
    track.resultVoice = job.voice
    try {
      const response = await request(`/api/result/${job.id}`)
      await display(track, response, track.captions?.get(job.id) || '', false, job.id)
      if (job.mode === 'song' && track.rendered === job.id) {
        const label = job.voice ? `${voiceName(app.state, job.voice)} 演唱` : 'YuE2 原唱'
        track.el.querySelector('h3').textContent = label
        track.el.setAttribute('aria-label', label)
        track.play.setAttribute('aria-label', `播放 ${label}`)
        track.seek.setAttribute('aria-label', `${label} 播放进度`)
        track.save.setAttribute('aria-label', `下载 ${label} WAV`)
      }
      if (track.result === job.id) track.save.download = `DSS-${job.model}-${job.id.slice(0, 8)}.wav`
    } catch (err) {
      if (track.result === job.id) track.error.textContent = err.message
    }
  }

  function sync(jobs) {
    const track = currentTrack
    if (!track || !app.state) return
    const latest = jobs.findLast((job) => sameTrack(job, track))
    if (!latest) return
    const ready = jobs.findLast((job) => job.download && sameTrack(job, track))
    const live = app.tasks.live?.replay ? null : app.tasks.live?.job
    restore(track, sameTrack(live, track) ? jobs.find((job) => job.id === live.id && job.download) : ready)
    const previous = ready && latest.id !== ready.id ? ' · 已保留上次结果' : ''
    if (latest.id !== track.latest || latest.status !== track.phase) {
      track.latest = latest.id
      track.phase = latest.status
      track.error.textContent = latest.error || ''
      const message = {
        queued: '已排队',
        generating: '正在生成',
        waiting: '等待播放',
        stopping: '停止中',
        stopped: `已停止${previous}`,
        failed: `生成失败${previous}`
      }[latest.status]
      if (message) notice.textContent = message
    }
    for (const id of track.captions?.keys() || []) {
      if (id !== ready?.id && !jobs.some((job) => job.id === id && job.active)) track.captions.delete(id)
    }
  }

  async function synthesize() {
    if (generate.disabled) return
    const track = currentTrack,
      text = script.value.trim()
    track.error.textContent = ''
    try {
      const { id } = await sendSettings('speech', {
        model: track.key,
        voice: track.voice,
        text,
        performance: direction.disabled ? undefined : direction.value || undefined,
        stream: $('#stream').checked && app.catalog[track.key].supportsStreaming !== false
      })
      ;(track.captions ||= new Map()).set(id, text)
      if (track === currentTrack) notice.textContent = '已加入任务列表'
    } catch (err) {
      track.error.textContent = err instanceof TypeError ? '本机连接中断，请检查启动窗口。' : err.message
    }
  }

  generate.onclick = synthesize
  script.oninput = direction.oninput = update
  exampleButtons.forEach(
    (button, i) =>
      (button.onclick = () => {
        script.value = examples[i]
        update()
      })
  )
  $('#clearBtn').onclick = () => {
    script.value = direction.value = ''
    update()
    script.focus()
  }

  function load(example) {
    if (script.value === examples[0]) script.value = example.text
    examples[0] = example.text
    voice.replaceChildren()
    for (const item of example.voices) voices.set(item.id, item)
    try {
      const saved = JSON.parse(localStorage.getItem(preference))
      preferred.voice = saved?.voice || ''
      preferred.onlineVoice = saved?.onlineVoice || ''
      preferred.mossVoice = saved?.mossVoice || ''
      if (saved && !Object.hasOwn(saved, 'onlineVoice')) oldVoice = saved.voice
      if (!$('#liveOption').hidden && typeof saved?.stream === 'boolean') $('#stream').checked = saved.stream
    } catch {
      /* Use the default voice and playback mode. */
    }
  }

  function pause() {
    currentTrack?.audio.pause()
    app.music?.pause()
  }

  function forgetVoice(key) {
    for (const track of [...tracks.values(), app.music?.track]) {
      if ((track?.resultVoice || track?.voice)?.toLowerCase() !== key.toLowerCase()) continue
      track.result = track.rendered = track.pcm = null
      track.audio.pause()
      if (track.audio.src) URL.revokeObjectURL(track.audio.src)
      track.audio.removeAttribute('src')
      track.play.disabled = track.seek.disabled = true
      syncDownload(track)
    }
  }
  return { load, pause, showTrack, update, makeTrack, sync, restore, restoreOnline, showLive, endLive, forgetVoice }
}
