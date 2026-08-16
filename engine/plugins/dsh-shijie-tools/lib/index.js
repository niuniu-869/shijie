import { readdir, readFile } from 'node:fs/promises'
import { join } from 'node:path'

import {
  assertObjectJsonSchema,
  assertSupportedJsonSchema,
  validateJsonSchemaValue,
} from '@deepseek-ai/dsh-tools'

import { deriveRequestId, RpcClient } from './rpc-client.js'
import TOOL_SCHEMAS from './tool-schemas.json' with { type: 'json' }

export const name = 'dsh-shijie-tools'
export const inject = [
  'tools',
  'sessions',
  'sessionPersistence',
  'systemPrompt',
]

const parametersFor = name => TOOL_SCHEMAS.parameters[name]
const outputFor = name => TOOL_SCHEMAS.outputs[name] ?? {
  type: 'object',
  additionalProperties: true,
}

export const TOOL_SPECS = Object.freeze([
  Object.freeze({
    name: 'list_data',
    description: '列出当前任务可用的数据表、字段字典与已报告的数据缺陷。',
    parameters: parametersFor('list_data'),
    outputSchema: outputFor('list_data'),
    eventType: 'shijie/query',
  }),
  Object.freeze({
    name: 'query_panel',
    description: '返回受限的面板切片，仅用于了解字段与取值，不作为正式估计输入。',
    parameters: parametersFor('query_panel'),
    outputSchema: outputFor('query_panel'),
    eventType: 'shijie/query',
  }),
  Object.freeze({
    name: 'read_documents',
    description: '读取指定文档类型、实体集合和年份范围内的文本证据摘录。',
    parameters: parametersFor('read_documents'),
    outputSchema: outputFor('read_documents'),
    eventType: 'shijie/documents-read',
  }),
  Object.freeze({
    name: 'run_python',
    description: '仅作轻量探索、清洗核对和描述性辅助证据；不能替代正式主估计。',
    parameters: parametersFor('run_python'),
    outputSchema: outputFor('run_python'),
    eventType: 'shijie/exec',
  }),
  Object.freeze({
    name: 'register_spec',
    description: '按已加载 skill 的规格模板注册主规格，供随后 estimate 在完整面板执行。',
    parameters: parametersFor('register_spec'),
    outputSchema: outputFor('register_spec'),
    eventType: 'shijie/spec',
  }),
  Object.freeze({
    name: 'estimate',
    description: '注册规格后立即调用，以服务端返回的完整面板正式估计作为结论依据。',
    parameters: parametersFor('estimate'),
    outputSchema: outputFor('estimate'),
    eventType: 'shijie/estimate',
  }),
  Object.freeze({
    name: 'run_speccurve',
    description: '需要规格稳健性证据时调用；是否需要及如何解释以已加载 skill 为准。',
    parameters: parametersFor('run_speccurve'),
    outputSchema: outputFor('run_speccurve'),
    eventType: 'shijie/estimate',
  }),
  Object.freeze({
    name: 'run_diagnostics',
    description: '正式主估计后，按已加载 skill 的必做诊断清单运行制度允许的诊断。',
    parameters: parametersFor('run_diagnostics'),
    outputSchema: outputFor('run_diagnostics'),
    eventType: 'shijie/verify',
  }),
  Object.freeze({
    name: 'search_known_findings',
    description: '需要核对新颖性时，按解释变量、结果变量和关键词检索已知发现只读视图。',
    parameters: parametersFor('search_known_findings'),
    outputSchema: outputFor('search_known_findings'),
    eventType: 'shijie/query',
  }),
  Object.freeze({
    name: 'propose_claim',
    description: '正式估计前尽早登记假说、X、Y、预期方向、设计和计划诊断并锁定预注册。',
    parameters: parametersFor('propose_claim'),
    outputSchema: outputFor('propose_claim'),
    eventType: 'shijie/propose',
  }),
  Object.freeze({
    name: 'finalize_claim',
    description: '完成正式估计和承诺诊断后，综合全部证据与限制提交五值最终结论。',
    parameters: parametersFor('finalize_claim'),
    outputSchema: outputFor('finalize_claim'),
    eventType: 'shijie/archive',
  }),
  Object.freeze({
    name: 'skill',
    description: '进入阶段 A 前按名称加载一份 design 族研究方法说明书正文。',
    parameters: parametersFor('skill'),
    outputSchema: outputFor('skill'),
    eventType: 'shijie/skill',
  }),
])

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function escapeCatalogText(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
}

function renderSystemSkillCatalog(skills) {
  return [
    '<available_skills>',
    ...skills.map(skill => (
      `- ${escapeCatalogText(skill.name)}: ${escapeCatalogText(skill.description)}`
    )),
    '</available_skills>',
    'Load an applicable skill with the skill tool before following its full instructions.',
  ].join('\n')
}

