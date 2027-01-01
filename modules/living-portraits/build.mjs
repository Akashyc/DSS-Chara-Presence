import { build } from 'esbuild'
import { copyFile } from 'node:fs/promises'

await build({
  entryPoints: ['renderers/audition.ts'], outdir: 'dist', bundle: true,
  format: 'esm', target: 'es2022', minify: true, legalComments: 'eof'
})
await copyFile('renderers/index.html', 'dist/index.html')
await copyFile('../voice/web/nexus.js', 'dist/nexus.js')
