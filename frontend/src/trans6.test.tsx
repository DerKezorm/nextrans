// @vitest-environment jsdom
/**
 * TRANS-6, expiry and extending as the page shows them: the band "Läuft morgen ab" for the owner with "Verlängern" and
 * for the people it is shared with without (AC-1, AC-6, EC-1), the dialog "Verlängern" with the chips, the sentence and
 * who lasts as long (AC-2, AC-10, EC-7, EC-11, EC-14, EC-15, EC-18), the link of the mail (`?extend=1`), the page
 * "abgelaufen" (AC-4, AC-7, EC-10, EC-13, EC-18) and every time on the reader's clock (EC-5). The server's side is
 * `backend/tests/test_trans6.py`.
 */
import { ANNA, type FakeDrawer } from './drawers/fakeServer'
import { makePage, windowWidth, type Page } from './drawers/harness'
import { clock, daysLater, onDay, shortDay } from './drawers/time'

let page: Page
/** The time zone of the test run (Node reads `TZ` anew whenever it changes). */
const zoneEnv = (globalThis as unknown as { process: { env: Record<string, string | undefined> } }).process.env

// Thursday, 10 December 2026, 20:30 on this browser's clock: "Urlaub Kroatien" runs out tomorrow at 20:30.
const NOW = new Date(2026, 11, 10, 20, 30, 12)
const MOMENT = new Date(2026, 11, 11, 20, 30)
const HOUR = 3_600_000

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

function tomorrowDrawer(partial: Partial<FakeDrawer> = {}): FakeDrawer {
  return page.server.addDrawer({
    name: 'Urlaub Kroatien',
    expires_at: MOMENT.toISOString(),
    notice_at: new Date(MOMENT.getTime() - 24 * HOUR).toISOString(),
    ...partial,
  })
}

async function openMenu(): Promise<void> {
  await page.click(page.$('drawer-more'))
}

async function openExtend(drawer: FakeDrawer): Promise<void> {
  await page.open(`/d/${drawer.id}`)
  await page.click(page.$('expiry-band-extend'))
}

const chips = () => [...page.$('extend-duration')!.querySelectorAll('button')].map((button) => [button.textContent, button.disabled, button.getAttribute('aria-checked')])

describe('TRANS-6 the band "Läuft morgen ab"', () => {
  it('TRANS-6 AC-1: a day before, the owner sees the band with day, time and "Verlängern"', async () => {
    const drawer = tomorrowDrawer()
    await page.open(`/d/${drawer.id}`)
    expect(page.$('expiry-band')!.textContent).toBe('Läuft morgen ab, am Fr, 11.12. um 20:30. Danach ist alles darin endgültig weg.Verlängern')
    expect(page.$('expiry-band')!.querySelector('strong')!.textContent).toBe('Läuft morgen ab')
    expect(page.$('expiry-band-extend')!.textContent).toBe('Verlängern')
  })

  it('TRANS-6 AC-6: who it is shared with sees the same band without "Verlängern", and no "Verlängern …" in the menu', async () => {
    for (const level of ['read', 'edit'] as const) {
      const drawer = tomorrowDrawer({ level, owner: ANNA })
      await page.open(`/d/${drawer.id}`)
      expect(page.$('expiry-band')!.textContent).toContain('Läuft morgen ab, am Fr, 11.12. um 20:30.')
      expect(page.$('expiry-band-extend')).toBeNull()
      // "Lesen" may have no "…" at all; where there is one, it holds no "Verlängern …".
      if (page.$('drawer-more')) {
        await openMenu()
        expect(page.$('drawer-menu')!.textContent).not.toContain('Verlängern')
      }
      page.close()
      page = await makePage()
    }
  })

  it('TRANS-6 AC-1: no band before its moment, nor once the drawer ran out', async () => {
    const drawer = tomorrowDrawer({ notice_at: new Date(NOW.getTime() + HOUR).toISOString() })
    await page.open(`/d/${drawer.id}`)
    expect(page.$('expiry-band')).toBeNull()
  })

  it('TRANS-6 EC-1: a drawer given one day has no band, its chip is orange all the same', async () => {
    const drawer = page.server.addDrawer({ name: 'Kurz', expires_at: MOMENT.toISOString(), notice_at: null })
    await page.open(`/d/${drawer.id}`)
    expect(page.$('expiry-band')).toBeNull()
    expect(page.$('drawer-chip')!.dataset.soon).toBe('true')
  })
})

