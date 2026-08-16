import z from '@deepseek-ai/schemastery'
import { readdirSync } from 'node:fs'
import {
  link,
  mkdir,
  open,
  readFile,
  readdir,
  realpath,
  rm,
  stat,
} from 'node:fs/promises'
import { createHash, randomBytes } from 'node:crypto'
import { dirname, join, resolve } from 'node:path'
import {
  DEFAULT_PREPARED_SESSION_CACHE_SIZE,
  DEFAULT_WRITE_BATCH_MAX_DELAY_MS,
  MAX_WRITE_BATCH_DELAY_MS,
  PersistenceCoordinator,
  SessionPersistence,
  SessionPersistenceRevision,
} from '@deepseek-ai/dsh-session-persistence'
import { canonicalize } from '../../../canonical/canonical.mjs'

/** @typedef {import('cordis').Context} Context */
/** @typedef {import('@deepseek-ai/dsh-session').SessionEvent} SessionEvent */
/** @typedef {import('@deepseek-ai/dsh-session').SessionHeader} SessionHeader */
/** @typedef {import('@deepseek-ai/dsh-session').SessionId} SessionId */
/**
 * @typedef {object} LedgerConfig
 * @property {string} root
 * @property {false=} packChunks
 * @property {'none'=} compression
 * @property {number=} preparedSessionCacheSize
 * @property {number=} writeBatchMaxDelayMs
 */
/**
 * @typedef {object} LedgerTornMarker
 * @property {number} truncateTo
 * @property {number} observedSize
 * @property {number} discardedByteLength
 * @property {string} discardedBytesSha256
 * @property {'torn-tail'} reason
 * @property {SessionEvent[]} recoveredEvents
 */

const LEDGER_VERSION = 1
const HASH_ALGORITHM = 'sha256'
const LOG_NAME = 'session.jsonl'
const REPAIR_EVENT_TYPE = 'shijie/ledger-repair'
const EVENT_KEYS = ['type', 'seq', 'time', 'data', 'surfaceOp', 'sourceEventSeqs']
const HEADER_KEYS = [
  'version',
  'id',
  'createdAt',
  'cwd',
  'parentSession',
  'seedLength',
  'origin',
  'delegationDepth',
]
const HASH_KEYS = ['alg', 'entry_hash', 'event_hash', 'prev_hash', 'v']
const HEADER_LEDGER_KEYS = ['alg', 'genesis_hash', 'header_hash', 'v']
const HEX_SHA256 = /^[0-9a-f]{64}$/

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function hasExactKeys(record, expected) {
  const actual = Object.keys(record).sort()
  const sortedExpected = [...expected].sort()
  return actual.length === sortedExpected.length
    && actual.every((key, index) => key === sortedExpected[index])
}

function sha256Canonical(value) {
  return createHash(HASH_ALGORITHM).update(canonicalize(value), 'utf8').digest('hex')
}

function sha256Bytes(value) {
  return createHash(HASH_ALGORITHM).update(value).digest('hex')
}

function genesisMaterial(headerHash) {
  return {
    alg: HASH_ALGORITHM,
    header_hash: headerHash,
    kind: 'genesis',
    v: LEDGER_VERSION,
  }
}

function entryMaterial(headerHash, genesisHash, event, hashes) {
  return {
    alg: HASH_ALGORITHM,
    event_hash: hashes.event_hash,
    genesis_hash: genesisHash,
    header_hash: headerHash,
    kind: 'entry',
    prev_hash: hashes.prev_hash,
    seq: event.seq,
    v: LEDGER_VERSION,
  }
}

