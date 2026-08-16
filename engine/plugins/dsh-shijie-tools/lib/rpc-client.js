import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { createInterface } from 'node:readline'

const DEFAULT_STARTUP_TIMEOUT_MS = 120_000
// 必须大于沙箱执行上限（RunLimits.max_exec_seconds=300s）。这个值更小的时候，
// 任何跑过它的 run_python 会先把 RPC 打超时，插件随即重启公共域服务、另建 run
// 目录，这条运行的预注册与规格状态全部丢失。见 tests/test_config_timeout_ordering.py。
const DEFAULT_REQUEST_TIMEOUT_MS = 360_000
const STDERR_TAIL_LINES = 40

export class RpcTransportError extends Error {
  constructor(message, options = {}) {
    super(message, options)
    this.name = 'RpcTransportError'
  }
}

export class RpcApplicationError extends Error {
  constructor(error) {
    const data = isRecord(error?.data) ? error.data : {}
    const details = isRecord(data.details) ? data.details : {}
    const reason = typeof details.reason === 'string' ? ` (${details.reason})` : ''
    super(`公共域服务拒绝请求：${String(error?.message ?? 'unknown error')}${reason}`)
    this.name = 'RpcApplicationError'
    this.code = error?.code
    this.data = data
    this.retryWithSameRequestId = data.retry_with_same_request_id === true
  }
}

/**
 * 同一条已落盘调用在崩溃恢复后必须得到同一个键，公共域服务才能从
 * inbox/outbox 返回第一次提交的完整结果，而不是再次执行产生重复副作用。
 */
export function deriveRequestId(sessionId, seq) {
  if (typeof sessionId !== 'string' || sessionId.length === 0) {
    throw new TypeError('sessionId 必须是非空字符串')
  }
  if (!Number.isSafeInteger(seq) || seq < 0) {
    throw new TypeError('seq 必须是非负安全整数')
  }
  const digest = createHash('sha256')
    .update('rpc-public-v1\0', 'utf8')
    .update(sessionId, 'utf8')
    .update('\0', 'utf8')
    .update(String(seq), 'utf8')
    .digest('hex')
  return `rq_${digest}`
}

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function positiveInteger(value, fallback) {
  return Number.isSafeInteger(value) && value > 0 ? value : fallback
}

function delay(ms) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

export class RpcClient {
  constructor(config) {
    this.config = {
      python: config.python,
      workdir: config.workdir,
      stateDb: config.stateDb,
      startupTimeoutMs: positiveInteger(
        config.startupTimeoutMs,
        DEFAULT_STARTUP_TIMEOUT_MS,
      ),
      requestTimeoutMs: positiveInteger(
        config.requestTimeoutMs,
        DEFAULT_REQUEST_TIMEOUT_MS,
      ),
    }
    this.child = null
    this.starting = null
    this.closing = false
    this.pending = new Map()
    this.readers = new WeakMap()
    this.stderrTail = []
  }

  async start() {
    if (this.closing) throw new RpcTransportError('RPC 客户端正在关闭')
    if (this.child !== null && this.child.exitCode === null) return
    if (this.starting !== null) return this.starting
    const starting = this.#spawnAndWait()
    this.starting = starting
    try {
      await starting
    } finally {
      if (this.starting === starting) this.starting = null
    }
  }

