/** Where a profile picture is. */
export function avatarUrl(accountId: number, stamp: string | null | undefined): string | null {
  return stamp ? `/api/avatars/${accountId}?v=${encodeURIComponent(stamp)}` : null
}