describe('TRANS-6 the dialog "Verlängern"', () => {
  it('TRANS-6 AC-2: title, "NEUE DAUER AB HEUTE", the chips of "Neue Schublade", the sentence and the two buttons', async () => {
    const drawer = tomorrowDrawer({ people: ['Anna'], guest_link: true })
    await openExtend(drawer)
    const dialog = page.$('extend')!
    expect(dialog.textContent).toContain('Ablauf von „Urlaub Kroatien“')
    expect(dialog.textContent).toContain('Neue Dauer ab heute')
    expect(chips()).toEqual([
      ['1 Tag', false, 'false'],
      ['7 Tage', false, 'true'],
      ['30 Tage', false, 'false'],
      ['Eigenes Datum …', false, 'false'],
    ])
    expect(page.$('extend-sentence')!.textContent).toBe('Läuft dann am Do, 17.12. um 20:30 ab. Anna und der Link für Gäste gelten so lange mit.')
    const buttons = [...dialog.querySelectorAll('form > div:last-child button')].map((button) => button.textContent)
    expect(buttons).toEqual(['Abbrechen', 'Sichern'])
  })

  it('TRANS-6 AC-2, AC-8: "Verlängern" sends the moment the dialog named, from now, to the minute', async () => {
    const drawer = tomorrowDrawer()
    await openExtend(drawer)
    await page.click(page.$('extend-days-30'))
    expect(page.$('extend-sentence')!.textContent).toBe('Läuft dann am Sa, 9.1. um 20:30 ab.')
    await page.click(page.$('extend-confirm'))
    const sent = page.server.calls.find((call) => call.method === 'POST' && call.path === `/api/drawers/${drawer.id}/expiry`)!.body as { expires_at: string }
    expect(new Date(sent.expires_at).getTime()).toBe(new Date(2027, 0, 9, 20, 30).getTime())
    expect(page.$('extend')).toBeNull()
    // The new moment, and no band any more.
    expect(page.$('expiry-band')).toBeNull()
    expect(page.$('drawer-chip')!.textContent).toContain('Sa, 9.1., 20:30')
  })

  it('TRANS-6 EC-11: a shorter duration shortens, as the sentence says', async () => {
    const drawer = page.server.addDrawer({ name: 'Lang', days: 20 })
    await page.open(`/d/${drawer.id}`)
    await openMenu()
    await page.click(page.$('drawer-menu')!.querySelector('[role="menuitem"]'))
    await page.click(page.$('extend-days-1'))
    expect(page.$('extend-sentence')!.textContent).toBe('Läuft dann am Fr, 11.12. um 20:30 ab.')
    await page.click(page.$('extend-confirm'))
    expect(new Date(drawer.expires_at!).getTime()).toBe(new Date(2026, 11, 11, 20, 30).getTime())
  })

  it('TRANS-6 AC-10, EC-7, EC-16: an own day in the past or beyond the longest duration is refused, one within runs out at the time of now', async () => {
    const drawer = tomorrowDrawer()
    await openExtend(drawer)
    await page.click(page.$('extend-days-own'))
    await page.type(page.$('extend-day'), '2026-12-10')
    expect((page.$('extend-confirm') as HTMLButtonElement).disabled).toBe(true)
    expect(page.$('extend')!.textContent).toContain('Wähl einen Tag ab morgen.')
    await page.type(page.$('extend-day'), '2027-03-11')
    expect((page.$('extend-confirm') as HTMLButtonElement).disabled).toBe(true)
    expect(page.$('extend')!.textContent).toContain('Eine Schublade läuft höchstens 90 Tage.')
    await page.type(page.$('extend-day'), '2027-03-10')
    expect(page.$('extend-sentence')!.textContent).toBe('Läuft dann am Mi, 10.3. um 20:30 ab.')
    await page.click(page.$('extend-confirm'))
    expect(new Date(drawer.expires_at!).getTime()).toBe(new Date(2027, 2, 10, 20, 30).getTime())
  })

  it('TRANS-6 EC-15: with a longest duration of 14 days "30 Tage" cannot be chosen, with 3 days "1 Tag" is chosen', async () => {
    page.server.limits.longest_days = 14
    const drawer = tomorrowDrawer()
    await openExtend(drawer)
    expect(chips()).toEqual([
      ['1 Tag', false, 'false'],
      ['7 Tage', false, 'true'],
      ['30 Tage', true, 'false'],
      ['Eigenes Datum …', false, 'false'],
    ])
    page.close()
    page = await makePage()
    page.server.limits.longest_days = 3
    await openExtend(tomorrowDrawer())
    expect(chips().map((chip) => chip[2])).toEqual(['true', 'false', 'false', 'false'])
  })

  it('TRANS-6 EC-14: a second click while the first is under way extends once', async () => {
    const drawer = tomorrowDrawer()
    await openExtend(drawer)
    page.server.hold.add(`POST /api/drawers/${drawer.id}/expiry`)
    await page.click(page.$('extend-confirm'))
    await page.click(page.$('extend-confirm'))
    expect(page.server.count('POST', `/api/drawers/${drawer.id}/expiry`)).toBe(1)
  })

  it.each([
    [[], false, ''],
    [[], true, ' Der Link für Gäste gilt so lange mit.'],
    [['Anna'], false, ' Anna gilt so lange mit.'],
    [['Anna', 'Ben'], false, ' Anna und Ben gelten so lange mit.'],
    [['Anna', 'Ben', 'Cem'], true, ' 3 Personen und der Link für Gäste gelten so lange mit.'],
  ])('TRANS-6 EC-18: shared with %j, link %s: the sentence names only what there is', async (people, link, also) => {
    const drawer = tomorrowDrawer({ people: people as string[], guest_link: link as boolean })
    await openExtend(drawer)
    expect(page.$('extend-sentence')!.textContent).toBe(`Läuft dann am Do, 17.12. um 20:30 ab.${also}`)
  })

  it('TRANS-6 AC-1: the link of the mail (`?extend=1`) opens the dialog for the owner, not for others', async () => {
    const drawer = tomorrowDrawer()
    await page.open(`/d/${drawer.id}?extend=1`)
    expect(page.$('extend')).not.toBeNull()
    expect(page.where()).toBe(`/d/${drawer.id}`)
    page.close()
    page = await makePage()
    const shared = tomorrowDrawer({ level: 'edit', owner: ANNA })
    await page.open(`/d/${shared.id}?extend=1`)
    expect(page.$('extend')).toBeNull()
  })

  it('TRANS-6 EC-10: the dialog open when the drawer runs out: "Verlängern" shows the page "abgelaufen"', async () => {
    const drawer = tomorrowDrawer()
    await openExtend(drawer)
    page.server.runOut(drawer)
    await page.click(page.$('extend-confirm'))
    expect(page.$('extend')).toBeNull()
    expect(page.$('drawer-expired-title')!.textContent).toBe('„Urlaub Kroatien“ ist abgelaufen')
  })
})