/** @param {SessionHeader} meta @returns {SessionHeader} */
function normalizeMeta(meta) {
  return {
    version: meta.version,
    id: meta.id,
    createdAt: meta.createdAt,
    ...(meta.cwd !== undefined ? { cwd: meta.cwd } : {}),
    ...(meta.parentSession !== undefined ? { parentSession: meta.parentSession } : {}),
    ...(meta.seedLength !== undefined ? { seedLength: meta.seedLength } : {}),
    ...(meta.origin !== undefined ? { origin: meta.origin } : {}),
    delegationDepth: meta.delegationDepth ?? 0,
  }
}

function assertHeaderMeta(meta) {
  if (meta.version !== 0) throw new Error(`session header version must be 0, got ${String(meta.version)}`)
  if (typeof meta.id !== 'string' || meta.id.length === 0) throw new Error('session header id must be a non-empty string')
  if (!Number.isSafeInteger(meta.createdAt) || meta.createdAt < 0) {
    throw new Error('session header createdAt must be a non-negative safe integer')
  }
  if (meta.cwd !== undefined && typeof meta.cwd !== 'string') throw new Error('session header cwd must be a string')
  if (meta.parentSession !== undefined && typeof meta.parentSession !== 'string') {
    throw new Error('session header parentSession must be a string')
  }
  if (meta.seedLength !== undefined && (!Number.isSafeInteger(meta.seedLength) || meta.seedLength < 0)) {
    throw new Error('session header seedLength must be a non-negative safe integer')
  }
  if (meta.origin !== undefined && meta.origin !== 'subagent') throw new Error('session header origin must be "subagent"')
  if (!Number.isSafeInteger(meta.delegationDepth) || meta.delegationDepth < 0) {
    throw new Error('session header delegationDepth must be a non-negative safe integer')
  }
}

function headerState(meta) {
  const normalized = normalizeMeta(meta)
  assertHeaderMeta(normalized)
  const headerHash = sha256Canonical(normalized)
  const genesisHash = sha256Canonical(genesisMaterial(headerHash))
  return { meta: normalized, headerHash, genesisHash }
}

/** @param {SessionHeader} meta */
function toHeaderRecord(meta) {
  const state = headerState(meta)
  return {
    type: 'session',
    ...state.meta,
    ledger: {
      alg: HASH_ALGORITHM,
      genesis_hash: state.genesisHash,
      header_hash: state.headerHash,
      v: LEDGER_VERSION,
    },
  }
}

function parseHeaderRecord(record) {
  if (!isRecord(record)) throw new Error('first line is not a JSON object')
  const allowed = ['type', 'ledger', ...HEADER_KEYS]
  if (Object.keys(record).some(key => !allowed.includes(key))) {
    throw new Error('session header contains an unknown physical field')
  }
  if (record.type !== 'session' || !isRecord(record.ledger)) {
    throw new Error('first line is not a ledger session header')
  }
  if (!hasExactKeys(record.ledger, HEADER_LEDGER_KEYS)) {
    throw new Error('session header ledger metadata has invalid keys')
  }
  const meta = {}
  for (const key of HEADER_KEYS) {
    if (Object.hasOwn(record, key)) meta[key] = record[key]
  }
  const state = headerState(meta)
  const ledger = record.ledger
  if (ledger.v !== LEDGER_VERSION || ledger.alg !== HASH_ALGORITHM) {
    throw new Error('session header ledger algorithm/version mismatch')
  }
  if (!HEX_SHA256.test(ledger.header_hash) || ledger.header_hash !== state.headerHash) {
    throw new Error('session header_hash mismatch')
  }
  if (!HEX_SHA256.test(ledger.genesis_hash) || ledger.genesis_hash !== state.genesisHash) {
    throw new Error('session genesis_hash mismatch')
  }
  return state
}

/** @param {unknown} event @returns {asserts event is SessionEvent} */
function assertEventEnvelope(event) {
  if (!isRecord(event)) throw new Error('logical event is not a JSON object')
  if (Object.keys(event).some(key => !EVENT_KEYS.includes(key))) {
    throw new Error(`session event at seq ${String(event.seq)} has an invalid envelope key`)
  }
  if (typeof event.type !== 'string' || event.type.length === 0
    || !Number.isSafeInteger(event.seq) || event.seq < 0
    || !Number.isSafeInteger(event.time)
    || !Object.hasOwn(event, 'data')) {
    throw new Error(`session event at seq ${String(event.seq)} has an invalid envelope`)
  }
}

