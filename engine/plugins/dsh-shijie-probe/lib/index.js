import * as persistence from '@deepseek-ai/dsh-session-persistence'
import * as tools from '@deepseek-ai/dsh-tools'
import * as session from '@deepseek-ai/dsh-session'
export const name = 'shijie-probe'
export function apply(ctx, config) {
  const keys = (m) => Object.keys(m).sort().join(',')
  process.stderr.write(`PROBE persistence=[${keys(persistence)}]\n`)
  process.stderr.write(`PROBE tools=[${keys(tools).slice(0,300)}]\n`)
  process.stderr.write(`PROBE session=[${keys(session).slice(0,300)}]\n`)
  setTimeout(() => process.exit(0), 300)
}
