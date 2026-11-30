import { copyFile, mkdtemp, mkdir, readdir, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { expect, it, vi } from 'vitest'
import { COMPOSER_AREAS } from '@hermes/plugin-sdk'
import { $pluginRecords, setPluginEnabled } from '@/contrib/plugins-store'
import { registry } from '@/contrib/registry'
import { discoverRuntimePlugins } from '@/contrib/runtime-loader'

it('discovers the delivered bundle off by default and unloads its controls on disable', async () => {
  const root = await mkdtemp(path.join(tmpdir(), 'realms-desktop-'))
  const id = 'hermes-realms'
  const dir = path.join(root, id)
  const controls = () => registry.getArea(COMPOSER_AREAS.top).filter(c => c.source === `plugin:${id}`)
  try {
    await mkdir(dir)
    await copyFile(path.join(import.meta.dirname, '../plugin.js'), path.join(dir, 'plugin.js'))
    const readText = async (file: string) => ({ text: await readFile(file, 'utf8'), truncated: false })
    vi.stubGlobal('hermesDesktop', {
      desktopPluginsRoot: async () => root,
      readDir: async (dir: string) => ({ entries: (await readdir(dir, { withFileTypes: true })).map(e => ({
        name: e.name, isDirectory: e.isDirectory(), path: path.join(dir, e.name)
      })) }),
      readFileText: readText, readPluginSource: readText
    })
    // jsdom has no importable blob URLs. Evaluate the same source and SDK
    // shims as data URLs, as Desktop's own runtime-loader suite does.
    vi.stubGlobal('Blob', class { constructor(public parts: string[]) {} })
    vi.spyOn(URL, 'createObjectURL').mockImplementation(blob =>
      'data:text/javascript;base64,' + Buffer.from((blob as unknown as {parts:string[]}).parts.join('')).toString('base64'))
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    await discoverRuntimePlugins()
    expect($pluginRecords.get()[id]).toMatchObject({file:path.join(dir,'plugin.js'), status:'disabled'})
    expect(controls()).toHaveLength(0)
    await setPluginEnabled(id, true)
    expect($pluginRecords.get()[id].status).toBe('loaded'); expect(controls()).toHaveLength(1)
    await setPluginEnabled(id, false)
    expect(controls()).toHaveLength(0)
  } finally {
    vi.restoreAllMocks(); vi.unstubAllGlobals(); await rm(root, {recursive:true, force:true})
  }
})
