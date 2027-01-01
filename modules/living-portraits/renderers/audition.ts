import { VRMUtils } from '@pixiv/three-vrm'
import { invoke } from '@tauri-apps/api/core'

import { auditionMouth, closed, poseAt, vowels, type Audition, type Mouth } from './performance.ts'
import { Voice } from './voice.ts'
import { Actor, loadModel, loadMotion } from './vrm/actor.ts'

import './audition.css'

declare const DSSNexus: { confirmAction(message: string): Promise<boolean> }

type Summary = {
  kind: 'vrm' | 'vrma' | 'live2d'
  format: string
  key: string
  name: string
  authors: string[]
  usage: string[]
  expressions: string[]
  actions: string[]
  notes: string[]
}
type Program = { models: Summary[]; audition: Audition }
type Track = { actor: Actor; slider: HTMLInputElement }

const choose = document.querySelector<HTMLButtonElement>('#choose')!
const play = document.querySelector<HTMLButtonElement>('#play')!
const listen = document.querySelector<HTMLButtonElement>('#listen')!
const audio = document.querySelector<HTMLInputElement>('#audio')!
const remove = document.querySelector<HTMLButtonElement>('#remove')!
const stop = document.querySelector<HTMLButtonElement>('#stop')!
let voice: Voice | undefined
let motionInfo: Summary | undefined
const time = document.querySelector<HTMLInputElement>('#time')!
const output = document.querySelector<HTMLOutputElement>('#status')!
const main = document.querySelector<HTMLElement>('#stage')!
const footer = document.querySelector('footer')!
const markers = document.querySelector<HTMLDivElement>('#markers')!
const readout = document.querySelector<HTMLSpanElement>('#readout')!
const template = document.querySelector<HTMLTemplateElement>('#actor')!
let plan: Audition
let tracks: Track[] = []
let duration = 0
let frame = 0
let start = 0

function pause() {
  cancelAnimationFrame(frame)
  frame = 0
  voice?.stop()
  if (voice && tracks.length) draw()
  play.textContent = Number(time.value) === duration ? '重播' : '播放'
  play.ariaLabel = play.textContent
}

function draw(ms = Number(time.value), measured?: Mouth, continuous = false) {
  if (!tracks.length) return
  time.value = String(ms)
  const clip = tracks[0].actor.duration > 0
  const phase = voice ? (measured ? '播放' : '停口') : clip ? '动作' : poseAt(ms, plan).phase
  const mouth = voice ? (measured ?? closed) : clip ? undefined : auditionMouth(ms, plan)
  if (voice) readout.dataset.mouth = String(mouth?.strength ?? 0)
  for (const [index, { actor, slider }] of tracks.entries()) {
    const issue = actor.draw(ms, plan, mouth, Number(slider.value) / 100, continuous)
    if (!issue || markers.querySelector(`[data-review="${index}"]`)) continue
    const button = document.createElement('button')
    button.dataset.review = String(index)
    button.textContent = `角色 ${index + 1} · 物理复看 ${(ms / 1000).toFixed(2)} s`
    button.title = `${issue}，点击定位到发生前半秒，再按播放复看`
    button.onclick = () => {
      pause()
      scrub(Math.max(0, ms - 500))
    }
    markers.append(button)
  }
  readout.textContent = `${phase}   ${(ms / 1000).toFixed(2)} / ${(duration / 1000).toFixed(2)} s`
  for (const marker of markers.querySelectorAll('button')) marker.ariaCurrent = String(marker.textContent === phase)
}

function tick(now: number) {
  const playback = voice?.read()
  const ms = playback?.ms ?? Math.min(duration, Math.max(0, now - start))
  draw(ms, playback?.mouth, true)
  if (ms >= duration) pause()
  else frame = requestAnimationFrame(tick)
}

function scrub(ms: number) {
  if (voice) pause()
  draw(ms)
  if (frame) start = performance.now() - ms
  else pause()
}

play.onclick = () => {
  if (frame) return pause()
  if (Number(time.value) >= duration) time.value = '0'
  start = performance.now() - Number(time.value)
  voice?.start(Number(time.value), () => {
    time.value = String(duration)
    pause()
  })
  play.textContent = play.ariaLabel = '暂停'
  frame = requestAnimationFrame(tick)
}
stop.onclick = () => {
  pause()
  scrub(0)
}
time.oninput = () => scrub(Number(time.value))
new ResizeObserver(() => {
  if (!frame) draw()
}).observe(main)
document.addEventListener('visibilitychange', () => {
  if (document.hidden && frame) pause()
})
window.addEventListener('pagehide', () => {
  pause()
  voice?.dispose()
  for (const { actor } of tracks) actor.dispose()
})

