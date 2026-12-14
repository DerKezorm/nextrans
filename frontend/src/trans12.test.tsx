// @vitest-environment jsdom
/**
 * TRANS-12, the server's own settings as the page shows them: the card "Grenzen" with its values from the start, a
 * wrong field said under itself and nothing saved, an empty room (AC-1, AC-2, EC-6), "Links für Gäste und Briefkästen
 * erlauben" (AC-9), the address for guests with "Prüfen" and its result (AC-3, AC-4, EC-2, EC-9, EC-12, EC-13), the
 * band at 90 % and the sentence under the storage card (AC-7, AC-10), a lowered longest duration in "Neue Schublade"
 * (EC-14), "Dein Platz" in the profile (AC-5) and a member without any of it (EC-7). Also the area "Hinweise" (TRANS-6
 * AC-9). The server's side is `backend/tests/test_trans12.py`.
 */
import { makePage, windowWidth, type Page } from './drawers/harness'
import { shortDay } from './drawers/time'

let page: Page

const NOW = new Date(2026, 11, 9, 20, 30, 12)
const GIB = 1024 ** 3

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  windowWidth(false)
  page = await makePage()
})

afterEach(() => {
  page.close()
  vi.useRealTimers()
})

const input = (testId: string) => page.$(testId) as HTMLInputElement

async function openStorage(): Promise<void> {
  page.server.role = 'operator'
  await page.open('/settings/storage')
}

describe('TRANS-12 the card "Grenzen"', () => {
  it('TRANS-12 AC-1, AC-7: the limits from the start with their lines, the sentence under the storage and "Sichern"', async () => {
    await openStorage()
    const card = page.$('limits-card')!
    expect(card.textContent).toContain('Grenzen')
    expect([input('limit-largest_file_gb').value, input('limit-room_per_account_gb').value, input('limit-mailbox_suggest_gb').value, input('limit-longest_days').value]).toEqual(['20', '', '5', '90'])
    expect(input('limit-room_per_account_gb').placeholder).toBe('keine')
    for (const text of [
      'Größte Datei',
      'Was größer ist, nimmt nextrans nicht an.',
      'Platz je Konto',
      'Alles, was ein Konto gerade belegt. Leer heißt keine Grenze.',
      'Briefkasten, Vorschlag',
      'Gilt für neue Briefkästen; der Besitzer kann sie ändern.',
      'Längste Dauer',
      'Wie weit eine Schublade höchstens in die Zukunft reicht.',
      'Tage',
    ]) {
      expect(card.textContent).toContain(text)
    }
    expect(page.$('limits-save')!.textContent).toBe('Sichern')
    expect(page.$('expired-go')!.textContent).toBe('Abgelaufene Schubladen werden sofort gelöscht; ihr Platz ist gleich wieder frei.')
    expect(page.$('disk-nearly-full')).toBeNull()
  })

  it('TRANS-12 AC-2, EC-6: set, lowered and emptied limits are saved; an empty room means no limit', async () => {
    await openStorage()
    await page.type(page.$('limit-largest_file_gb'), '2')
    await page.type(page.$('limit-room_per_account_gb'), '10')
    await page.type(page.$('limit-longest_days'), '14')
    await page.click(page.$('limits-save'))
    expect(page.server.serverLimits.largest_file_gb).toBe(2)
    expect(page.server.serverLimits.room_per_account_gb).toBe(10)
    expect(page.server.serverLimits.longest_days).toBe(14)
    expect(page.$('limits-saved')!.textContent).toBe('Gespeichert.')
    await page.type(page.$('limit-room_per_account_gb'), '')
    await page.click(page.$('limits-save'))
    expect(page.server.serverLimits.room_per_account_gb).toBeNull()
  })

  it.each([
    ['limit-largest_file_gb', 'zwanzig', 'Gib eine ganze Zahl über 0 ein.'],
    ['limit-largest_file_gb', '0', 'Gib eine ganze Zahl über 0 ein.'],
    ['limit-mailbox_suggest_gb', '-5', 'Gib eine ganze Zahl über 0 ein.'],
    ['limit-longest_days', '2,5', 'Gib eine ganze Zahl über 0 ein.'],
    ['limit-longest_days', '', 'Dieses Feld darf nicht leer sein.'],
  ])('TRANS-12 EC-6: %s with "%s" says so under the field and saves nothing', async (testId, typed, sentence) => {
    await openStorage()
    await page.type(page.$('limit-largest_file_gb'), '3')
    await page.type(page.$(testId), typed)
    await page.click(page.$('limits-save'))
    const field = input(testId)
    expect(field.getAttribute('aria-invalid')).toBe('true')
    expect(document.getElementById(`${field.id}-error`)!.textContent).toBe(sentence)
    expect(page.server.serverLimits.largest_file_gb).toBe(20)
    expect(page.$('limits-saved')).toBeNull()
  })

  it('TRANS-12 AC-9: "Links für Gäste und Briefkästen erlauben" is ticked from the start, off and on again', async () => {
    await openStorage()
    const box = input('limit-guest-links')
    expect(box.type).toBe('checkbox')
    expect(box.checked).toBe(true)
    expect(page.$('limits-card')!.textContent).toContain('Links für Gäste und Briefkästen erlauben')
    await page.click(box)
    await page.click(page.$('limits-save'))
    expect(page.server.serverLimits.guest_links).toBe(false)
    await page.click(input('limit-guest-links'))
    await page.click(page.$('limits-save'))
    expect(page.server.serverLimits.guest_links).toBe(true)
  })

  it('TRANS-12 EC-14: a lowered longest duration locks the chips beyond it in "Neue Schublade" and chooses the longest left', async () => {
    page.server.limits.longest_days = 3
    await page.open('/')
    await page.click(page.$('shell-sidebar')!.querySelector('[data-testid="sidebar-new-drawer"]'))
    const chips = [...page.$('new-drawer-duration')!.querySelectorAll('button')].map((button) => [button.textContent, button.disabled, button.getAttribute('aria-checked')])
    expect(chips).toEqual([
      ['1 Tag', false, 'true'],
      ['7 Tage', true, 'false'],
      ['30 Tage', true, 'false'],
      ['Eigenes Datum …', false, 'false'],
    ])
  })
})

