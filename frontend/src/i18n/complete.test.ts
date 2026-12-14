/** The two shipped languages have the same keys, the same placeholders, and no dashes as pauses. */

import { NEXUI_TEXTS } from '../vendor/nexui'
import deOwn from './de.json'
import enOwn from './en.json'

// nextrans's own texts, as the app ships them.
const de = deOwn
const en = enOwn

function flat(tree: Record<string, unknown>, prefix = ''): Map<string, string> {
  const out = new Map<string, string>()
  for (const [key, value] of Object.entries(tree)) {
    if (value && typeof value === 'object') for (const [k, v] of flat(value as Record<string, unknown>, `${prefix}${key}.`)) out.set(k, v)
    else out.set(prefix + key, String(value))
  }
  return out
}

const german = flat(de)
const english = flat(en)

describe('shipped languages', () => {
  it('have exactly the same keys', () => {
    expect([...german.keys()].filter((key) => !english.has(key))).toEqual([])
    expect([...english.keys()].filter((key) => !german.has(key))).toEqual([])
  })

  it('use the same placeholders for each key', () => {
    const holes = (text: string) => [...text.matchAll(/\{\{(\w+)\}\}/g)].map((m) => m[1]).sort()
    const different = [...german].filter(([key, text]) => JSON.stringify(holes(text)) !== JSON.stringify(holes(english.get(key) ?? '')))
    expect(different.map(([key]) => key)).toEqual([])
  })

  it('never pause with a dash', () => {
    const dashed = [...german, ...english].filter(([, text]) => /[–—]/.test(text))
    expect(dashed.map(([key]) => key)).toEqual([])
  })

  it('say trash in English, never bin', () => {
    expect([...english].filter(([, text]) => /\bbins?\b/i.test(text)).map(([key, text]) => `${key}: ${text}`)).toEqual([])
    // nextrans has no trash of its own in section 1; the rule waits for the first sentence that needs it.
  })

  it('count with figures throughout the backup line, never a figure next to a word', () => {
    for (const key of ['server.countAccounts_one']) {
      expect(german.get(key), key).toContain('{{count}}')
      expect(english.get(key), key).toContain('{{count}}')
    }
  })

  it('call the program version Version in German', () => {
    // The page "Über nextrans" speaks with the ui kit's words (AboutPage); nextrans's own say the same.
    expect(NEXUI_TEXTS.de.aboutVersion).toBe('Version')
    expect(NEXUI_TEXTS.de.updatesCurrent).toBe('Das ist die neueste Version.')
    expect(german.get('about.version')).toBe('Version')
    expect([...german].filter(([, text]) => /Fassung/.test(text))).toEqual([])
  })

  it('never speak of boards, spaces or another app', () => {
    // nextrans has no areas of its own; nextasks' areas ("Bereiche und Listen" in its card) are nextasks' word.
    const foreign = [...german, ...english].filter(([key, text]) => /\bboards?\b|Whiteboard|nexcanvas/i.test(text) || (/\bBereich/i.test(text) && !key.startsWith('nextasks.')))
    expect(foreign.map(([key, text]) => `${key}: ${text}`)).toEqual([])
  })
})
