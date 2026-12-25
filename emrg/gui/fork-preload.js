const {contextBridge, ipcRenderer} = require('electron')
contextBridge.exposeInMainWorld('liflex', {
  request: (op, payload, rid) => ipcRenderer.invoke('liflex', op, payload, rid)
})
