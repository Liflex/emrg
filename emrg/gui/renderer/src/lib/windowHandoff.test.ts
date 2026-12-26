import {act,renderHook} from '@testing-library/react'
import {describe,expect,it,vi,afterEach} from 'vitest'
import {useWindowPart,refreshWindow,initial,restoreWindow,windowInitialized,windowRendered} from './windowHandoff'
import {createTranscriptStore} from './transcript'

afterEach(()=>{vi.unstubAllGlobals();vi.useRealTimers()})

describe('source window handoff',()=>{
  it('acknowledges only a restored, initialized window and returns its ticket once',async()=>{
    const request=vi.fn(async()=>({status:'ok',ticket:'test-only',state:{format:1}}))
    vi.stubGlobal('liflex',{request})
    const refresh=vi.fn()
    window.addEventListener('liflex-models-changed',refresh,{once:true})
    await restoreWindow()
    await windowRendered()
    expect(refresh).not.toHaveBeenCalled()
    expect(request).toHaveBeenCalledTimes(1)
    windowInitialized()
    await windowRendered()
    await windowRendered()
    expect(request).toHaveBeenCalledTimes(2)
    expect(refresh).toHaveBeenCalledOnce()
    expect(request).toHaveBeenLastCalledWith('window_ready',{ticket:'test-only'},expect.any(String))
  })
  it('restores late-mounted drafts and collects the latest state after the build',async()=>{
    const drafts=[['chat','draft']]
    let value='before'
    const request=vi.fn(async(op:string)=>{
      if(op==='window_state')return {status:'ok',state:{format:1,composer:drafts}}
      if(op==='window_prepare'){value='after';return {status:'ready',id:'hash'}}
      return {status:'busy'}
    })
    vi.stubGlobal('liflex',{request})
    await restoreWindow()
    expect(initial('composer',[])).toEqual(drafts)
    renderHook(()=>useWindowPart('editor',()=>({text:value})))
    await act(()=>refreshWindow(7,vi.fn()))
    expect(request).toHaveBeenLastCalledWith('window_apply',{
      generation:7,id:'hash',expires:expect.any(Number),state:{format:1,composer:drafts,editor:{text:'after'}}
    },expect.any(String))
    expect(document.body.inert).toBe(false)
  })
  it('keeps unsaved forms in place without submitting their contents',async()=>{
    const request=vi.fn(async()=>({status:'ready',id:'hash'}))
    vi.stubGlobal('liflex',{request})
    renderHook(()=>useWindowPart('panel',()=>undefined))
    const notify=vi.fn()
    await act(()=>refreshWindow(8,notify))
    expect(request).toHaveBeenCalledTimes(1)
    expect(notify).toHaveBeenLastCalledWith(expect.stringContaining('формы'))
    expect(document.body.inert).toBe(false)
  })
  it('unfreezes a modal and the page when a bridge never replies',async()=>{
    vi.useFakeTimers()
    const dialog=document.createElement('dialog')
    dialog.open=true
    document.body.append(dialog)
    const request=vi.fn(async(op:string)=>op==='window_apply'?new Promise(()=>{}):{status:'ready',id:'hash'})
    vi.stubGlobal('liflex',{request})
    const update=refreshWindow(9,vi.fn())
    await vi.advanceTimersByTimeAsync(1)
    expect(dialog.inert).toBe(true)
    expect(document.body.inert).toBe(true)
    await vi.advanceTimersByTimeAsync(10000)
    await update
    expect(dialog.inert).toBe(false)
    expect(document.body.inert).toBe(false)
    dialog.remove()
  })
  it('retains the unsent text of each chat without restoring previous messages',()=>{
    const store=createTranscriptStore()
    store.setComposerDraft('one','A')
    store.setComposerDraft('two','B')
    store.setComposerDraft('','C')
    expect(store.composerDrafts()).toEqual([['A','one'],['B','two']])
  })
})
