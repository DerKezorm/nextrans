/**
 * Settings › My account › Profile, the card "Dein Platz" (TRANS-12 AC-5, AC-8, EC-10): a bar, the sentence how much
 * the account takes in how many drawers and whether there is a limit, and a line per drawer with its expiry and size.
 * Everything in a drawer counts at its owner, also what editors put in; a drawer that ran out counts no more.
 *
 * The bar: with a limit, how much of it is taken; without one, the drawers side by side (how the room is shared out).
 */
import { HardDrive } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { shortDay } from '../drawers/time'
import { bytes } from '../lib/format'
import { Card } from '../vendor/nexui'
import { meApi, type Room } from './api'

export function RoomCard() {
  const { t, i18n } = useTranslation()
  const [room, setRoom] = useState<Room | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let live = true
    meApi
      .room()
      .then((found) => live && setRoom(found))
      .catch(() => live && setFailed(true))
    return () => {
      live = false
    }
  }, [])
  const lang = i18n.language
  const size = (value: number) => bytes(value, lang)

  let sentence = ''
  if (room) {
    const count = room.drawers.length
    if (room.used === 0 && count === 0) {
      sentence = room.room === null ? t('room.nothing') : t('room.nothingLimited', { room: size(room.room) })
    } else if (room.room === null) {
      sentence = t('room.free', { count, used: size(room.used) })
    } else {
      sentence = t('room.limited', { count, used: size(room.used), room: size(room.room), left: size(Math.max(0, room.room - room.used)) })
    }
  }
  const scale = room ? (room.room ?? room.used) : 0
  const share = (value: number) => (scale > 0 ? Math.min(100, (value / scale) * 100) : 0)

  return (
    <Card icon={HardDrive} title={t('room.title')} id="room" testId="room-card">
      {failed && (
        <p role="alert" className="m-0 text-sm text-bad-500">
          {t('errors.network')}
        </p>
      )}
      {room && (
        <>
          <div
            className="flex h-2.5 w-full overflow-hidden rounded-full bg-ink-800"
            role="img"
            aria-label={sentence}
            data-testid="room-bar"
          >
            {room.drawers.map((drawer, index) => (
              <span
                key={drawer.id}
                className="h-full"
                style={{ width: `${share(drawer.bytes)}%`, background: 'var(--color-accent-500)', opacity: index % 2 === 0 ? 1 : 0.7 }}
              />
            ))}
          </div>
          <p className="m-0 text-sm leading-5 text-mist-300" data-testid="room-sentence">
            {sentence}
          </p>
          {room.drawers.length > 0 && (
            <ul className="m-0 flex list-none flex-col gap-1 p-0" data-testid="room-drawers">
              {room.drawers.map((drawer) => (
                <li key={drawer.id} className="min-w-0 truncate text-sm leading-5 text-mist-400" data-testid="room-drawer">
                  <span className="text-mist-200">{drawer.name}</span>
                  {' · '}
                  {drawer.expires_at === null
                    ? t('drawer.content', { count: drawer.content_days ?? 0 })
                    : t('room.expires', { day: shortDay(new Date(drawer.expires_at), lang) })}
                  {' · '}
                  {size(drawer.bytes)}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  )
}
