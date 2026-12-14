/**
 * Sharing a drawer with accounts of this server (TRANS-7): the dialog talks to the module's routes under
 * `/api/sharing` through the app's client. The dialog's tick "Neuen Personen eine Mail schicken" is the app's own
 * (the module has no place for it): while it is off, every share the dialog makes carries `X-Nextrans-Share-Mail: off`
 * and the server sends no mail (`backend/app/services/sharing.py`).
 */
import { api } from '../api/client'
import type { ShareRequest } from '../vendor/nexteilen'

export const KIND = 'drawer'
export const MAIL_HEADER = 'X-Nextrans-Share-Mail'

let mailToNew = true
const listeners = new Set<() => void>()

/** The tick of the dialog, on whenever the dialog opens (AC-3: on from the start). */
export function mailToNewPeople(): boolean {
  return mailToNew
}

export function setMailToNewPeople(on: boolean): void {
  mailToNew = on
  for (const listener of [...listeners]) listener()
}

export function watchMailToNewPeople(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export const shareRequest: ShareRequest = <T>(path: string, init?: Parameters<ShareRequest>[1]) =>
  api<T>(path, {
    ...init,
    headers: init?.method === 'PUT' && !mailToNew ? { [MAIL_HEADER]: 'off' } : undefined,
  })

export const sharingApi = {
  /** Leaving a drawer somebody shared: the module's way, the own person taken out (AC-6). */
  leave: (drawerId: number, me: number) =>
    api<void>(`/api/sharing/${KIND}/${drawerId}/people/${me}`, {
      method: 'DELETE',
    }),
}