describe('TRANS-12 the address for guests', () => {
  it('TRANS-12 AC-3, AC-4: the card explains, "Prüfen" shows the result with the moment, "Sichern" saves', async () => {
    await openStorage()
    const card = page.$('guest-card')!
    expect(card.textContent).toContain('Adresse für Gäste')
    expect(card.textContent).toContain(
      'Links für Gäste und Briefkästen führen auf diese Adresse. Leer lassen, wenn nextrans nur im eigenen Netz erreichbar ist; dann funktionieren Gast-Links nur dort.',
    )
    await page.type(page.$('guest-url'), 'https://abholen.example.com')
    await page.click(page.$('guest-check'))
    expect(page.$('guest-check-result')!.textContent).toBe('✓ Antwortet unter dieser Adresse, geprüft heute 20:30')
    expect(page.$('guest-check-note')!.textContent).toBe('Geprüft vom Server aus. Ob die Adresse auch von außen erreichbar ist, prüfst du am besten mit dem Handy ohne WLAN.')
    await page.click(page.$('guest-save'))
    expect(page.server.serverLimits.guest_url).toBe('https://abholen.example.com')
  })

  it('TRANS-12 EC-9, EC-12: an address not reachable says so, is still saved, and the result stays after a reload', async () => {
    page.server.reachable = false
    await openStorage()
    await page.type(page.$('guest-url'), 'https://abholen.example.com')
    await page.click(page.$('guest-check'))
    expect(page.$('guest-check-result')!.textContent).toBe('✗ Antwortet nicht unter dieser Adresse, geprüft heute 20:30')
    await page.click(page.$('guest-save'))
    expect(page.server.serverLimits.guest_url).toBe('https://abholen.example.com')
    page.close()
    page = await makePage()
    page.server.serverLimits.guest_url = 'https://abholen.example.com'
    page.server.serverLimits.guest_check = { url: 'https://abholen.example.com', ok: false, at: NOW.toISOString() }
    await openStorage()
    expect(page.$('guest-check-result')!.textContent).toBe('✗ Antwortet nicht unter dieser Adresse, geprüft heute 20:30')
  })

  it.each([
    ['http://abholen.example.com', 'Die Adresse für Gäste muss mit https:// beginnen.'],
    ['https://example.com/nextrans', 'Die Adresse für Gäste darf keinen Pfad haben, nur https://name[:port].'],
  ])('TRANS-12 EC-2, EC-13: "%s" is not saved, with a message', async (typed, sentence) => {
    await openStorage()
    await page.type(page.$('guest-url'), typed)
    await page.click(page.$('guest-save'))
    expect(document.getElementById(`${input('guest-url').id}-error`)!.textContent).toBe(sentence)
    expect(page.server.serverLimits.guest_url).toBe('')
  })
})

describe('TRANS-12 the disk of the server', () => {
  it('TRANS-12 AC-10: at 90 % or more a band stands over the storage', async () => {
    page.server.serverLimits.disk = { total: 1000 * GIB, used: 920 * GIB, free: 80 * GIB, nextrans: 300 * GIB, percent: 92, nearly_full: true }
    await openStorage()
    expect(page.$('disk-nearly-full')!.textContent).toBe(
      'Der Speicher des Servers ist zu 92 % belegt; frei sind noch 80 GB von 1.000 GB. Schaff Platz auf dem Datenträger oder senk die Grenzen.',
    )
  })
})