function eventProjection(event) {
  assertEventEnvelope(event)
  const projection = {}
  for (const key of EVENT_KEYS) {
    if (Object.hasOwn(event, key)) projection[key] = event[key]
  }
  return projection
}

/**
 * @param {SessionEvent} event
 * @param {{headerHash: string, genesisHash: string, prevHash: string}} chain
 */
function encodeEventRecord(event, chain) {
  const projection = eventProjection(event)
  const hashes = {
    event_hash: sha256Canonical(event),
    prev_hash: chain.prevHash,
  }
  hashes.entry_hash = sha256Canonical(
    entryMaterial(chain.headerHash, chain.genesisHash, event, hashes),
  )
  return {
    record: {
      ...projection,
      e: event,
      h: {
        alg: HASH_ALGORITHM,
        entry_hash: hashes.entry_hash,
        event_hash: hashes.event_hash,
        prev_hash: hashes.prev_hash,
        v: LEDGER_VERSION,
      },
    },
    entryHash: hashes.entry_hash,
  }
}

function decodeEventRecord(record, expectedSeq, chain) {
  if (!isRecord(record) || !isRecord(record.e) || !isRecord(record.h)) {
    throw new Error(`physical event row for seq ${expectedSeq} has an invalid shape`)
  }
  const projection = {}
  for (const [key, value] of Object.entries(record)) {
    if (key === 'e' || key === 'h') continue
    if (!EVENT_KEYS.includes(key)) {
      throw new Error(`physical event row for seq ${expectedSeq} contains an unknown field`)
    }
    projection[key] = value
  }
  const event = record.e
  assertEventEnvelope(event)
  if (event.seq !== expectedSeq) {
    throw new Error(`seq gap in committed region: expected ${expectedSeq}, got ${String(event.seq)}`)
  }
  if (canonicalize(projection) !== canonicalize(event)) {
    throw new Error(`physical event projection mismatch at seq ${expectedSeq}`)
  }
  if (!hasExactKeys(record.h, HASH_KEYS)) {
    throw new Error(`hash material has invalid keys at seq ${expectedSeq}`)
  }
  const hashes = record.h
  if (hashes.v !== LEDGER_VERSION || hashes.alg !== HASH_ALGORITHM) {
    throw new Error(`hash algorithm/version mismatch at seq ${expectedSeq}`)
  }
  for (const key of ['event_hash', 'prev_hash', 'entry_hash']) {
    if (!HEX_SHA256.test(hashes[key])) throw new Error(`${key} is malformed at seq ${expectedSeq}`)
  }
  const eventHash = sha256Canonical(event)
  if (hashes.event_hash !== eventHash) throw new Error(`event_hash mismatch at seq ${expectedSeq}`)
  if (hashes.prev_hash !== chain.prevHash) throw new Error(`prev_hash mismatch at seq ${expectedSeq}`)
  const entryHash = sha256Canonical(entryMaterial(
    chain.headerHash,
    chain.genesisHash,
    event,
    { event_hash: eventHash, prev_hash: chain.prevHash },
  ))
  if (hashes.entry_hash !== entryHash) throw new Error(`entry_hash mismatch at seq ${expectedSeq}`)
  return { event, entryHash }
}

function parseCanonicalLine(bytes, subject) {
  let text
  let record
  try {
    text = bytes.toString('utf8')
    record = JSON.parse(text)
  } catch (error) {
    throw new Error(`${subject} is not valid UTF-8 JSON`, { cause: error })
  }
  if (canonicalize(record) !== text) throw new Error(`${subject} is not in canonical physical form`)
  return record
}

