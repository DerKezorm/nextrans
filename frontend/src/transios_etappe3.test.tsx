// @vitest-environment jsdom
/**
 * nextrans-ios Etappe 3 in the web: the card "Mitteilungen auf deinen Geräten" of the module geraete under Mein Konto ›
 * Hinweise, after the mails (SRV-12): one box per device with a tick per kind, a tick kept at once, nextrans's own
 * sentence at the end, the way to Connections without devices, nothing while the app is off. The server's side is
 * `backend/tests/test_transios_etappe3.py`.
 */
import { makePage, windowWidth, type Page } from './drawers/harness'

let page: Page

const KINDS = [
  { id: 'new_files', title: 'Neue Dateien in geteilten Schubladen', hint: null, on: true, operator_only: false },
  { id: 'expiring', title: 'Eine Schublade läuft morgen ab', hint: null, on: true, operator_only: false },
  { id: 'picked_up', title: 'Jemand hat etwas abgeholt', hint: null, on: false, operator_only: false },
]

beforeEach(async () => {
  windowWidth(false)
  page = await makePage()
})

afterEach(() => {
  page.close()
})

const input = (testId: string) => page.$(testId) as HTMLInputElement

describe('SRV-12 the card "Mitteilungen auf deinen Geräten" under Hinweise', () => {
  it('SRV-12: after the mails, one box per device with checkboxes only, a tick kept at once, the sentence of nextrans', async () => {
    page.server.appDevices.devices = [{ id: 7, name: 'Kims iPhone', kind: 'iPhone', model: 'iPhone 16', push: true, chooses_kinds: true }]
    page.server.pushKinds.set(7, KINDS.map((kind) => ({ ...kind })))
    await page.open('/settings/notices')
    const mails = page.$('notices-card')!
    const card = page.$('devices-push-card')!
    expect(mails.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(card.textContent).toContain('Mitteilungen auf deinen Geräten')
    expect(card.textContent).toContain('Kims iPhone')
    expect(page.$('notice-devices-hint')!.textContent).toBe('Mitteilungen auf iPhone und iPad wählst du je Gerät, unabhängig von den Mails oben.')
    const rows = KINDS.map((kind) => input(`devices-push-7-${kind.id}`))
    expect(rows.map((row) => [row.type, row.checked])).toEqual([
      ['checkbox', true],
      ['checkbox', true],
      ['checkbox', false],
    ])
    expect(card.querySelector('[role="switch"]')).toBeNull()
    await page.click(input('devices-push-7-picked_up'))
    expect(page.server.calls.find((call) => call.method === 'PUT' && call.path === '/api/app-devices/7/push-kinds')!.body).toEqual({ picked_up: true })
    expect(input('devices-push-7-picked_up').checked).toBe(true)
    expect(page.$('devices-push-saved')).not.toBeNull()
    // The mails keep their own ticks.
    expect(page.server.calls.some((call) => call.method === 'PUT' && call.path === '/api/me/notices')).toBe(false)
  })

  it('SRV-12: the area says both ways; without a device the way to Connections', async () => {
    await page.open('/settings/notices')
    expect(page.$('devices-push-none')).not.toBeNull()
    expect(page.$('devices-push-connections')!.getAttribute('href')).toBe('/settings/connections')
    expect(document.body.textContent).toContain('Welche Hinweise du per Mail und auf deinen Geräten bekommst.')
  })

  it('SRV-12: no card while the operator has the app switched off', async () => {
    page.server.appDevices.has_app = false
    await page.open('/settings/notices')
    expect(page.$('notices-card')).not.toBeNull()
    expect(page.$('devices-push-card')).toBeNull()
  })
})
