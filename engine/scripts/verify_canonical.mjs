#!/usr/bin/env node

import { readFile, writeFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { runCorpus } from '../canonical/canonical.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))
const CANONICAL_DIR = resolve(HERE, '../canonical')
const corpusPath = resolve(CANONICAL_DIR, 'corpus.json')
const outputPath = resolve(process.argv[2] ?? resolve(CANONICAL_DIR, 'node-output.jsonl'))
const browserCorpusPath = resolve(CANONICAL_DIR, 'corpus.generated.mjs')

const corpusText = await readFile(corpusPath, 'utf8')
const corpus = JSON.parse(corpusText)
const output = runCorpus(corpus)

await writeFile(outputPath, output, 'utf8')
await writeFile(browserCorpusPath, `export default ${corpusText.trim()}\n`, 'utf8')
process.stdout.write(`canonical corpus: ${corpus.length} cases -> ${outputPath}\n`)