function encodeSegment(raw) {
  if (raw.length === 0) throw new Error('cannot encode an empty path segment')
  if (raw === '.') return '~002E'
  if (raw === '..') return '~002E~002E'
  let output = ''
  for (let index = 0; index < raw.length; index += 1) {
    const code = raw.charCodeAt(index)
    const char = String.fromCharCode(code)
    output += char !== '~' && /^[A-Za-z0-9._-]$/.test(char)
      ? char
      : `~${code.toString(16).toUpperCase().padStart(4, '0')}`
  }
  return output
}

function projectKey(cwd) {
  if (cwd.length === 0) throw new Error('cannot encode an empty project path')
  let readable = ''
  let separatorRun = false
  for (let index = 0; index < cwd.length; index += 1) {
    const code = cwd.charCodeAt(index)
    const char = String.fromCharCode(code)
    if (char === '/' || char === '\\' || char === ':') {
      if (!separatorRun) readable += '-'
      separatorRun = true
    } else if (char !== '~' && /^[A-Za-z0-9._-]$/.test(char)) {
      readable += char
      separatorRun = false
    } else {
      readable += `~${code.toString(16).toUpperCase().padStart(4, '0')}`
      separatorRun = false
    }
  }
  return `--${(readable.replace(/^-+/, '') || 'root').slice(0, 251)}--`
}

function projectDir(root, cwd) {
  return cwd === undefined ? join(root, '_no-cwd') : join(root, projectKey(cwd))
}

function sessionDir(root, cwd, id) {
  return join(projectDir(root, cwd), encodeSegment(id))
}

function logPath(root, cwd, id) {
  return join(sessionDir(root, cwd, id), LOG_NAME)
}

function isENOENT(error) {
  return error?.code === 'ENOENT'
}

function fileRevision(identity) {
  return SessionPersistenceRevision([
    identity.dev,
    identity.ino,
    identity.size,
    identity.mtimeNs,
    identity.ctimeNs,
  ].join(':'))
}

function encodeRows(events, state, startingPrev) {
  let prevHash = startingPrev
  const lines = []
  for (const event of events) {
    const encoded = encodeEventRecord(event, {
      headerHash: state.headerHash,
      genesisHash: state.genesisHash,
      prevHash,
    })
    lines.push(canonicalize(encoded.record))
    prevHash = encoded.entryHash
  }
  return { content: `${lines.join('\n')}\n`, entryHash: prevHash }
}

/**
 * @param {Buffer} buffer
 * @param {string} path
 * @param {SessionId=} expectedId
 */
function scanBuffer(buffer, path, expectedId) {
  const headerEnd = buffer.indexOf(0x0a)
  if (headerEnd === -1) throw new Error(`empty or header-less ledger log ${JSON.stringify(path)}`)
  const headerBytes = buffer.subarray(0, headerEnd)
  const headerRecord = parseCanonicalLine(headerBytes, 'session header')
  const state = parseHeaderRecord(headerRecord)
  if (expectedId !== undefined && state.meta.id !== expectedId) {
    throw new Error(`requested id ${JSON.stringify(expectedId)} does not match header id ${JSON.stringify(state.meta.id)}`)
  }

  const events = []
  let prevHash = state.genesisHash
  let cursor = headerEnd + 1
  let committedBytes = cursor
  while (cursor < buffer.length) {
    const newline = buffer.indexOf(0x0a, cursor)
    if (newline === -1) break
    if (newline === cursor) throw new Error(`empty committed physical row at seq ${events.length}`)
    const record = parseCanonicalLine(
      buffer.subarray(cursor, newline),
      `physical event row for seq ${events.length}`,
    )
    const decoded = decodeEventRecord(record, events.length, {
      headerHash: state.headerHash,
      genesisHash: state.genesisHash,
      prevHash,
    })
    events.push(decoded.event)
    prevHash = decoded.entryHash
    cursor = newline + 1
    committedBytes = cursor
  }

  let tornMarker
  if (committedBytes < buffer.length) {
    const discarded = buffer.subarray(committedBytes)
    const recoveredEvents = []
    try {
      const record = parseCanonicalLine(discarded, `recoverable physical event row for seq ${events.length}`)
      const decoded = decodeEventRecord(record, events.length, {
        headerHash: state.headerHash,
        genesisHash: state.genesisHash,
        prevHash,
      })
      events.push(decoded.event)
      recoveredEvents.push(decoded.event)
      prevHash = decoded.entryHash
    } catch {
      // A fragment that is not one complete canonical row is discarded as torn bytes.
    }
    tornMarker = {
      discardedByteLength: discarded.length,
      discardedBytesSha256: sha256Bytes(discarded),
      observedSize: buffer.length,
      reason: 'torn-tail',
      recoveredEvents,
      truncateTo: committedBytes,
    }
  }

  return {
    meta: state.meta,
    events,
    tornMarker,
    committedBytes,
    fileSize: buffer.length,
    headerHash: state.headerHash,
    genesisHash: state.genesisHash,
    entryHash: prevHash,
  }
}