describe('TRANS-12 who may', () => {
  it('TRANS-12 EC-7: a member sees neither the storage nor the limits, only its own room', async () => {
    await page.open('/settings/storage')
    expect(page.$('limits-card')).toBeNull()
    expect(page.server.count('GET', '/api/server/limits')).toBe(0)
    await page.open('/settings/profile')
    expect(page.$('room-card')).not.toBeNull()
  })
})

describe('TRANS-12 "Dein Platz"', () => {
  it('TRANS-12 AC-5: a bar, the sentence without a limit and a line per drawer with expiry and size', async () => {
    const day = new Date(2026, 11, 11, 20, 30)
    page.server.room = {
      used: Math.round(3.1 * GIB),
      room: null,
      drawers: [
        { id: 1, name: 'Urlaub Kroatien', expires_at: day.toISOString(), bytes: Math.round(2.3 * GIB) },
        { id: 2, name: 'Steuer 2026', expires_at: new Date(2026, 11, 15, 9, 0).toISOString(), bytes: Math.round(0.6 * GIB) },
        { id: 3, name: '<b>Fotos</b>', expires_at: new Date(2027, 0, 5, 9, 0).toISOString(), bytes: Math.round(0.2 * GIB) },
      ],
    }
    await page.open('/settings/profile')
    expect(page.$('room-card')!.textContent).toContain('Dein Platz')
    expect(page.$('room-bar')).not.toBeNull()
    expect(page.$('room-sentence')!.textContent).toBe('Du belegst 3,1 GB in 3 Schubladen. Für dein Konto gibt es keine Grenze.')
    const lines = page.$$('room-drawer').map((line) => line.textContent)
    expect(lines[0]).toBe(`Urlaub Kroatien · läuft ${shortDay(day, 'de')} ab · 2,3 GB`)
    expect(lines[0]).toBe('Urlaub Kroatien · läuft Fr, 11.12. ab · 2,3 GB')
    // A name as text, never as markup.
    expect(page.$$('room-drawer')[2].querySelector('b')).toBeNull()
    expect(lines[2]).toContain('<b>Fotos</b>')
  })

  it('TRANS-12 AC-5: with a limit the sentence says how much is left', async () => {
    page.server.room = { used: 3 * GIB, room: 10 * GIB, drawers: [{ id: 1, name: 'Eine', expires_at: NOW.toISOString(), bytes: 3 * GIB }] }
    await page.open('/settings/profile')
    expect(page.$('room-sentence')!.textContent).toBe('Du belegst 3 GB von 10 GB in einer Schublade; frei sind noch 7 GB.')
  })

  it('TRANS-12 AC-5: nothing taken yet', async () => {
    await page.open('/settings/profile')
    expect(page.$('room-sentence')!.textContent).toBe('Du belegst noch nichts. Für dein Konto gibt es keine Grenze.')
    expect(page.$('room-drawers')).toBeNull()
  })
})

describe('Hinweise', () => {
  it('TRANS-6 AC-9, EC-4: "Hinweise per Mail" with five ticks, "läuft morgen ab" on from the start and off for the account', async () => {
    await page.open('/settings/notices')
    const card = page.$('notices-card')!
    expect(card.textContent).toContain('Hinweise per Mail')
    const rows = ['new_files', 'expiring', 'picked_up', 'mailbox', 'shared'].map((key) => input(`notice-${key}`))
    expect(rows.map((row) => [row.type, row.checked])).toEqual([
      ['checkbox', true],
      ['checkbox', true],
      ['checkbox', false],
      ['checkbox', true],
      ['checkbox', true],
    ])
    expect(card.textContent).toContain('Eine Schublade läuft morgen ab')
    expect(card.textContent).toContain('Einen Tag vorher, für eigene Schubladen.')
    expect(card.textContent).toContain('Jemand hat etwas abgeholt')
    expect(card.textContent).toContain('Auch Gäste über einen Link.')
    await page.click(input('notice-expiring'))
    expect(page.server.calls.find((call) => call.method === 'PUT' && call.path === '/api/me/notices')!.body).toEqual({ expiring: false })
    expect(page.server.notices.expiring).toBe(false)
    expect(input('notice-expiring').checked).toBe(false)
  })

  it('TRANS-6 EC-5: the signed-in page tells the server the browser\'s time zone once', async () => {
    await page.open('/')
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
    const sent = page.server.calls.filter((call) => call.method === 'PUT' && call.path === '/api/me/zone')
    expect(sent.map((call) => call.body)).toEqual([{ zone }])
  })
})
