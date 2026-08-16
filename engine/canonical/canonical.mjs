/** RFC 8785 JSON Canonicalization Scheme for Node and browsers. */

export class CanonicalizationError extends TypeError {}

function assertUnicodeScalarString(value) {
  for (let index = 0; index < value.length; index += 1) {
    const unit = value.charCodeAt(index)
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = value.charCodeAt(index + 1)
      if (!(next >= 0xdc00 && next <= 0xdfff)) {
        throw new CanonicalizationError('lone UTF-16 surrogate is not valid I-JSON')
      }
      index += 1
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      throw new CanonicalizationError('lone UTF-16 surrogate is not valid I-JSON')
    }
  }
}

function quote(value) {
  assertUnicodeScalarString(value)
  return JSON.stringify(value)
}

/**
 * Canonicalize a value from the JSON data model.
 * @param {unknown} value
 * @returns {string}
 */
export function canonicalize(value) {
  const active = new Set()

  const encode = (item) => {
    if (item === null) return 'null'
    if (item === true) return 'true'
    if (item === false) return 'false'

    if (typeof item === 'number') {
      if (!Number.isFinite(item)) {
        throw new CanonicalizationError('non-finite numbers are not valid JSON')
      }
      return JSON.stringify(item)
    }
    if (typeof item === 'string') return quote(item)

    if (typeof item !== 'object') {
      throw new CanonicalizationError(`unsupported JSON value type: ${typeof item}`)
    }
    if (active.has(item)) throw new CanonicalizationError('cyclic containers are not valid JSON')
    active.add(item)
    try {
      if (Array.isArray(item)) {
        const ownKeys = Reflect.ownKeys(item)
        for (let index = 0; index < item.length; index += 1) {
          if (!Object.hasOwn(item, index)) {
            throw new CanonicalizationError('sparse arrays are not valid JSON')
          }
        }
        if (ownKeys.some(key => typeof key === 'symbol'
          || (key !== 'length' && !/^(0|[1-9][0-9]*)$/.test(key)))) {
          throw new CanonicalizationError('arrays may not have non-index properties')
        }
        return `[${item.map(child => encode(child)).join(',')}]`
      }

      const prototype = Object.getPrototypeOf(item)
      if (prototype !== Object.prototype && prototype !== null) {
        throw new CanonicalizationError('JSON objects must have a plain prototype')
      }
      const symbols = Object.getOwnPropertySymbols(item)
      if (symbols.some(symbol => Object.getOwnPropertyDescriptor(item, symbol)?.enumerable)) {
        throw new CanonicalizationError('JSON object keys must be strings')
      }
      const keys = Object.keys(item).sort()
      return `{${keys.map(key => `${quote(key)}:${encode(item[key])}`).join(',')}}`
    } finally {
      active.delete(item)
    }
  }

  return encode(value)
}

/**
 * Canonicalize a value to UTF-8 without Node-only dependencies.
 * @param {unknown} value
 * @returns {Uint8Array}
 */
export function canonicalizeUtf8(value) {
  return new TextEncoder().encode(canonicalize(value))
}

function resultLine(result) {
  return canonicalize(result)
}

/**
 * Run the shared source-text corpus. JSON.parse intentionally supplies the
 * ECMAScript binary64 interpretation used by RFC 8785.
 * @param {Array<{name: string, source: string, expect?: string, reject?: boolean}>} corpus
 * @returns {string}
 */
export function runCorpus(corpus) {
  const lines = []
  for (const testCase of corpus) {
    try {
      const output = canonicalize(JSON.parse(testCase.source))
      if (testCase.reject) {
        throw new Error(`case ${testCase.name} was expected to reject`)
      }
      if (output !== testCase.expect) {
        throw new Error(`case ${testCase.name} produced ${output}, expected ${testCase.expect}`)
      }
      lines.push(resultLine({ canonical: output, name: testCase.name, status: 'ok' }))
    } catch (error) {
      if (!testCase.reject) throw error
      lines.push(resultLine({ name: testCase.name, status: 'rejected' }))
    }
  }
  return `${lines.join('\n')}\n`
}