export class SessionPersistenceLedger extends SessionPersistence {
  static inject = ['sessions']

  static Config = z.object({
    root: z.string().required(),
    packChunks: z.const(false).default(false),
    compression: z.const('none').default('none'),
    preparedSessionCacheSize: z.number().step(1).min(1).default(DEFAULT_PREPARED_SESSION_CACHE_SIZE),
    writeBatchMaxDelayMs: z.number().step(1).min(1).max(MAX_WRITE_BATCH_DELAY_MS)
      .default(DEFAULT_WRITE_BATCH_MAX_DELAY_MS),
  })

  name = 'dsh-shijie-ledger'

  /** @param {Context} ctx @param {LedgerConfig} config */
  constructor(ctx, config) {
    super(ctx)
    if (config.packChunks !== undefined && config.packChunks !== false) {
      throw new Error('dsh-shijie-ledger requires packChunks: false')
    }
    if (config.compression !== undefined && config.compression !== 'none') {
      throw new Error("dsh-shijie-ledger requires compression: 'none'")
    }
    this.root = resolve(config.root)
    this.assertUsableRoot()
    this.coordinator = new PersistenceCoordinator(ctx, this, {
      preparedSessionCacheSize: config.preparedSessionCacheSize ?? DEFAULT_PREPARED_SESSION_CACHE_SIZE,
      writeBatchMaxDelayMs: config.writeBatchMaxDelayMs ?? DEFAULT_WRITE_BATCH_MAX_DELAY_MS,
    })
  }

  locate(meta) {
    return { kind: 'shijie-ledger-jsonl', path: logPath(this.root, meta.cwd, meta.id) }
  }

  create(meta) {
    return this.coordinator.create(meta)
  }

  append(id, events) {
    return this.coordinator.append(id, events)
  }

  prepare(id, signal) {
    return this.coordinator.prepare(id, signal)
  }

  load(id) {
    return this.coordinator.load(id)
  }

  inspect(id, signal) {
    return this.coordinator.inspect(id, signal)
  }

  readFrom(id, fromSeq, signal) {
    return this.coordinator.readFrom(id, fromSeq, signal)
  }

  async loadStored(id, signal) {
    signal?.throwIfAborted()
    const path = await this.findLog(id, signal)
    if (path === undefined) return undefined
    return this.readPrefix(path, id, signal)
  }

  async readStoredRevision(id, signal) {
    signal?.throwIfAborted()
    const path = await this.findLog(id, signal)
    if (path === undefined) return undefined
    try {
      const identity = await stat(path, { bigint: true })
      signal?.throwIfAborted()
      return fileRevision(identity)
    } catch (error) {
      signal?.throwIfAborted()
      if (isENOENT(error)) return undefined
      throw error
    }
  }