function setupMarkers(clip: Summary | undefined) {
  markers.replaceChildren()
  if (voice) {
    markers.textContent = '本机 WAV · 音量驱动口型 · 共用一个播放时钟'
    return
  }
  if (clip) {
    markers.textContent = `动作 · ${clip.name}`
    return
  }
  const cues: [string, number][] = [
    ['注视', 480],
    ['眨眼', 710],
    ['转头', 840],
    ['口型', plan.speakMs + 130],
    ['打断', plan.interruptMs],
    ['招呼', plan.waveMs + 900],
    ['复位', plan.durationMs]
  ]
  for (const [label, ms] of cues) {
    const button = document.createElement('button')
    button.textContent = label
    button.onclick = () => {
      pause()
      scrub(ms)
    }
    markers.append(button)
  }
  markers.append('无声试镜')
}

function enableExport(section: HTMLElement, model: Summary, actor: Actor) {
  const button = section.querySelector<HTMLButtonElement>('.export')!
  button.hidden = false
  button.onclick = async () => {
    button.disabled = true
    output.hidden = true
    try {
      const snapshot = actor.snapshot()
      pause()
      const bytes = new Uint8Array(await (await snapshot).arrayBuffer())
      if (
        !(await DSSNexus.confirmAction(
          [model.name, ...model.usage, '', '请核实角色及动作的使用许可。仅在本机另存当前角色的透明 PNG，未包含声音或其他角色。确认保存？'].join('\n')
        ))
      )
        return
      const saved = await invoke<boolean>('export_portrait', bytes)
      if (saved) {
        output.textContent = '表情已保存到本机。外发时请在原会话单独选择。'
        output.hidden = false
      }
    } catch (error) {
      output.textContent = error instanceof Error ? error.message : String(error)
      output.hidden = false
    } finally {
      button.disabled = false
    }
  }
}

function details(section: HTMLElement, model: Summary, warnings: string[]) {
  section.querySelector('h2')!.textContent = model.name
  section.querySelector('.format')!.textContent = model.format
  const info = section.querySelector('.info')!
  const lines = [
    model.authors.length && `作者 · ${model.authors.join('、')}`,
    ...model.usage,
    model.actions.length && `动作 · ${model.actions.join('、')}`,
    model.expressions.length && `表情 · ${model.expressions.join('、')}`,
    ...model.notes,
    ...warnings
  ]
  for (const line of lines) {
    if (!line) continue
    const p = document.createElement('p')
    p.textContent = line
    info.append(p)
  }
  if (warnings.length || model.notes.length) section.querySelector('details:not(.habits) summary')!.textContent = '模型信息 · 有提示'
}

function setting(slider: HTMLInputElement, id: string, change?: () => void) {
  const saved = localStorage.getItem(id)
  if (saved) slider.value = saved
  const label = slider.nextElementSibling!
  label.textContent = `${slider.value}%`
  slider.oninput = () => {
    label.textContent = `${slider.value}%`
    change?.()
    draw()
  }
  slider.onchange = () => localStorage.setItem(id, slider.value)
  change?.()
}

function habits(section: HTMLElement, key: string, { actor, slider }: Track) {
  const prefix = `audition.v1.${key}`
  setting(slider, prefix)
  const tempo = section.querySelector<HTMLInputElement>('.tempo')!
  setting(tempo, `${prefix}.tempo`, () => {
    actor.tempo = Number(tempo.value) / 100
  })
  const smile = section.querySelector<HTMLSelectElement>('.smile')!
  const mouth = section.querySelector<HTMLSelectElement>('.vowel')!
  const available = actor.expressions.filter((s) => !/^(blink|look)/i.test(s))
  smile.add(new Option('无表情', ''))
  mouth.add(new Option('自动匹配', ''))
  for (const name of available) {
    if (!vowels.some((v) => v === name)) smile.add(new Option(name, name))
    mouth.add(new Option(name, name))
  }
  const restore = (select: HTMLSelectElement, field: 'smile' | 'mouth') => {
    const value = localStorage.getItem(`${prefix}.${field}`) ?? actor[field]
    if (Array.from(select.options).some((o) => o.value === value)) select.value = value
    actor[field] = select.value
    select.onchange = () => {
      actor[field] = select.value
      if (actor.smile && actor.smile === actor.mouth) {
        const other = field === 'smile' ? 'mouth' : 'smile'
        actor[other] = ''
        const conflict = other === 'mouth' ? mouth : smile
        conflict.value = ''
        localStorage.setItem(`${prefix}.${other}`, '')
      }
      localStorage.setItem(`${prefix}.${field}`, select.value)
      draw()
    }
  }
  restore(smile, 'smile')
  restore(mouth, 'mouth')
  if (actor.duration) {
    tempo.closest('label')!.hidden = true
    smile.closest('label')!.hidden = true
  }
}