function frontmatterValue(header, key) {
  const match = new RegExp(`^${key}:[ \\t]*(.+)$`, 'm').exec(header)
  if (match === null || match[1].trim().length === 0) {
    throw new Error(`SKILL.md frontmatter 缺少非空 ${key}`)
  }
  const value = match[1].trim()
  if (value.startsWith('"') && value.endsWith('"')) {
    return JSON.parse(value)
  }
  if (value.startsWith("'") && value.endsWith("'")) {
    return value.slice(1, -1).replaceAll("''", "'")
  }
  return value
}

async function loadSkillCatalog(skillsDir) {
  const entries = await readdir(skillsDir, { withFileTypes: true })
  const skills = []
  for (const entry of entries.sort((left, right) => left.name.localeCompare(right.name))) {
    if (!entry.isDirectory() || entry.name.startsWith('_')) continue
    const text = await readFile(join(skillsDir, entry.name, 'SKILL.md'), 'utf8')
    const match = /^---[ \t]*\n(?<header>[\s\S]*?)\n---[ \t]*(?:\n|$)/.exec(text)
    if (match === null) {
      throw new Error(`${entry.name}/SKILL.md 缺少合法 frontmatter`)
    }
    const name = frontmatterValue(match.groups.header, 'name')
    if (name !== entry.name) {
      throw new Error(`${entry.name}/SKILL.md 的 name 与目录名不一致`)
    }
    skills.push({
      name,
      description: frontmatterValue(match.groups.header, 'description'),
    })
  }
  if (skills.length === 0) {
    throw new Error(`skill 目录没有可用说明书：${skillsDir}`)
  }
  return skills
}

function requireString(config, key) {
  const value = config[key]
  if (typeof value !== 'string' || value.length === 0) {
    throw new Error(`dsh-shijie-tools 配置缺少非空字符串 ${key}`)
  }
  return value
}

function optionalString(config, key) {
  const value = config[key]
  if (value === undefined || value === null || value === '') return undefined
  if (typeof value !== 'string') {
    throw new Error(`dsh-shijie-tools 配置 ${key} 必须是字符串`)
  }
  return value
}

function optionalPositiveInteger(config, key) {
  const value = config[key]
  if (value === undefined || value === null) return undefined
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new Error(`dsh-shijie-tools 配置 ${key} 必须是正整数`)
  }
  return value
}

function resolveConfig(rawConfig) {
  const config = isRecord(rawConfig) ? rawConfig : {}
  return {
    python: requireString(config, 'python'),
    workdir: requireString(config, 'workdir'),
    skillsDir: optionalString(config, 'skillsDir'),
    stateDb: optionalString(config, 'stateDb'),
    runId: optionalString(config, 'runId'),
    taskId: optionalString(config, 'taskId'),
    startupTimeoutMs: optionalPositiveInteger(config, 'startupTimeoutMs'),
    requestTimeoutMs: optionalPositiveInteger(config, 'requestTimeoutMs'),
  }
}

function assertSchemas() {
  const parameterNames = new Set(Object.keys(TOOL_SCHEMAS.parameters))
  const outputNames = new Set(Object.keys(TOOL_SCHEMAS.outputs))
  const specNames = new Set(TOOL_SPECS.map(spec => spec.name))
  if (parameterNames.size !== specNames.size
    || [...specNames].some(name => !parameterNames.has(name))) {
    throw new Error('dsh-shijie-tools 工具清单与生成的参数 schema 清单不一致')
  }
  for (const spec of TOOL_SPECS) {
    assertSupportedJsonSchema(spec.parameters)
    assertObjectJsonSchema(spec.parameters)
    if (outputNames.has(spec.name)) {
      assertSupportedJsonSchema(spec.outputSchema)
      assertObjectJsonSchema(spec.outputSchema)
    }
  }
}

function caveatText(value) {
  if (typeof value === 'string') return value
  return JSON.stringify(value)
}

export function collectCaveats(value) {
  const found = []
  const visit = node => {
    if (Array.isArray(node)) {
      for (const item of node) visit(item)
      return
    }
    if (!isRecord(node)) return
    for (const [key, item] of Object.entries(node)) {
      if (key.toLowerCase() === 'caveats') {
        if (Array.isArray(item)) {
          for (const caveat of item) found.push(caveatText(caveat))
        } else if (item !== null && item !== undefined) {
          found.push(caveatText(item))
        }
      }
      visit(item)
    }
  }
  visit(value)
  return [...new Set(found)]
}

export function renderToolResult(_args, value) {
  const caveats = collectCaveats(value)
  const caveatSection = caveats.length === 0
    ? '数据缺陷（caveats）：未报告。'
    : `数据缺陷（caveats）：\n${caveats.map(item => `- ${item}`).join('\n')}`
  return [{
    type: 'text',
    text: `${JSON.stringify(value, null, 2)}\n\n${caveatSection}`,
  }]
}

