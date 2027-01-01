import { $, post, sendSettings, voices, voice } from './shared.js'

const call = (action, data = {}) => sendSettings('project', { action, ...data })
const field = (row, name) => row.querySelector(`[name=${name}]`)
const purposes = { local: '#useLocal', export: '#useExport', public: '#usePublic', qq: '#useQQ' }

export function quality(buffer) {
  const samples = buffer.getChannelData(0)
  const block = Math.round(buffer.sampleRate / 20)
  let peak = 0,
    clipped = 0,
    quiet = 0,
    longest = 0,
    active = 0
  for (let i = 0; i < samples.length; i += block) {
    let power = 0
    for (let j = i; j < Math.min(samples.length, i + block); j++) {
      const value = Math.abs(samples[j])
      peak = Math.max(peak, value)
      if (value >= 0.999) clipped++
      power += value * value
    }
    if (power / block < 0.0001) longest = Math.max(longest, ++quiet)
    else {
      quiet = 0
      active++
    }
  }
  const notes = []
  if (buffer.duration < 5 || buffer.duration > 30) notes.push('需要 5 至 30 秒')
  if (peak < 0.05) notes.push('音量偏低')
  if (clipped / samples.length >= 0.001) notes.push('疑似削波，请降低录音增益')
  if (longest >= 30) notes.push('有较长静音')
  if (active < 60) notes.push('有效声音偏短')
  return `${buffer.duration.toFixed(1)} 秒 · ${notes.join('，') || '音量与停顿初检正常，请试听确认单人、无背景音乐'}`
}

function fill(select, saved, original = false) {
  select.replaceChildren(...[...voices.values()].map((item) => new Option(item.name, item.id)))
  if (original) select.add(new Option('YuE2 原唱', ''), 0)
  if (saved && !voices.has(saved)) select.add(new Option(`${saved}（本机未找到）`, saved))
  if (saved || original) select.value = saved || ''
}

export function replaceAudio(audio, url, follow, start) {
  const offset = follow && !audio.ended ? audio.currentTime : 0
  const play = start || (follow && !audio.paused)
  audio.pause()
  if (audio.src) URL.revokeObjectURL(audio.src)
  audio.hidden = false
  audio.onloadedmetadata = () => {
    if (audio.src !== url) return
    if (offset > 0) audio.currentTime = Math.min(offset, audio.duration)
    if (play) audio.play().catch(() => {})
  }
  audio.src = url
}