  async request(method, params) {
    let lastError
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        await this.start()
        return await this.#sendOnce(method, params)
      } catch (error) {
        lastError = error
        const retryable = error instanceof RpcTransportError
          || (error instanceof RpcApplicationError && error.retryWithSameRequestId)
        if (!retryable || attempt === 1 || this.closing) throw error
        if (error instanceof RpcTransportError) await this.#restart()
      }
    }
    throw lastError
  }

  async close() {
    if (this.closing) return
    this.closing = true
    const child = this.child
    this.child = null
    if (child === null) return
    if (child.exitCode !== null) {
      const readers = this.readers.get(child)
      readers?.stdout.close()
      readers?.stderr.close()
      return
    }

    const closed = new Promise(resolve => child.once('exit', resolve))
    child.stdin.end()
    await Promise.race([closed, delay(3_000)])
    if (child.exitCode === null) child.kill('SIGTERM')
    await Promise.race([closed, delay(2_000)])
    if (child.exitCode === null) child.kill('SIGKILL')
    await closed
  }

  async #spawnAndWait() {
    const args = ['-m', 'shijie.service', '--workdir', this.config.workdir]
    if (this.config.stateDb !== undefined) {
      args.push('--state-db', this.config.stateDb)
    }

    let child
    try {
      child = spawn(this.config.python, args, {
        cwd: this.config.workdir,
        env: process.env,
        stdio: ['pipe', 'pipe', 'pipe'],
      })
    } catch (cause) {
      throw new RpcTransportError(
        `无法执行 Python 路径 "${this.config.python}"：${String(cause)}`,
        { cause },
      )
    }

    this.child = child
    this.stderrTail = []
    const stdout = createInterface({ input: child.stdout, crlfDelay: Infinity })
    const stderr = createInterface({ input: child.stderr, crlfDelay: Infinity })
    this.readers.set(child, { stdout, stderr })
    stdout.on('line', line => this.#handleLine(child, line))
    stderr.on('line', line => {
      this.stderrTail.push(line)
      if (this.stderrTail.length > STDERR_TAIL_LINES) this.stderrTail.shift()
    })

    await new Promise((resolve, reject) => {
      let settled = false
      const finish = callback => value => {
        if (settled) return
        settled = true
        clearTimeout(timer)
        callback(value)
      }
      const ready = finish(resolve)
      const fail = finish(reject)
      const timer = setTimeout(() => {
        const error = new RpcTransportError(this.#startupMessage('启动超时'))
        this.#breakChild(child, error)
        fail(error)
      }, this.config.startupTimeoutMs)

      stderr.on('line', line => {
        if (line.startsWith('ready ')) ready()
      })
      child.once('error', cause => {
        const error = new RpcTransportError(
          this.#startupMessage(
            `无法执行 Python 路径 "${this.config.python}"：${cause.message}`,
          ),
          { cause },
        )
        this.#breakChild(child, error)
        fail(error)
      })
      child.once('exit', (code, signal) => {
        const error = new RpcTransportError(
          this.#startupMessage(
            `进程提前退出，code=${String(code)} signal=${String(signal)}`,
          ),
        )
        this.#handleExit(child, error)
        fail(error)
      })
    })
  }

  #startupMessage(reason) {
    const tail = this.stderrTail.length === 0
      ? ''
      : `\n公共域服务 stderr：\n${this.stderrTail.join('\n')}`
    return `公共域服务启动失败：${reason}${tail}`
  }

  #sendOnce(method, params) {
    const child = this.child
    if (child === null || child.exitCode !== null) {
      throw new RpcTransportError('公共域服务进程不可用')
    }
    const requestId = params.request_id
    if (typeof requestId !== 'string' || requestId.length === 0) {
      throw new TypeError('RPC params.request_id 必须是非空字符串')
    }
    if (this.pending.has(requestId)) {
      throw new RpcTransportError(`request_id 正在处理中：${requestId}`)
    }

    const frame = `${JSON.stringify({
      jsonrpc: '2.0',
      id: requestId,
      method,
      params,
    })}\n`

    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        const error = new RpcTransportError(
          `公共域服务响应超时：method=${method} request_id=${requestId}`,
        )
        this.#breakChild(child, error)
      }, this.config.requestTimeoutMs)
      this.pending.set(requestId, { child, resolve, reject, timer })
      child.stdin.write(frame, 'utf8', error => {
        if (error === null || error === undefined) return
        this.#breakChild(
          child,
          new RpcTransportError(`写入公共域服务失败：${error.message}`, {
            cause: error,
          }),
        )
      })
    })
  }

  #handleLine(child, line) {
    let response
    try {
      response = JSON.parse(line)
    } catch (cause) {
      this.#breakChild(
        child,
        new RpcTransportError('公共域服务返回了无法解析的 JSON 报文', {
          cause,
        }),
      )
      return
    }
    if (!isRecord(response) || typeof response.id !== 'string') {
      this.#breakChild(
        child,
        new RpcTransportError('公共域服务返回了缺少字符串 id 的报文'),
      )
      return
    }
    const pending = this.pending.get(response.id)
    if (pending === undefined || pending.child !== child) return
    this.pending.delete(response.id)
    clearTimeout(pending.timer)
    if (isRecord(response.error)) {
      pending.reject(new RpcApplicationError(response.error))
      return
    }
    if (!Object.hasOwn(response, 'result')) {
      pending.reject(new RpcTransportError('公共域服务成功报文缺少 result'))
      return
    }
    pending.resolve(response.result)
  }

  #breakChild(child, error) {
    this.#rejectPending(child, error)
    if (this.child === child) this.child = null
    if (child.exitCode === null) child.kill('SIGTERM')
  }

  #handleExit(child, error) {
    this.#rejectPending(child, error)
    if (this.child === child) this.child = null
    const readers = this.readers.get(child)
    readers?.stdout.close()
    readers?.stderr.close()
  }

  #rejectPending(child, error) {
    for (const [requestId, pending] of this.pending) {
      if (pending.child !== child) continue
      this.pending.delete(requestId)
      clearTimeout(pending.timer)
      pending.reject(error)
    }
  }

  async #restart() {
    const child = this.child
    if (child !== null) {
      this.#breakChild(child, new RpcTransportError('公共域服务正在重启'))
      if (child.exitCode === null) {
        await Promise.race([
          new Promise(resolve => child.once('exit', resolve)),
          delay(2_000),
        ])
      }
      if (child.exitCode === null) child.kill('SIGKILL')
    }
    await this.start()
  }
}
