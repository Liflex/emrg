// Use the installed compiler and plugins. Ignore candidate config and environment files.
// Resolve packages from the live installation, relative imports from the candidate.
import {build} from 'vite'
import react from '@vitejs/plugin-react'
import path from 'node:path'

const root=process.argv[2]
const local=path.resolve('src/main.tsx')
await build({
  configFile:false, envFile:false, root, base:'./', logLevel:'error', publicDir:false,
  css:{postcss:{plugins:[]}},
  plugins:[{
    name:'installed-dependencies', enforce:'pre',
    resolveId(id, importer){
      if (!importer || !/^[a-zA-Z@]/.test(id) || path.isAbsolute(id) ||
          importer.includes('/node_modules/')) return
      return this.resolve(id, local, {skipSelf:true})
    }
  },react()],
  build:{write:false, minify:false, target:'chrome120'}
})
