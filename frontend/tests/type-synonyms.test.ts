import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { CLOTHING_TYPES } from '@/lib/types'

// backend/app/data/type_synonyms.json maps free names to built-in types: each built-in type's
// English and British English label where it differs from the value ("Trousers" for pants).
const BACKEND = resolve(__dirname, '..', '..', 'backend', 'app', 'data', 'type_synonyms.json')
const MESSAGES = resolve(__dirname, '..', 'messages')

function labels(locale: string): Record<string, string> {
  return JSON.parse(readFileSync(resolve(MESSAGES, locale, 'constants.json'), 'utf8')).types
}

describe('type synonyms', () => {
  it('match the English and British English type labels', () => {
    const values: string[] = CLOTHING_TYPES.map((t) => t.value)
    const expected: Record<string, string> = {}
    for (const locale of ['en', 'en-GB']) {
      const names = labels(locale)
      for (const value of values) {
        const label = names[value]
        if (!label) continue
        const key = label.trim().toLowerCase().replace(/[\s_]+/g, '-')
        if (key !== value && !values.includes(key)) expected[key] = value
      }
    }
    expect(JSON.parse(readFileSync(BACKEND, 'utf8'))).toEqual(expected)
  })
})
