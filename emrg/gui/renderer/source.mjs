import {build} from 'vite'

const result = await build({logLevel:'error', build:{write:false, minify:false}})
const files = new Map()
for(const item of result.output) files.set(item.fileName, item.type==='chunk'?item.code:item.source)
process.send(files, err=>{if(err)throw err;process.disconnect()})