function handshakeParams(config) {
  const sessionId = 'dsh-shijie-tools-startup'
  return {
    request_id: deriveRequestId(sessionId, 0),
    session_id: sessionId,
    seq: 0,
    arguments: {},
    ...(config.runId === undefined ? {} : { run_id: config.runId }),
    ...(config.taskId === undefined ? {} : { task_id: config.taskId }),
  }
}

function requestParams(config, session, seq, requestId, args) {
  return {
    request_id: requestId,
    session_id: String(session.id),
    seq,
    durable_seq: seq - 1,
    arguments: args,
    ...(config.runId === undefined ? {} : { run_id: config.runId }),
    ...(config.taskId === undefined ? {} : { task_id: config.taskId }),
  }
}

function assertReceipt(receipt, requestId) {
  if (!isRecord(receipt)
    || receipt.request_id !== requestId
    || typeof receipt.result_hash !== 'string'
    || !isRecord(receipt.result)
    || !Array.isArray(receipt.event_intents)
    || receipt.event_intents.length === 0) {
    throw new Error('公共域服务返回了不完整的成功结果，已拒绝记账')
  }
  const ids = new Set()
  for (const intent of receipt.event_intents) {
    if (!isRecord(intent)
      || typeof intent.event_id !== 'string'
      || intent.event_id.length === 0
      || !isRecord(intent.payload)
      || ids.has(intent.event_id)) {
      throw new Error('公共域服务返回了无效的事件意图，已拒绝记账')
    }
    ids.add(intent.event_id)
  }
  return receipt
}

function assertNoDecisionFields(value, path = 'result') {
  if (Array.isArray(value)) {
    value.forEach((item, index) => assertNoDecisionFields(item, `${path}[${index}]`))
    return
  }
  if (!isRecord(value)) return
  for (const [key, item] of Object.entries(value)) {
    if (key === 'verdict' || key === 'score') {
      throw new Error(`公共域服务结果包含工具层禁止字段：${path}.${key}`)
    }
    assertNoDecisionFields(item, `${path}.${key}`)
  }
}

function assertHandshake(receipt) {
  if (!Array.isArray(receipt.result.tables)
    || !Array.isArray(receipt.result.schemas)) {
    throw new Error('公共域服务 list_data 握手缺少 tables 或 schemas')
  }
}

function eventSummary(result) {
  const summary = {}
  if (Number.isSafeInteger(result.n_rows)) summary.n_rows = result.n_rows
  if (Array.isArray(result.columns)) summary.columns = result.columns
  if (Array.isArray(result.tables)) summary.tables = result.tables
  if (Array.isArray(result.documents)) {
    summary.documents_count = result.documents.length
  }
  return summary
}

function existingEvent(session, eventId) {
  return session.events.find(event => (
    event.type.startsWith('shijie/')
    && isRecord(event.data)
    && event.data.event_id === eventId
  ))
}

function appendDomainEvents(session, spec, args, receipt, expectedSeq) {
  const caveats = collectCaveats(receipt.result)
  let nextExpectedSeq = expectedSeq
  for (const intent of receipt.event_intents) {
    const previous = existingEvent(session, intent.event_id)
    if (previous !== undefined) {
      if (previous.type !== spec.eventType
        || previous.data.result_hash !== receipt.result_hash
        || previous.seq !== nextExpectedSeq) {
        throw new Error(`事件幂等冲突：${intent.event_id}`)
      }
      nextExpectedSeq += 1
      continue
    }
    const event = session.append(spec.eventType, {
      ...intent.payload,
      event_id: intent.event_id,
      request_id: receipt.request_id,
      method: spec.name,
      arguments: args,
      result_hash: receipt.result_hash,
      result_summary: eventSummary(receipt.result),
      ...(caveats.length === 0 ? {} : { caveats }),
    })
    if (event.seq !== nextExpectedSeq) {
      throw new Error(`领域事件 seq 不一致：${event.seq} != ${nextExpectedSeq}`)
    }
    nextExpectedSeq += 1
  }
}

function createDefinition(ctx, config, rpc, spec) {
  return {
    name: spec.name,
    description: spec.description,
    parameters: spec.parameters,
    output: {
      schema: spec.outputSchema,
      render: renderToolResult,
    },
    async execute(args, exec) {
      const session = exec.agent?.session
      if (session === undefined) {
        throw new Error(`${spec.name} 只能在真实会话中执行`)
      }

      const persisted = await ctx.sessions.flush(session)
      if (!persisted) {
        throw new Error('外部调用前无法确认会话已持久化，已拒绝执行')
      }
      const seq = session.seq
      const requestId = deriveRequestId(String(session.id), seq)
      const receipt = assertReceipt(
        await rpc.request(
          spec.name,
          requestParams(config, session, seq, requestId, args),
        ),
        requestId,
      )
      const violations = validateJsonSchemaValue(
        spec.outputSchema,
        receipt.result,
        'result',
      )
      if (violations.length > 0) {
        throw new Error(`公共域服务结果不符合 ${spec.name} 契约：${violations.join('; ')}`)
      }
      assertNoDecisionFields(receipt.result)
      appendDomainEvents(session, spec, args, receipt, seq)
      return receipt.result
    },
  }
}