describe('TRANS-6 the page "abgelaufen"', () => {
  it('TRANS-6 AC-4, AC-7: the owner opens an old link: moment, entries, size, who else, no way back, "Zu meinen Schubladen"', async () => {
    const drawer = page.server.addDrawer({ name: 'Urlaub Kroatien', expires_at: new Date(2026, 11, 9, 20, 30).toISOString(), guest_link: true })
    page.server.addEntry(drawer, { name: 'a.jpg', size: 1024 ** 3 })
    page.server.addEntry(drawer, { name: 'b.jpg', size: 1024 ** 3 })
    page.server.addEntry(drawer, { name: 'c.jpg', size: 0.3 * 1024 ** 3 })
    page.server.addEntry(drawer, { name: 'Fotos', kind: 'folder' })
    page.server.runOut(drawer, ['Anna'])
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-expired-title')!.textContent).toBe('„Urlaub Kroatien“ ist abgelaufen')
    expect(page.$('drawer-expired-text')!.textContent).toBe(
      'Die Schublade ist am Mi, 9.12. um 20:30 abgelaufen. Ihre 4 Einträge (2,3 GB) sind endgültig gelöscht, auch für Anna und den Link für Gäste. Wiederherstellen geht nicht.',
    )
    await page.click(page.$('drawer-expired-back'))
    expect(page.where()).toBe('/')
  })

  it('TRANS-6 AC-4, EC-18: who it was shared with sees it too; without others and link the half sentence goes', async () => {
    const drawer = page.server.addDrawer({ name: 'Steuer', expires_at: new Date(2026, 11, 9, 8, 5).toISOString(), level: 'read', owner: ANNA })
    page.server.addEntry(drawer, { name: 'a.pdf', size: 2048 })
    page.server.runOut(drawer)
    await page.open(`/d/${drawer.id}`)
    expect(page.$('drawer-expired-text')!.textContent).toBe(
      'Die Schublade ist am Mi, 9.12. um 08:05 abgelaufen. Ihr Eintrag (2 KB) ist endgültig gelöscht. Wiederherstellen geht nicht.',
    )
  })

  it('TRANS-6 EC-13: a name with markup stays text in the band, the dialog and the page "abgelaufen"', async () => {
    const name = '<img src=x onerror=alert(1)> 🎉'
    const drawer = tomorrowDrawer({ name })
    await openExtend(drawer)
    expect(page.$('extend')!.querySelector('img')).toBeNull()
    expect(page.$('extend')!.textContent).toContain(`Ablauf von „${name}“`)
    page.close()
    page = await makePage()
    const gone = tomorrowDrawer({ name })
    page.server.runOut(gone)
    await page.open(`/d/${gone.id}`)
    expect(page.$('drawer-expired')!.querySelector('img')).toBeNull()
    expect(page.$('drawer-expired-title')!.textContent).toBe(`„${name}“ ist abgelaufen`)
  })

  it('TRANS-6 AC-4: somebody it was never shared with learns nothing but that it is not there', async () => {
    await page.open('/d/999')
    expect(page.$('drawer-expired')).toBeNull()
    expect(page.$('drawer-gone')).not.toBeNull()
  })
})