function resetTime() {
  duration = voice?.duration || Math.ceil(tracks[0]?.actor.duration || plan.durationMs)
  time.max = String(duration)
  time.value = '0'
  listen.hidden = !tracks.length
  stop.hidden = remove.hidden = !voice
  listen.textContent = voice ? '更换 WAV' : '选择 WAV'
  setupMarkers(motionInfo)
  pause()
  draw(0)
}

listen.onclick = () => {
  pause()
  audio.click()
}
audio.onchange = async () => {
  const file = audio.files?.[0]
  if (!file) return
  audio.value = ''
  output.hidden = true
  pause()
  listen.disabled = remove.disabled = choose.disabled = play.disabled = true
  try {
    const next = await Voice.load(file)
    voice?.dispose()
    voice = next
    resetTime()
  } catch (error) {
    output.textContent = error instanceof Error ? error.message : '音频加载失败。'
    output.hidden = false
  } finally {
    listen.disabled = remove.disabled = choose.disabled = play.disabled = false
  }
}
remove.onclick = () => {
  pause()
  voice?.dispose()
  voice = undefined
  delete readout.dataset.mouth
  resetTime()
}

async function open(startup: boolean) {
  pause()
  choose.disabled = listen.disabled = play.disabled = true
  output.hidden = true
  const staged: Track[] = []
  try {
    const program = await invoke<Program | null>('choose', { startup })
    if (!program) return
    const binary = (model: Summary) => invoke<ArrayBuffer>('asset', { slot: program.models.indexOf(model), key: model.key })
    const clip = program.models.find((m) => m.kind === 'vrma')
    const motion = clip ? await loadMotion(await binary(clip)) : undefined
    const next = document.createDocumentFragment()
    for (const model of program.models.filter((m) => m.kind !== 'vrma')) {
      const section = template.content.firstElementChild!.cloneNode(true) as HTMLElement
      next.append(section)
      for (const panel of section.querySelectorAll('details')) {
        panel.name = `actor-${program.models.indexOf(model)}`
      }
      const slider = section.querySelector('input')!
      section.querySelector('label')!.hidden = !!motion || model.kind === 'live2d'
      if (model.kind === 'live2d') {
        section.classList.add('check')
        section.querySelector<HTMLElement>('.habits')!.hidden = true
        section.querySelector<HTMLDetailsElement>('details:not(.habits)')!.open = true
        details(section, model, [])
        continue
      }
      const canvas = section.querySelector('canvas')!
      canvas.ariaLabel = `${model.name} · 本地试镜`
      const vrm = await loadModel(await binary(model))
      let actor: Actor
      try {
        actor = new Actor(canvas, vrm, motion)
      } catch (error) {
        VRMUtils.deepDispose(vrm.scene)
        throw error
      }
      const track = { actor, slider }
      staged.push(track)
      habits(section, model.key, track)
      details(section, model, actor.notes)
      enableExport(section, model, actor)
    }
    for (const { actor } of tracks) actor.dispose()
    tracks = staged
    main.replaceChildren(next)
    plan = program.audition
    footer.hidden = !tracks.length
    if (!tracks.length) {
      voice?.dispose()
      voice = undefined
    }
    motionInfo = clip
    resetTime()
  } catch (error) {
    if (tracks !== staged) for (const { actor } of staged) actor.dispose()
    output.textContent = `未能试镜 · ${error instanceof Error ? error.message : String(error)}`
    output.hidden = false
  } finally {
    choose.disabled = listen.disabled = play.disabled = false
  }
}

choose.onclick = () => void open(false)
void open(true)