  async appendBatch(meta, events, isMaterialized) {
    if (isMaterialized) await this.appendLogicalEvents(meta, events)
    else await this.materialize(meta, events)
  }

  async commitRepair(meta, tornMarker, closers) {
    if (tornMarker === undefined) {
      if (closers.length > 0) await this.appendLogicalEvents(meta, closers)
      return
    }

    const path = logPath(this.root, meta.cwd, meta.id)
    const current = await readFile(path)
    if (current.length !== tornMarker.observedSize) {
      throw new Error(`ledger changed before repair for session ${JSON.stringify(meta.id)}`)
    }
    const discarded = current.subarray(tornMarker.truncateTo)
    if (discarded.length !== tornMarker.discardedByteLength
      || sha256Bytes(discarded) !== tornMarker.discardedBytesSha256) {
      throw new Error(`torn bytes changed before repair for session ${JSON.stringify(meta.id)}`)
    }
    await this.truncateSynced(path, tornMarker.truncateTo)

    const baseBuffer = await readFile(path)
    const base = scanBuffer(baseBuffer, path, meta.id)
    if (base.tornMarker !== undefined) throw new Error('repair truncation did not produce a complete prefix')
    const recovered = tornMarker.recoveredEvents.map(event => structuredClone(event))
    for (const [index, event] of recovered.entries()) {
      if (event.seq !== base.events.length + index) {
        throw new Error(`recovered event seq mismatch at index ${index}`)
      }
    }
    const repairSeq = base.events.length + recovered.length
    if (closers.length > 0 && closers[0].seq !== repairSeq) {
      throw new Error(`repair closer seq mismatch: expected ${repairSeq}, got ${String(closers[0].seq)}`)
    }
    const previousEvent = recovered.at(-1) ?? base.events.at(-1)
    const repairEvent = {
      type: REPAIR_EVENT_TYPE,
      seq: repairSeq,
      time: previousEvent?.time ?? base.meta.createdAt,
      data: {
        discardedByteLength: tornMarker.discardedByteLength,
        discardedBytesSha256: tornMarker.discardedBytesSha256,
        reason: tornMarker.reason,
        recoveredEventCount: recovered.length,
        truncateOffset: tornMarker.truncateTo,
      },
    }
    const shiftedClosers = closers.map(event => ({ ...structuredClone(event), seq: event.seq + 1 }))
    await this.appendAtVerifiedPrefix(
      path,
      base,
      [...recovered, repairEvent, ...shiftedClosers],
    )
  }

  async list(signal) {
    return (await this.listArtifacts(signal)).map(artifact => artifact.header)
  }

  async listSnapshots(signal) {
    const snapshots = []
    for (const artifact of await this.listArtifacts(signal)) {
      signal?.throwIfAborted()
      try {
        snapshots.push({
          header: artifact.header,
          revision: fileRevision(await stat(artifact.path, { bigint: true })),
        })
      } catch (error) {
        signal?.throwIfAborted()
        if (!isENOENT(error)) throw error
      }
    }
    return snapshots
  }

  async readPrefix(path, expectedId, signal) {
    for (;;) {
      signal?.throwIfAborted()
      const before = fileRevision(await stat(path, { bigint: true }))
      const buffer = await readFile(path, { signal })
      signal?.throwIfAborted()
      const identity = await stat(path, { bigint: true })
      const after = fileRevision(identity)
      if (before !== after) continue
      const scanned = scanBuffer(buffer, path, expectedId)
      await this.assertStoredIdentity(path, scanned.meta, expectedId, signal)
      return {
        meta: scanned.meta,
        events: scanned.events,
        revision: after,
        ...(scanned.tornMarker !== undefined ? { tornMarker: scanned.tornMarker } : {}),
      }
    }
  }

