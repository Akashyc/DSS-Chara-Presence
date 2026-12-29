import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { VRMLoaderPlugin, VRMUtils, type VRM } from '@pixiv/three-vrm'
import { createVRMAnimationClip, VRMAnimationLoaderPlugin, type VRMAnimation } from '@pixiv/three-vrm-animation'
import { closed, poseAt, springWarning, vowels, type Audition, type Mouth } from '../performance.ts'

function loader() {
  const manager = new THREE.LoadingManager()
  manager.setURLModifier(url => {
    if (!url.startsWith('blob:')) throw new Error('试镜只读取已检查的内嵌素材。')
    return url
  })
  return new GLTFLoader(manager)
}

export async function loadMotion(bytes: ArrayBuffer): Promise<VRMAnimation> {
  const result = await loader().register(p => new VRMAnimationLoaderPlugin(p)).parseAsync(bytes, '')
  try {
    const clip = result.userData.vrmAnimations?.[0]
    if (!clip || !Number.isFinite(clip.duration) || clip.duration <= 0) throw new Error('未找到可播放的 VRMA 动作。')
    return clip
  } finally {
    VRMUtils.deepDispose(result.scene)
  }
}

export async function loadModel(bytes: ArrayBuffer): Promise<VRM> {
  const result = await loader().register(p => new VRMLoaderPlugin(p)).parseAsync(bytes, '')
  const model = result.userData.vrm as VRM | undefined
  if (!model) {
    VRMUtils.deepDispose(result.scene)
    throw new Error('没有可用的 VRM 身体。')
  }
  VRMUtils.rotateVRM0(model)
  return model
}

export class Actor {
  private readonly vrm: VRM
  private readonly scene = new THREE.Scene()
  private readonly camera = new THREE.PerspectiveCamera(30, 1, 0.01, 100)
  private readonly renderer: THREE.WebGLRenderer
  private readonly size = new THREE.Vector3()
  private readonly center = new THREE.Vector3()
  private readonly mixer?: THREE.AnimationMixer
  private readonly action?: THREE.AnimationAction
  private readonly fallback: string | undefined
  private readonly springs: { rotation: THREE.Quaternion, before: THREE.Quaternion }[]
  private last = -1
  private width = 0
  private height = 0
  readonly duration: number
  readonly notes: string[] = []
  tempo = 1
  smile = 'happy'
  mouth = ''
  private lastSmile = 'happy'
  private lastMouth = ''

  get expressions() {
    return this.vrm.expressionManager?.expressions.map((e) => e.expressionName) ?? []
  }