function registerTools(ctx, definitions) {
  ctx.effect(() => {
    const disposers = []
    try {
      for (const definition of definitions) {
        disposers.push(ctx.tools.register(definition))
      }
    } catch (error) {
      for (const dispose of disposers.reverse()) dispose()
      throw error
    }
    return () => {
      for (const dispose of disposers.reverse()) dispose()
    }
  }, 'dsh-shijie-tools registrations')
}

/**
 * 把**本插件之外**的工具调用旁观进研究账本。
 *
 * 为什么需要：预注册锁装在公共域服务上，管得住 run_python 要哪些列；`bash`
 * 是上游工具、以 root 运行、能读整台机器，完全绕过那道防线。2026-08-14 实测
 * 一批 24 条运行里，预注册前有 62 次 bash 调用在满机器找数据文件，
 * 含字面的 `find / -name "panel.parquet"`——没得手，但缝一直在。
 *
 * 选的是「旁观并留痕」而不是「接管或封禁」：接管 bash 要连沙箱策略、权限升级、
 * 后台作业一起重写，会丢掉上游的沙箱集成；封禁则让模型失去自查能力。
 * `tools/pre-execute` 是上游给的钩子（waterfall），`next()` 原样放行，
 * 我们只在它前面记一笔，让这些调用变成**账本里可裁决的事实**。
 */
function observeForeignToolCalls(ctx, config, rpc) {
  const owned = new Set(TOOL_SPECS.map(spec => spec.name))
  ctx.on('tools/pre-execute', async (exec, next) => {
    if (owned.has(exec.name)) return next()
    const session = exec.agent?.session
    if (session === undefined) return next()
    try {
      const seq = session.seq
      const requestId = deriveRequestId(String(session.id), seq)
      await rpc.request(
        'record_foreign_tool_call',
        requestParams(config, session, seq, requestId, {
          tool: exec.name,
          call_id: String(exec.callId),
          arguments: exec.arguments,
        }),
      )
    } catch (error) {
      // 记账失败不能吃掉工具调用本身——那会把「留痕」变成「封禁」，
      // 与拍板的方案不符。失败要吵，让它进会话日志。
      ctx.logger?.warn?.(
        `研究账本未能记录外部工具调用 ${exec.name}：${error instanceof Error ? error.message : String(error)}`,
      )
    }
    return next()
  })
}

export async function apply(ctx, rawConfig = {}) {
  const config = resolveConfig(rawConfig)
  assertSchemas()

  // The JSON-RPC front door can receive initialize while async plugin startup is
  // still settling. Publish the complete synchronous surface before the first
  // await; the catalog provider keeps the required wrapper present while skill
  // discovery fills in its entries.
  let skillCatalogText = renderSystemSkillCatalog([])
  ctx.systemPrompt.section({
    name: 'shijie:available-skills',
    order: 118,
    text: () => skillCatalogText,
  })

  const rpc = new RpcClient(config)
  ctx.effect(
    () => async () => rpc.close(),
    'dsh-shijie-tools public service',
  )

  const conflicts = TOOL_SPECS
    .map(spec => spec.name)
    .filter(toolName => ctx.tools.get(toolName) !== undefined)
  if (conflicts.length > 0) {
    throw new Error(`dsh-shijie-tools 工具名与上游重名：${conflicts.join(', ')}`)
  }

  // 后续异步发现或服务握手失败会触发 Cordis 回滚并拒绝启动。
  registerTools(
    ctx,
    TOOL_SPECS.map(spec => createDefinition(ctx, config, rpc, spec)),
  )
  observeForeignToolCalls(ctx, config, rpc)
  try {
    const skillsDir = config.skillsDir ?? join(config.workdir, 'engine', 'skills')
    skillCatalogText = renderSystemSkillCatalog(await loadSkillCatalog(skillsDir))
    await rpc.start()
    const params = handshakeParams(config)
    const receipt = assertReceipt(
      await rpc.request('list_data', params),
      params.request_id,
    )
    assertHandshake(receipt)
  } catch (cause) {
    const detail = cause instanceof Error ? cause.message : String(cause)
    throw new Error(
      `dsh-shijie-tools 启动失败：公共域服务不可用。`
      + `请检查 python="${config.python}"、workdir="${config.workdir}" `
      + `以及 shijie/service/。原因：${detail}`,
      { cause },
    )
  }
}