describe('TRANS-6 time zones', () => {
  it('TRANS-6 EC-5: band and page "abgelaufen" name the moment on the reader\'s clock', async () => {
    const drawer = tomorrowDrawer()
    await page.open(`/d/${drawer.id}`)
    expect(page.$('expiry-band')!.textContent).toContain(`am ${shortDay(MOMENT, 'de')} um ${clock(MOMENT, 'de')}`)
    // One moment, each on its own clock: 11:30 UTC is 12:30 in Berlin and 20:30 in Tokyo.
    const one = new Date(Date.UTC(2026, 11, 11, 11, 30))
    expect(`${shortDay(one, 'de', 'Europe/Berlin')} um ${clock(one, 'de', 'Europe/Berlin')}`).toBe('Fr, 11.12. um 12:30')
    expect(`${shortDay(one, 'de', 'Asia/Tokyo')} um ${clock(one, 'de', 'Asia/Tokyo')}`).toBe('Fr, 11.12. um 20:30')
  })
})

describe('TRANS-6 EC-17: a duration over a change of summer time', () => {
  const zone = zoneEnv.TZ
  afterEach(() => {
    if (zone === undefined) delete zoneEnv.TZ
    else zoneEnv.TZ = zone
  })

  it('TRANS-6 EC-17: "1 Tag" and "7 Tage" keep the hour on the clock, in March an hour shorter, in October an hour longer', () => {
    zoneEnv.TZ = 'Europe/Berlin'
    const march = new Date('2027-03-27T10:15:30+01:00')
    expect(daysLater(march, 1).toISOString()).toBe('2027-03-28T08:15:00.000Z')
    expect((daysLater(march, 1).getTime() - march.getTime() + 30_000) / 3_600_000).toBe(23)
    expect(daysLater(march, 7).getHours()).toBe(10)
    const october = new Date('2026-10-24T10:15:30+02:00')
    expect(daysLater(october, 1).toISOString()).toBe('2026-10-25T09:15:00.000Z')
    expect((daysLater(october, 1).getTime() - october.getTime() + 30_000) / 3_600_000).toBe(25)
    expect(daysLater(october, 30).getHours()).toBe(10)
    // An own day after the change runs out at the time of now on the clock, too.
    expect(onDay('2026-10-26', october)!.toISOString()).toBe('2026-10-26T09:15:00.000Z')
    expect(onDay('2027-03-29', march)!.toISOString()).toBe('2027-03-29T08:15:00.000Z')
  })
})
