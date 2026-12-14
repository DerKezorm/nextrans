/**
 * The preview on the server (`backend/app/routers/previews.py`): what it shows of a file (opening it sees it, TRANS-8
 * AC-2; it is never a pickup, AC-7), the beginning of a text, and the small pictures of tiles and the strip.
 */
import { api } from '../api/client'

/** `none`: "Keine Vorschau für diese Datei" (AC-5). HEIC and SVG are pictures here: the server serves them as such. */
export type PreviewKind = 'image' | 'video' | 'audio' | 'pdf' | 'text' | 'none'

export type Described = { id: number; kind: PreviewKind; type: string; content: string }

export const previewApi = {
  describe: (entryId: number) => api<Described>(`/api/previews/entries/${entryId}`),
  text: (entryId: number) => api<{ text: string; cut: boolean }>(`/api/previews/entries/${entryId}/text`),
}

/** The small picture of a picture file (tiles, the strip of the viewer), marked with the file's bytes (TRANS-5). */
export function thumbUrl(entry: { id: number; stamp?: string }): string {
  return `/api/previews/entries/${entry.id}/thumb?s=${encodeURIComponent(entry.stamp ?? '')}`
}

const PICTURES = new Set(['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'heic', 'heif', 'avif'])

/** Whether a file may have a small picture, by its ending: the server decides by its bytes, a guess spares requests. */
export function mayHaveThumb(name: string): boolean {
  const dot = name.lastIndexOf('.')
  return dot > 0 && PICTURES.has(name.slice(dot + 1).toLowerCase())
}
