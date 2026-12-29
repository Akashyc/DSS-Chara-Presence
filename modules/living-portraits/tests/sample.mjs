// Generated from primitives so the renderer test never needs private avatars or recordings.
import * as T from 'three'
import { GLTFExporter } from 'three/addons/exporters/GLTFExporter.js'
import { mkdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

globalThis.FileReader ??= class {
  async readAsArrayBuffer(blob) {
    this.result = await blob.arrayBuffer()
    this.onloadend()
  }
}

const bind = node => ({ node, index: 0, weight: 1 })

async function make(variant, motion = false) {
  const scene = new T.Scene()
  const joints = {}
  function joint(name, parent, x, y, z = 0) {
    const obj = new T.Group()
    obj.name = name
    obj.position.set(x, y, z)
    parent.add(obj)
    joints[name] = obj
    return obj
  }
  function ellipsoid(parent, color, x,y,z, w,h,d, name, squash) {
    const g = new T.SphereGeometry(1, 40, 26)
    if (squash) {
      const morph = g.attributes.position.clone()
      for (let i=0; i<morph.count; i++) morph.setY(i, morph.getY(i)*squash)
      g.morphAttributes.position = [morph]
    }
    const mesh = new T.Mesh(g, new T.MeshStandardMaterial({color, roughness: .53}))
    mesh.name = name ?? ''
    mesh.position.set(x,y,z)
    mesh.scale.set(w,h,d)
    parent.add(mesh)
    return mesh
  }
  const hips = joint('hips', scene,0,.64)
  const spine = joint('spine',hips,0,.15)
  const chest = joint('chest',spine,0,.21)
  const neck = joint('neck',chest,0,.13)
  const head = joint('head',neck,0,.22)
  const suit = variant ? 0x5756bc : 0x148d99
  const trim = variant ? 0xffbacd : 0x9ceee2
  const navy = 0x192343, white = 0xf6faff
  for (const [side, s] of [['left',1],['right',-1]]) {
    const upper = joint(side+'UpperArm',chest,s*.235,0)
    const lower = joint(side+'LowerArm',upper,s*.255,0)
    const hand = joint(side+'Hand',lower,s*.218,0)
    const thigh = joint(side+'UpperLeg',hips,s*.107,-.01)
    const shin = joint(side+'LowerLeg',thigh,0,-.26)
    const foot = joint(side+'Foot',shin,0,-.27)
    if (motion) continue
    ellipsoid(upper,suit,s*.102,0,0,.189,.085,.085)
    ellipsoid(lower,white,s*.088,0,0,.147,.072,.073)
    ellipsoid(lower,trim,s*.177,0,0,.036,.076,.076)
    ellipsoid(hand,navy,s*.049,0,0,.094,.066,.074)
    ellipsoid(hand,navy,s*.015,.045,.033,.039,.056,.035)
    ellipsoid(thigh,navy,0,-.106,0,.089,.205,.09)
    ellipsoid(shin,white,0,-.12,0,.09,.18,.09)
    ellipsoid(foot,suit,0,-.035,.034,.108,.091,.158)
    ellipsoid(foot,navy,0,-.086,.048,.107,.046,.155)
    ellipsoid(head,suit,s*.30,0,0,.076,.117,.118)
    ellipsoid(head,trim,s*.111,.012,.365,.032,.058,.019,side+'Eye',.04)
    ellipsoid(head,trim,s*.169,-.06,.338,.033,.009,.014)
    ellipsoid(spine,white,s*.114,-.023,.217,.011,.011,.012)
  }
  if (!motion) {
    ellipsoid(hips,suit,0,.158,0,.233,.317,.19)
    ellipsoid(spine,white,0,.034,.106,.204,.21,.14)
    ellipsoid(chest,navy,0,.083,0,.21,.076,.18)
    ellipsoid(chest,trim,0,.093,0,.218,.042,.187)
    ellipsoid(chest,suit,0,-.06,.227,.063,.062,.032)
    ellipsoid(chest,trim,0,-.06,.254,.033,.033,.015)
    ellipsoid(head,white,0,0,0,.35,.328,.309)
    ellipsoid(head,navy,0,0,.195,.302,.221,.186)
    if (!variant) ellipsoid(head,white,0,-.079,.365,.048,.008,.016,'mouth',6)
    else ellipsoid(head,trim,0,-.079,.365,.037,.01,.012)
    ellipsoid(head,suit,0,.342,0,.015,.121,.015)
    ellipsoid(head,trim,0,.455,0,.051,.051,.051)
    ellipsoid(head,0x7b92b0,-.061,.146,.329,.079,.009,.01).rotation.z=.17
  }
  const animations = []
  if (motion) {
    const data = [0, .4, 0].flatMap(a=>new T.Quaternion().setFromEuler(new T.Euler(0,a,0)).toArray())
    animations.push(new T.AnimationClip('turn',2,[new T.QuaternionKeyframeTrack('head.quaternion',[0,1,2],data)]))
  }
  const exporter = new GLTFExporter()
  exporter.register(writer => ({
    afterParse() {
      const json = writer.json
      const node = name => json.nodes.findIndex(n=>n.name===name)
      const humanBones = Object.fromEntries(Object.keys(joints).map(k=>[k,{node:node(k)}]))
      const ext = motion ? 'VRMC_vrm_animation' : 'VRMC_vrm'
      json.extensionsUsed = [ext]
      json.extensions = {[ext]:{specVersion:'1.0',humanoid:{humanBones}}}
      if (!motion) {
        const preset = {blink:{morphTargetBinds:[bind(node('leftEye')),bind(node('rightEye'))]}}
        if (!variant) preset.aa = {morphTargetBinds:[bind(node('mouth'))]}
        Object.assign(json.extensions[ext], {
          meta: {name: variant ? '晚星' : '潮汐', authors:['DSS · 试镜样例'], licenseUrl:'https://vrm.dev/licenses/1.0/',avatarPermission:'onlyAuthor', allowRedistribution:false},
          expressions:{preset}
        })
      }
    }
  }))
  return new Uint8Array(await exporter.parseAsync(scene, {binary:true,animations}))
}

export async function samples() {
  const dir = new URL('../evidence/',import.meta.url)
  await mkdir(dir,{recursive:true})
  const files = []
  for (const [file,variant,motion] of [['tide.vrm',false,false],['star.vrm',true,false],['turn.vrma',false,true]]) {
    const path = fileURLToPath(new URL(file,dir))
    await writeFile(path,await make(variant,motion))
    files.push(path)
  }
  return files
}
if (import.meta.main) console.log((await samples()).join('\n'))