  async materialize(meta, events) {
    const state = headerState(meta)
    if (events.length === 0) throw new Error('cannot materialize a ledger without its first event batch')
    if (events[0].seq !== 0) throw new Error(`first materialized event must have seq 0, got ${String(events[0].seq)}`)
    const header = `${canonicalize(toHeaderRecord(state.meta))}\n`
    const rows = encodeRows(events, state, state.genesisHash)
    const content = Buffer.from(header + rows.content, 'utf8')
    const project = projectDir(this.root, state.meta.cwd)
    const dir = sessionDir(this.root, state.meta.cwd, state.meta.id)
    const finalPath = logPath(this.root, state.meta.cwd, state.meta.id)

    await mkdir(this.root, { recursive: true, mode: 0o700 })
    await this.syncDirectory(dirname(this.root))
    await mkdir(project, { recursive: true, mode: 0o700 })
    await this.syncDirectory(this.root)
    await mkdir(dir, { recursive: true, mode: 0o700 })
    await this.syncDirectory(project)

    const tmp = `${finalPath}.tmp-${process.pid}-${randomBytes(12).toString('hex')}`
    const handle = await open(tmp, 'wx', 0o600)
    try {
      await handle.writeFile(content)
      await handle.sync()
    } finally {
      await handle.close()
    }

    let published = false
    try {
      await link(tmp, finalPath)
      published = true
      await this.syncDirectory(dir)
    } catch (error) {
      if (error?.code === 'EEXIST') {
        throw new Error(`session ${JSON.stringify(state.meta.id)} already has a persisted ledger`, { cause: error })
      }
      throw error
    } finally {
      try {
        await rm(tmp, { force: true })
      } catch {
        if (!published) throw new Error(`failed to remove unpublished temporary ledger ${JSON.stringify(tmp)}`)
      }
    }
  }

  async appendLogicalEvents(meta, events) {
    const path = logPath(this.root, meta.cwd, meta.id)
    const buffer = await readFile(path)
    const prefix = scanBuffer(buffer, path, meta.id)
    if (prefix.tornMarker !== undefined) {
      throw new Error(`session ${JSON.stringify(meta.id)} has a torn tail; load it before appending`)
    }
    if (canonicalize(prefix.meta) !== canonicalize(normalizeMeta(meta))) {
      throw new Error(`session ${JSON.stringify(meta.id)} header changed before append`)
    }
    await this.appendAtVerifiedPrefix(path, prefix, events)
  }

  async appendAtVerifiedPrefix(path, prefix, events) {
    if (events.length === 0) return
    for (const [index, event] of events.entries()) {
      const expected = prefix.events.length + index
      if (event.seq !== expected) {
        throw new Error(`append seq mismatch: expected ${expected}, got ${String(event.seq)}`)
      }
    }
    const state = {
      meta: prefix.meta,
      headerHash: prefix.headerHash,
      genesisHash: prefix.genesisHash,
    }
    const encoded = encodeRows(events, state, prefix.entryHash)
    await this.appendSynced(path, Buffer.from(encoded.content, 'utf8'), prefix.fileSize)
  }

  async appendSynced(path, content, expectedSize) {
    const handle = await open(path, 'a')
    let closed = false
    const closeHandle = async () => {
      if (closed) return
      closed = true
      await handle.close()
    }
    let before
    try {
      before = (await handle.stat()).size
      if (before !== expectedSize) {
        throw new Error(`ledger changed concurrently before append: expected ${expectedSize} bytes, found ${before}`)
      }
      try {
        await handle.writeFile(content)
        await handle.sync()
      } catch (error) {
        await closeHandle()
        await this.truncateSynced(path, before)
        throw error
      }
    } finally {
      await closeHandle()
    }
  }

  async truncateSynced(path, size) {
    const handle = await open(path, 'r+')
    try {
      await handle.truncate(size)
      await handle.sync()
    } finally {
      await handle.close()
    }
  }