export function createProjects(app) {
  const dialog = $('#projectDialog'),
    shelf = $('#projectShelf'),
    title = $('#projectName')
  const lines = $('#projectLines'),
    track = $('#projectTrack'),
    status = $('#projectStatus')
  const singer = $('#projectSinger'),
    songTake = $('#songTake'),
    audio = $('#projectPlayer')
  const usage = $('#usageVoice'),
    rights = $('#usageStatus')
  let project, song, dirty, waiting, preview, version, review

  function stopPlayer() {
    preview = null
    audio.pause()
    if (audio.src) URL.revokeObjectURL(audio.src)
    audio.removeAttribute('src')
    audio.onloadedmetadata = null
    audio.hidden = true
    $('#nowPlaying').textContent = ''
  }

  async function output(options, label, save = false, follow = false) {
    const key = project.id
    const token = {}
    if (!save) preview = token
    try {
      const response = await post('project', { action: 'track', id: key, ...options, export: save })
      if (!response.ok) throw new Error((await response.text()).slice(0, 160))
      const blob = await response.blob()
      if (!dialog.open || project.id !== key || (!save && preview !== token)) return
      if (save) {
        const link = document.createElement('a')
        link.href = URL.createObjectURL(blob)
        const ext = { srt: '.srt', score: '.abc' }[options.track] || '.wav'
        link.download = `${project.title}-${label}`.replace(/[\\/:*?"<>|]/g, '_').slice(0, 110) + ext
        link.click()
        setTimeout(() => URL.revokeObjectURL(link.href), 10000)
        return
      }
      if (app.tasks.live || [...document.querySelectorAll('audio')].some((other) => other !== audio && !other.paused)) {
        throw new Error('已有声音在播放，请先暂停再试听。')
      }
      $('#nowPlaying').textContent = label
      audio.toggleAttribute('data-music', song)
      replaceAudio(audio, URL.createObjectURL(blob), follow, !follow)
    } catch (error) {
      if (save || token === preview) status.textContent = error.message
    }
  }

  function selection() {
    const type = track.value
    return song
      ? { track: type, take: songTake.value, backing: +$('#backingLevel').value, lead: +$('#leadLevel').value }
      : type === 'all'
        ? { track: type }
        : { track: 'role', role: type.slice(5) }
  }

  async function usageSummary() {
    const label = $('#projectRights')
    const token = (review = {})
    label.textContent = ''
    if (!project?.id || $('#projectMix').hidden) return
    try {
      const { voices: count, blocked } = await call('permissions', { id: project.id, ...selection() })
      if (token !== review || !count) return
      const purposes = { local: '本机试听', export: '作品导出', public: '公开演出', qq: 'QQ 发送' }
      label.textContent = `所选音色 · ${Object.entries(purposes)
        .map(([key, name]) => name + (blocked[key].length ? `待核实（${blocked[key].join('、')}）` : '已核实'))
        .join(' · ')}`
    } catch (error) {
      if (token === review) label.textContent = error.message
    }
  }

  function listen(save = false, follow = false) {
    if (!track.value || (follow && audio.hidden)) return
    const options = selection(),
      type = options.track
    const label = track.selectedOptions[0].text + (song && ['lead', 'mix', 'balance'].includes(type) ? ` · ${songTake.selectedOptions[0].text}` : '')
    output(options, label, save, follow)
  }

  function edited() {
    dirty = true
    $('#projectMix').hidden = true
    usageSummary()
    status.textContent = '台本有改动，保存后可试听或导出当前整段。'
  }

  function lineEditor(line = {}) {
    const row = $('#lineTemplate').content.firstElementChild.cloneNode(true)
    row.dataset.id = line.id || crypto.randomUUID().replaceAll('-', '')
    const takes = project.takes.filter((take) => take.line === line.id)
    const selected = field(row, 'selected')
    const text = field(row, 'text'),
      override = field(row, 'override')
    function populate(value) {
      fill(field(row, 'voice'), value.voice || voices.get(voice.value)?.id)
      text.value = value.text || ''
      field(row, 'performance').value = value.performance || ''
      override.value = value.override || ''
    }
    populate(line)
    field(row, 'role').value = line.role || `角色 ${lines.children.length + 1}`
    field(row, 'pause').value = line.pause ?? 300
    text.oninput = () => {
      override.value = ''
    }
    if (!line.selected) selected.add(new Option('待配音', ''))
    for (const [i, take] of takes.entries()) {
      const model = app.catalog[take.model]?.name || take.model
      const option = new Option(`第 ${i + 1} 版 · ${take.voice} · ${model} · ${(take.frames / 24000).toFixed(2)} 秒`, take.id)
      option.title = `${take.reading} · 录音版本 ${take.version.slice(0, 8)}`
      selected.add(option)
    }
    selected.value = line.selected || ''
    selected.disabled = !takes.length
    const hear = row.querySelector('.lineHear'),
      download = row.querySelector('.lineOut')
    hear.disabled = download.disabled = !selected.value
    selected.onchange = () => {
      const take = takes.find((t) => t.id === selected.value)
      if (take) populate({ ...take, override: take.reading === take.text ? '' : take.reading })
      else populate(line)
      hear.disabled = download.disabled = !take
      edited()
    }
    function play(save) {
      output(
        { track: 'take', take: selected.value, match: $('#matchLevels').checked },
        `${field(row, 'role').value} · ${selected.selectedOptions[0].text}`,
        save
      )
    }
    hear.onclick = () => play(false)
    download.onclick = () => play(true)
    row.querySelector('.lineRender').onclick = () => submit('render', row.dataset.id)
    row.querySelector('.lineDrop').onclick = () => {
      if (lines.children.length > 1) {
        row.remove()
        edited()
      } else status.textContent = '请至少保留一句台词。'
    }
    lines.append(row)
  }

  function draft() {
    return {
      id: project.id,
      title: title.value,
      dictionary: $('#dictionary').value,
      lines: [...lines.children].map((row) => ({
        id: row.dataset.id,
        ...Object.fromEntries([...row.querySelectorAll('[name]')].map((input) => [input.name, input.name === 'pause' ? input.valueAsNumber : input.value]))
      }))
    }
  }

  function lock() {
    const busy = !!project?.busy?.length
    $('#scriptEditor').disabled = $('#stemsRender').disabled = waiting || busy
    $('#projectStop').hidden = !busy
    title.disabled = waiting || busy || (song && !!project?.id)
    shelf.disabled = !!waiting
  }

  function show(next) {
    const changed = project?.id !== next.id
    if (changed) stopPlayer()
    project = next
    dirty = false
    shelf.value = next.id || ''
    title.value = next.title
    track.replaceChildren()
    if (song) {
      const src = next.source || { style: $('#songStyle').value, lyrics: $('#lyrics').value, abc: $('#score').value }
      $('#projectSource').textContent = [src.style, src.lyrics, src.abc].filter(Boolean).join('\n\n') || '请先在音乐室填写歌词与曲风。'
      const latest = next.takes.at(-1)
      if (changed || !next.id) fill(singer, latest?.voice || next.initialVoice || voices.get($('#singer').value)?.id, true)
      $('#stemsRender').textContent = !next.id ? '创建分轨作品' : next.original ? '换声或重唱' : '重试生成'
      $('#scoreOut').hidden = !next.score
      $('#stemTakes').hidden = !latest
      $('#stemTip').textContent = next.backing
        ? '已保存原曲与分轨，换声沿用已完成的分轨。'
        : next.original
          ? '原曲已保存。选择角色后会分离人声并制作清唱和混音。'
          : '保留原曲和生成的乐谱。选择本机音色可同时制作分轨。'
      if (next.truncated) $('#stemTip').textContent += ' 原曲达到模型长度上限，可能未唱完。'
      songTake.replaceChildren(...next.takes.map((take, i) => new Option(`第 ${i + 1} 版 · ${take.voice} · ${take.version.slice(0, 8)}`, take.id)))
      if (latest) songTake.value = latest.id
      if (next.original) track.add(new Option('YuE2 原曲', 'original'))
      if (next.backing) track.add(new Option('伴奏', 'backing'))
      if (latest) {
        track.add(new Option('角色清唱', 'lead'))
        track.add(new Option('原始混音', 'mix'))
        track.add(new Option('调整后混音', 'balance'))
        track.value = 'mix'
      }
    } else {
      $('#dictionary').value = next.dictionary || ''
      lines.replaceChildren()
      if (next.id) next.lines.forEach(lineEditor)
      else lineEditor({ text: $('#script').value.replace(/\s*\n\s*/g, ' '), performance: $('#performance').value })
      if (next.id && next.lines.every((line) => line.selected)) {
        track.add(new Option('整段配音', 'all'))
        for (const role of new Set(next.lines.map((line) => line.role))) {
          track.add(new Option(`${role} · 独立音轨`, `role:${role}`))
        }
      }
    }
    $('#projectMix').hidden = !track.value
    $('#projectSrt').hidden = song
    usageSummary()
    if (next.busy.length) status.textContent = '已加入任务列表。关页后继续生成，可从本机作品重新打开。'
    lock()
  }

  async function refreshShelf() {
    const { items } = await call('list', { kind: song ? 'song' : 'script' })
    shelf.replaceChildren(
      new Option(song ? '＋ 新建分轨作品' : '＋ 新建台本', ''),
      ...items.map((item) => new Option(`${item.title} · ${item.id.slice(0, 6)}`, item.id))
    )
  }

  async function submit(action, line) {
    if (waiting) return
    waiting = true
    lock()
    status.textContent = '正在处理…'
    try {
      if (action === 'open') {
        const next = shelf.value ? await call('open', { id: shelf.value }) : { title: song ? '未命名歌曲' : '未命名台本', busy: [], takes: [] }
        status.textContent = ''
        show(next)
      } else {
        const model = app.state.active
        let next
        if (song) {
          next = await call('song', {
            id: project.id,
            title: title.value,
            voice: singer.value || undefined,
            model,
            style: $('#songStyle').value,
            lyrics: $('#lyrics').value,
            abc: $('#score').value
          })
        } else {
          next = await call('save', draft())
        }
        show(next)
        await refreshShelf()
        shelf.value = next.id
        if (action === 'render') {
          next = await call('render', { id: next.id, model, line })
          show(next)
        }
        if (!next.busy.length) status.textContent = action === 'render' ? '当前台词已有配音，已复用。' : '已保存台本。'
      }
    } catch (error) {
      status.textContent = error.message
      shelf.value = project?.id || ''
    } finally {
      waiting = false
      lock()
      if (action !== 'open') sync(app.tasks.jobs)
    }
  }

  async function sync(jobs) {
    if (!dialog.open || waiting || !project?.busy.length) return
    const current = jobs.filter((job) => project.busy.includes(job.id))
    if (current.length !== project.busy.length || current.some((job) => job.active)) return
    const messages = [
      ...new Set(current.map((job) => job.error || job.notice || (job.status === 'stopped' ? '已停止，保留已完成的版本。' : '')).filter(Boolean))
    ]
    await submit('open')
    if (!project.busy.length) status.textContent = messages.join(' ') || '生成完成，选择版本试听。'
  }

  async function confirmDiscard() {
    return !dirty || (await window.DSSNexus.confirmAction('台本有未保存的修改，确定放弃这些修改吗？'))
  }
  shelf.onchange = async () => {
    if (await confirmDiscard()) submit('open')
    else shelf.value = project.id || ''
  }
  async function closeProject() {
    if (await confirmDiscard()) dialog.close()
  }
  dialog.querySelector('.close').onclick = closeProject
  dialog.oncancel = (event) => {
    event.preventDefault()
    void closeProject()
  }
  dialog.onclose = stopPlayer
  $('#projectLines').oninput = $('#dictionary').oninput = title.oninput = edited
  $('#lineAdd').onclick = () => {
    lineEditor()
    edited()
    field(lines.lastElementChild, 'text').focus()
  }
  $('#draftSave').onclick = () => submit('save')
  $('#draftRender').onclick = () => submit('render')
  $('#stemsRender').onclick = () => submit('song')
  $('#projectStop').onclick = async () => {
    try {
      await Promise.all(project.busy.map((id) => sendSettings('stop', { id })))
    } catch (error) {
      status.textContent = error.message
    }
  }
  $('#projectListen').onclick = () => listen()
  $('#projectExport').onclick = () => listen(true)
  $('#projectSrt').onclick = () => output({ track: 'srt' }, '字幕', true)
  $('#scoreOut').onclick = () => output({ track: 'score' }, '乐谱', true)
  track.onchange = songTake.onchange = () => {
    usageSummary()
    listen(false, true)
  }
  for (const slider of [$('#backingLevel'), $('#leadLevel')]) {
    slider.oninput = () => {
      slider.nextElementSibling.value = `${slider.value}%`
    }
    slider.onchange = () => {
      track.value = 'balance'
      track.onchange()
    }
  }

  async function checkUsage() {
    const key = usage.value
    version = null
    rights.textContent = key ? '' : '请先导入本机音色。'
    $('#usageVersion').textContent = ''
    $('#usageSave').disabled = true
    if (!key) return
    try {
      const result = await call('usage', { voice: key })
      if (key !== usage.value) return
      version = result.version
      $('#usageVersion').textContent = `录音与逐字稿版本 ${version.slice(0, 12)}`
      for (const [name, selector] of Object.entries(purposes)) $(selector).checked = result[name]
      $('#usageSave').disabled = false
    } catch (error) {
      rights.textContent = error.message
    }
  }
  usage.onchange = checkUsage
  $('#projectUsage').ontoggle = () => {
    if ($('#projectUsage').open) checkUsage()
  }
  $('#usageSave').onclick = async () => {
    const key = usage.value
    if (!version || !(await window.DSSNexus.confirmAction(`已核实「${key}」当前录音版本的勾选用途？未勾选的用途将停用。`))) return
    const selected = Object.fromEntries(Object.entries(purposes).map(([name, selector]) => [name, $(selector).checked]))
    try {
      const result = await call('setUsage', { voice: key, version, confirmed: true, ...selected })
      stopPlayer()
      if (!result.local) app.tasks.forgetVoice(key)
      usageSummary()
      await checkUsage()
      rights.textContent = result.local ? '用途已保存。' : '已停用并停止待播任务。'
    } catch (error) {
      rights.textContent = error.message
    }
  }

  async function open(isSong) {
    song = isSong
    dirty = false
    project = null
    $('#projectHeading').textContent = song ? '分轨作品' : '多角色台本'
    $('#projectTip').textContent = song
      ? '新建采用音乐室当前的歌词、曲风和乐谱。也可选择已保存的作品，在同一位置切换版本与音轨。'
      : '用本机模型配音。修改一句后保存，其余台词沿用原版。切换版本会带回当时的台词和读法。'
    const model = app.catalog[app.state.active]
    $('#projectModel').textContent =
      !model || model.online ? '请先选本机语音模型' : model.name + (!song && !model.supportsPerformance ? ' · 此模型不支持表演控制' : '')
    $('#scriptEditor').hidden = song
    $('#stemsEditor').hidden = !song
    $('#projectUsage').open = false
    fill(usage, voices.get(voice.value)?.id)
    dialog.showModal()
    try {
      await refreshShelf()
      await submit('open')
    } catch (error) {
      status.textContent = error.message
    }
  }
  $('#scriptOpen').onclick = () => open(false)
  $('#stemsOpen').onclick = () => open(true)
  $('#scriptOpen').disabled = $('#stemsOpen').disabled = false
  return { sync }
}
