// Only the child process uses the WebView2 test profile and the loopback debugging port.
import { chromium } from 'playwright-core'
import { spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { once } from 'node:events'
import { resolve } from 'node:path'
import { mkdir, writeFile } from 'node:fs/promises'
import { setTimeout as delay } from 'node:timers/promises'
import assert from 'node:assert/strict'
import { samples } from './sample.mjs'

const files = await samples()
async function verify(name, args, test) {
  const portCheck = createServer()
  portCheck.listen(0, '127.0.0.1')
  await once(portCheck,'listening')
  const port = portCheck.address().port
  portCheck.close()
  await once(portCheck,'close')
  const profile = resolve('target', 'webview-test-' + name)
  await mkdir(profile, {recursive: true})
  const child = spawn(resolve('target', process.argv.includes('--release') ? 'release' : 'debug', 'dss-audition.exe'), args, {
    windowsHide: true, stdio: 'inherit',
    env: { ...process.env, WEBVIEW2_USER_DATA_FOLDER: profile,
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: '--mute-audio --remote-debugging-address=127.0.0.1 --remote-debugging-port=' + port }
  })
  const exited = once(child, 'exit')
  let browser
  try {
    for (let attempt=0; attempt<100 && child.exitCode === null; attempt++) {
      const endpoint = 'http://127.0.0.1:' + port
      const ws = await fetch(endpoint + '/json/version').then(r=>r.json()).then(d=>d.webSocketDebuggerUrl).catch(()=>null)
      if (ws) {
        assert.equal(new URL(ws).host,'127.0.0.1:' + port)
        browser = await chromium.connectOverCDP(ws, {timeout:8000})
        break
      }
      await delay(150)
    }
    assert.ok(browser, 'WebView2 did not attach, child exit code ' + child.exitCode)
    const ctx = browser.contexts()[0]
    const page = ctx.pages()[0] ?? await ctx.waitForEvent('page',{timeout:8000})
    const errors = []
    page.on('pageerror',e=>errors.push(e.message))
    page.on('console', msg=>{ if(msg.type()==='error') console.log(msg.text().slice(0,260)) })
    await page.waitForURL(/https?:\/\/tauri\.localhost\//, {timeout:10000})
    page.setDefaultTimeout(10000)
    await page.locator('canvas,#status:visible').first().waitFor({state:'attached'})
    assert.equal(await page.locator('#status').innerText(),'')
    await test(page)
    assert.deepEqual(errors,[])
    console.log(name,'passed')
    await page.close().catch(()=>{})
  } finally {
    await browser?.close().catch(()=>{})
    if (child.exitCode === null) child.kill()
    await exited
  }
}
await verify('pair',files.slice(0,2),async page=>{
  assert.equal(await page.locator('canvas').count(),2)
  assert.match(await page.locator('.info').last().textContent(),/没有标准口型/)
  for (const [label,file] of [['眨眼','blink'],['转头','turn'],['口型','mouth'],['打断','stop'],['招呼','pair'],['复位','rest']]) {
    await page.getByRole('button',{name:label,exact:true}).click()
    assert.match(await page.locator('#readout').innerText(),new RegExp(label))
    await page.screenshot({path:'evidence/'+file+'.png'})
  }
  await page.evaluate(() => {
    const canvas = document.querySelector('canvas')
    const snapshot = canvas.toBlob.bind(canvas)
    canvas.toBlob = (done, type) => snapshot(async blob => {
      const bitmap = await createImageBitmap(blob)
      const c = document.createElement('canvas')
      c.width = bitmap.width
      c.height = bitmap.height
      const context = c.getContext('2d')
      context.drawImage(bitmap, 0, 0)
      const rgba = context.getImageData(0, 0, c.width, c.height).data
      let transparent = 0
      let visible = 0
      for (let i = 3; i < rgba.length; i += 4) {
        if (rgba[i] > 0) visible++
        else transparent++
      }
      const reader = new FileReader()
      const png = await new Promise((resolve) => {
        reader.onload = () => resolve(reader.result.split(',')[1])
        reader.readAsDataURL(blob)
      })
      window.sticker = { transparent, visible, type: blob.type, png }
      bitmap.close()
      done(blob)
    }, type)
  })
  await page.locator('.export').first().click()
  const question = page.getByRole('dialog', { name: '确认操作' })
  await question.waitFor()
  assert.match(await question.innerText(), /透明 PNG/)
  await page.keyboard.press('Escape')
  await question.waitFor({ state: 'detached' })
  const sticker = await page.evaluate(() => window.sticker)
  assert.equal(sticker.type, 'image/png')
  await writeFile('evidence/portrait.png', Buffer.from(sticker.png, 'base64'))
  assert.ok(sticker.transparent > 1000 && sticker.visible > 1000)
  await page.locator('.habits summary').first().click()
  const mouth = page.locator('.module-select:has(.vowel) .dss-select-trigger').first()
  assert.equal(await mouth.locator('.dss-select-label').isVisible(), true)
  assert.equal(await page.locator('.vowel').first().isVisible(), false)
  await mouth.click()
  await page.getByRole('listbox').waitFor()
  await page.keyboard.press('Escape')
  await page.locator('.metadata summary').first().click()
  assert.equal(await mouth.isVisible(), false)
  await page.locator('.metadata summary').first().click()
  await page.locator('#play').click()
  await page.waitForFunction(()=>document.querySelector('#time').valueAsNumber>100)
  await page.locator('#play').click()
  const pause = await page.locator('#time').inputValue()
  await delay(200)
  assert.equal(await page.locator('#time').inputValue(), pause)
})
await verify('motion', [files[0],files[2]], async page=>{
  assert.match(await page.locator('#markers').textContent(),/turn.vrma/)
  await page.locator('#time').evaluate(x=>{ x.value='1000'; x.dispatchEvent(new Event('input')) })
  await page.screenshot({path:'evidence/motion.png'})
})

// Synthetic PCM probe. The child is muted, no audio or model leaves the process.
function sampleWav() {
  const hz = 24000
  const frames = hz * 3
  const bytes = Buffer.alloc(44 + frames * 2)
  bytes.write('RIFF', 0)
  bytes.writeUInt32LE(bytes.length - 8, 4)
  bytes.write('WAVEfmt ', 8)
  bytes.writeUInt32LE(16, 16)
  bytes.writeUInt16LE(1, 20)
  bytes.writeUInt16LE(1, 22)
  bytes.writeUInt32LE(hz, 24)
  bytes.writeUInt32LE(hz * 2, 28)
  bytes.writeUInt16LE(2, 32)
  bytes.writeUInt16LE(16, 34)
  bytes.write('data', 36)
  bytes.writeUInt32LE(frames * 2, 40)
  for (let i = 0; i < hz * 2; i++) bytes.writeInt16LE(Math.round(6800 * Math.sin(i / 12)), 44 + i * 2)
  return { name: 'sample.wav', mimeType: 'audio/wav', buffer: bytes }
}
await verify('voice',files.slice(0,2), async page => {
  await page.locator('#audio').setInputFiles(sampleWav())
  await page.locator('#remove').waitFor()
  assert.equal(await page.locator('#time').getAttribute('max'), '3000')
  assert.equal(await page.locator('#readout').getAttribute('data-mouth'), '0')
  await page.locator('#play').click()
  await page.waitForFunction(() => Number(document.querySelector('#readout').dataset.mouth) > 0.5)
  await page.locator('#play').click()
  assert.equal(await page.locator('#readout').getAttribute('data-mouth'), '0')
  await page.locator('#play').click()
  await page.locator('#stop').click()
  await delay(250)
  assert.equal(await page.locator('#time').inputValue(), '0')
  assert.equal(await page.locator('#readout').getAttribute('data-mouth'), '0')
  await page.locator('#time').evaluate(x=>{ x.value = '2350'; x.dispatchEvent(new Event('input')) })
  await page.locator('#play').click()
  await page.waitForFunction(() => document.querySelector('#time').valueAsNumber >= 2520)
  assert.equal(await page.locator('#readout').getAttribute('data-mouth'), '0')
  await page.getByRole('button', {name:'重播'}).waitFor()
  await page.locator('#remove').click()
  assert.match(await page.locator('#markers').textContent(),/无声试镜/)
  await page.locator('#audio').setInputFiles({name:'fake.wav', mimeType:'audio/wav',buffer:Buffer.alloc(64)})
  await page.locator('#status').waitFor()
  assert.match(await page.locator('#status').innerText(), /PCM16/)
  assert.equal(await page.locator('#remove').isVisible(), false)
})
