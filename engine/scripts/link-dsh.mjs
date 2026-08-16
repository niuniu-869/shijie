#!/usr/bin/env node
/**
 * 在 engine/node_modules 下重建指向 dsh 检出的符号链接层。
 *
 * 为什么不是 pnpm install：
 *   仓库在 /（vda2），dsh 检出在 $SHIJIE_REAL_DATA_DIR（vdb），是两个文件系统，
 *   pnpm 的硬链接跨不过去。而 app-boot 把 Loader 的 baseUrl 设成
 *   **配置文件所在目录**（$DSH_ROOT/packages/ui/app-boot/src/index.ts:744），
 *   插件名走 Node 解析，只要 engine/node_modules 里有名字就够。
 *   符号链接跨文件系统没有限制，且 dsh 包自身的依赖仍从它的 realpath
 *   （$DSH_ROOT/...）向上解析，不受影响。
 *
 * 用法：
 *   node engine/scripts/link-dsh.mjs [--dsh $DSH_ROOT] [--check]
 *   --check 只校验不写，缺链接则退出码 1。
 */
import { existsSync, lstatSync, mkdirSync, readdirSync, readFileSync, readlinkSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ENGINE_ROOT = resolve(HERE, '..')

const argv = process.argv.slice(2)
const CHECK_ONLY = argv.includes('--check')
const dshIdx = argv.indexOf('--dsh')
const DSH_ROOT = resolve(dshIdx >= 0 ? argv[dshIdx + 1] : process.env.DSH_ROOT ?? resolve(REPO_ROOT, '..', 'dsh'))

/** dsh 工作区里放包的四个根，与 pnpm-workspace.yaml 的 globs 对应。 */
const WORKSPACE_ROOTS = ['packages', 'vendor', 'apps', 'native']
const MAX_DEPTH = 3

/** 扫出 dsh 检出里每个 package.json 的 name → 绝对目录。 */
function scanPackages(root) {
  const found = new Map()
  const walk = (dir, depth) => {
    if (depth > MAX_DEPTH) return
    let entries
    try {
      entries = readdirSync(dir, { withFileTypes: true })
    } catch {
      return
    }
    for (const entry of entries) {
      if (!entry.isDirectory() || entry.name === 'node_modules') continue
      const child = join(dir, entry.name)
      const manifest = join(child, 'package.json')
      if (existsSync(manifest)) {
        try {
          const parsed = JSON.parse(readFileSync(manifest, 'utf8'))
          if (parsed.name) found.set(parsed.name, child)
        } catch {
          // 坏 manifest 不阻断整体扫描，缺的包会在 --check 时暴露
        }
      }
      walk(child, depth + 1)
    }
  }
  for (const wsRoot of WORKSPACE_ROOTS) walk(join(root, wsRoot), 0)
  return found
}

/** 幂等地把 linkPath 指向 target；返回 'created' / 'ok' / 'missing'。 */
function ensureLink(linkPath, target) {
  const parent = dirname(linkPath)
  let current = null
  try {
    if (lstatSync(linkPath).isSymbolicLink()) current = readlinkSync(linkPath)
  } catch {
    current = null
  }
  if (current === target) return 'ok'
  if (CHECK_ONLY) return 'missing'
  mkdirSync(parent, { recursive: true })
  rmSync(linkPath, { recursive: true, force: true })
  symlinkSync(target, linkPath)
  return 'created'
}

if (!existsSync(DSH_ROOT)) {
  process.stderr.write(`dsh 检出不存在：${DSH_ROOT}\n`)
  process.exit(2)
}

const packages = scanPackages(DSH_ROOT)
if (packages.size === 0) {
  process.stderr.write(`在 ${DSH_ROOT} 下没有扫到任何工作区包，路径或快照结构变了\n`)
  process.exit(2)
}

const nodeModules = join(ENGINE_ROOT, 'node_modules')
const stats = { created: 0, ok: 0, missing: 0 }
const missing = []

for (const [name, dir] of [...packages].sort()) {
  const result = ensureLink(join(nodeModules, ...name.split('/')), dir)
  stats[result] += 1
  if (result === 'missing') missing.push(name)
}

// 本仓库自己的插件也进同一层，让 cordis.yml 用包名而不是相对路径引用它们。
const pluginsDir = join(ENGINE_ROOT, 'plugins')
const localPlugins = []
if (existsSync(pluginsDir)) {
  for (const entry of readdirSync(pluginsDir, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue
    const manifest = join(pluginsDir, entry.name, 'package.json')
    if (!existsSync(manifest)) continue
    const parsed = JSON.parse(readFileSync(manifest, 'utf8'))
    const result = ensureLink(join(nodeModules, ...parsed.name.split('/')), join(pluginsDir, entry.name))
    stats[result] += 1
    if (result === 'missing') missing.push(parsed.name)
    localPlugins.push(parsed.name)
  }
}

const snapshot = {
  dsh_root: DSH_ROOT,
  dsh_commit: (() => {
    try {
      const head = readFileSync(join(DSH_ROOT, '.git', 'HEAD'), 'utf8').trim()
      if (head.startsWith('ref: ')) {
        return readFileSync(join(DSH_ROOT, '.git', head.slice(5)), 'utf8').trim()
      }
      return head
    } catch {
      return null
    }
  })(),
  upstream_packages: packages.size,
  local_plugins: localPlugins.sort(),
}

if (CHECK_ONLY) {
  if (missing.length > 0) {
    process.stderr.write(`缺 ${missing.length} 个链接，先跑 node engine/scripts/link-dsh.mjs：\n  ${missing.slice(0, 10).join('\n  ')}\n`)
    process.exit(1)
  }
  process.stdout.write(`链接层完好：上游 ${packages.size} 个包 + 本地 ${localPlugins.length} 个插件\n`)
  process.exit(0)
}

writeFileSync(join(ENGINE_ROOT, 'dsh-link.json'), `${JSON.stringify(snapshot, null, 2)}\n`)
process.stdout.write(
  `链接层已重建：新建 ${stats.created}，已存在 ${stats.ok}；`
  + `上游 ${packages.size} 个包，本地 ${localPlugins.length} 个插件\n`
  + `dsh 检出 ${DSH_ROOT} @ ${snapshot.dsh_commit ?? '未知'}\n`,
)