  async syncDirectory(path) {
    const handle = await open(path, 'r')
    try {
      await handle.sync()
    } finally {
      await handle.close()
    }
  }

  async findLog(id, signal) {
    const matches = []
    for (const project of await this.listProjectDirs(signal)) {
      signal?.throwIfAborted()
      const path = join(project, encodeSegment(id), LOG_NAME)
      if (await this.exists(path)) matches.push(path)
    }
    if (matches.length > 1) {
      throw new Error(`duplicate ledger session id ${JSON.stringify(id)} appears in multiple project directories`)
    }
    return matches[0]
  }

  async listArtifacts(signal) {
    const artifacts = []
    const ids = new Set()
    for (const project of await this.listProjectDirs(signal)) {
      signal?.throwIfAborted()
      for (const entry of await readdir(project, { withFileTypes: true })) {
        signal?.throwIfAborted()
        if (!entry.isDirectory()) continue
        const path = join(project, entry.name, LOG_NAME)
        if (!await this.exists(path)) continue
        const first = await this.readFirstLine(path, signal)
        if (first === undefined) continue
        const record = parseCanonicalLine(Buffer.from(first, 'utf8'), 'session header')
        const header = parseHeaderRecord(record).meta
        await this.assertStoredIdentity(path, header, undefined, signal)
        if (ids.has(header.id)) {
          throw new Error(`duplicate ledger session id ${JSON.stringify(header.id)} appears in multiple project directories`)
        }
        ids.add(header.id)
        artifacts.push({ header, path })
      }
    }
    return artifacts
  }

  async listProjectDirs(signal) {
    try {
      signal?.throwIfAborted()
      const entries = await readdir(this.root, { withFileTypes: true })
      signal?.throwIfAborted()
      return entries.filter(entry => entry.isDirectory()).map(entry => join(this.root, entry.name))
    } catch (error) {
      if (isENOENT(error)) return []
      throw error
    }
  }

  async readFirstLine(path, signal) {
    signal?.throwIfAborted()
    const handle = await open(path, 'r')
    try {
      const chunks = []
      const buffer = Buffer.alloc(8192)
      for (;;) {
        signal?.throwIfAborted()
        const { bytesRead } = await handle.read(buffer, 0, buffer.length, null)
        if (bytesRead === 0) return undefined
        const slice = buffer.subarray(0, bytesRead)
        const newline = slice.indexOf(0x0a)
        if (newline !== -1) {
          chunks.push(slice.subarray(0, newline))
          return Buffer.concat(chunks).toString('utf8')
        }
        chunks.push(Buffer.from(slice))
      }
    } finally {
      await handle.close()
    }
  }

  async assertStoredIdentity(path, meta, expectedId, signal) {
    signal?.throwIfAborted()
    if (expectedId !== undefined && meta.id !== expectedId) {
      throw new Error(`requested id ${JSON.stringify(expectedId)} does not match header id ${JSON.stringify(meta.id)}`)
    }
    const expectedPath = logPath(this.root, meta.cwd, meta.id)
    if (path === expectedPath) return
    try {
      const [actual, expected] = await Promise.all([realpath(path), realpath(expectedPath)])
      if (actual !== expected) throw new Error(`header identifies a different ledger path: ${JSON.stringify(expectedPath)}`)
    } catch (error) {
      if (isENOENT(error)) throw new Error(`header identifies a missing ledger path: ${JSON.stringify(expectedPath)}`)
      throw error
    }
  }

  async exists(path) {
    try {
      const handle = await open(path, 'r')
      await handle.close()
      return true
    } catch (error) {
      if (isENOENT(error)) return false
      throw error
    }
  }

  assertUsableRoot() {
    try {
      readdirSync(this.root)
    } catch (error) {
      if (!isENOENT(error)) throw error
    }
  }
}

export const name = 'dsh-shijie-ledger'
export default SessionPersistenceLedger