  constructor(canvas: HTMLCanvasElement, model: VRM, motion?: VRMAnimation) {
    this.vrm = model
    this.springs = Array.from(model.springBoneManager?.joints ?? [], ({bone}) =>
      ({ rotation: bone.quaternion, before: bone.quaternion.clone() }))
    this.scene.add(model.scene)
    this.scene.add(new THREE.HemisphereLight(0xf6f9ff, 0xbbc9df, 1.6))
    const key = new THREE.DirectionalLight(0xfff4e6, 2.1)
    key.position.set(2, 4, 3)
    const rim = new THREE.DirectionalLight(0x90dcff, 2.2)
    rim.position.set(-3, 2, -3)
    this.scene.add(key, rim)
    const bounds = new THREE.Box3().setFromObject(model.scene)
    bounds.getCenter(this.center)
    bounds.getSize(this.size)
    if (!Number.isFinite(this.size.length()) || this.size.y < 0.01) throw new Error('模型尺寸异常，无法确定镜头。')
    this.fallback = vowels.find(id => model.expressionManager?.getExpression(id))
    if (this.fallback && !vowels.every(id => model.expressionManager?.getExpression(id))) {
      this.notes.push('部分元音缺失，使用已有口型。')
    }
    if (!model.expressionManager?.getExpression('blink')
      && !(model.expressionManager?.getExpression('blinkLeft') && model.expressionManager?.getExpression('blinkRight'))) {
      this.notes.push('缺少完整眨眼表情。')
    }
    this.duration = 0
    if (motion) {
      const clip = createVRMAnimationClip(motion, model)
      if (!clip.tracks.length) throw new Error('动作没有与当前角色匹配的轨道。')
      this.mixer = new THREE.AnimationMixer(model.scene)
      const action = this.mixer.clipAction(clip)
      this.action = action
      action.setLoop(THREE.LoopOnce, 1)
      action.clampWhenFinished = true
      action.play()
      this.duration = clip.duration * 1000
    }
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true })
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2))
  }

  private resize() {
    const { clientWidth: w, clientHeight: h } = this.renderer.domElement
    if (!w || !h || (this.width === w && this.height === h)) return
    this.width = w
    this.height = h
    this.renderer.setSize(w, h, false)
    this.camera.aspect = w / h
    const extent = Math.max(this.size.y, this.size.x / this.camera.aspect)
    const distance = extent * 0.55 / Math.tan(THREE.MathUtils.degToRad(this.camera.fov / 2)) + this.size.z * 0.5
    this.camera.near = distance / 100
    this.camera.far = distance * 5
    this.camera.position.copy(this.center)
    this.camera.position.z += distance
    this.camera.updateProjectionMatrix()
  }

  private audition(ms: number, plan: Audition, scale: number) {
    const { humanoid, expressionManager: face, lookAt } = this.vrm
    const p = poseAt(ms, plan, this.tempo)
    const follow = p.follow * scale
    const wave = p.wave * scale
    const bone = (name: Parameters<typeof humanoid.getNormalizedBoneNode>[0], x: number, y: number, z: number) => {
      humanoid.getNormalizedBoneNode(name)?.rotation.set(x, y, z)
    }
    bone('spine', 0.018 * wave, 0.046 * follow, -0.025 * wave)
    bone('head', -0.045 * follow + 0.07 * wave, -0.19 * follow, 0.058 * follow)
    bone('rightUpperArm', 0, 0.17 * wave, 1.30 - 0.95 * wave)
    bone('rightLowerArm', 0, 0.15 + 0.12 * wave, -1.88 * wave + 0.18 * p.wrist)
    bone('rightHand', 0, -0.14 * wave, -0.3 * p.wrist)
    bone('leftUpperArm', 0, 0, -1.30)
    bone('leftLowerArm', 0, -0.15, 0)
    if (lookAt) { lookAt.yaw = 8 * p.glance; lookAt.pitch = 2 * p.glance }
    if (face?.getExpression('blink')) face.setValue('blink', p.blink)
    else {
      face?.setValue('blinkLeft', p.blink)
      face?.setValue('blinkRight', p.blink)
    }
    if (this.lastSmile !== this.smile) face?.setValue(this.lastSmile, 0)
    this.lastSmile = this.smile
    if (this.smile) face?.setValue(this.smile, wave * 0.48)
  }

  draw(ms: number, plan: Audition, mouth?: Mouth, amplitude = 1, continuous = false) {
    this.resize()
    const delta = (ms - this.last) / 1000
    const discontinuity = this.last < 0 || delta < 0 || delta > 0.16
    if (this.mixer) {
      if (ms < this.last || this.action?.paused) this.action?.reset().play()
      this.mixer.setTime(ms / 1000)
    } else {
      this.audition(ms, plan, THREE.MathUtils.clamp(amplitude, 0.5, 1.2))
    }
    if (mouth !== undefined || !this.mixer) {
      const face = this.vrm.expressionManager
      const shape = mouth ?? closed
      const chosen = this.mouth || (face?.getExpression(shape.vowel) ? shape.vowel : this.fallback)
      if (this.lastMouth && this.lastMouth !== chosen) face?.setValue(this.lastMouth, 0)
      this.lastMouth = chosen || ''
      for (const vowel of vowels) if (vowel !== chosen) face?.setValue(vowel, 0)
      if (chosen) face?.setValue(chosen, shape.strength)
    }
    if (discontinuity) this.vrm.springBoneManager?.reset()
    for (const joint of this.springs) joint.before.copy(joint.rotation)
    this.vrm.update(discontinuity ? 0 : delta)
    let warning
    for (const {before, rotation} of this.springs) {
      const dot = before.dot(rotation)
      warning = springWarning(dot, continuous && !discontinuity ? delta : 0) ?? warning
      if (!Number.isFinite(dot)) { this.vrm.springBoneManager?.reset(); break }
    }
    this.renderer.render(this.scene, this.camera)
    this.last = ms
    return warning
  }

  snapshot() {
    this.renderer.render(this.scene, this.camera)
    return new Promise<Blob>((resolve, reject) => this.renderer.domElement.toBlob(
      (blob) => blob ? resolve(blob) : reject(new Error('表情画面为空。')), 'image/png'))
  }

  dispose() {
    this.mixer?.stopAllAction()
    this.mixer?.uncacheRoot(this.vrm.scene)
    VRMUtils.deepDispose(this.vrm.scene)
    this.renderer.dispose()
    this.renderer.forceContextLoss()
  }
}
