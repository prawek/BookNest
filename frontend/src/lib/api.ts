import type { Bookmark, BookDetail, BookSummary, AppearancePreferences, TtsVoice, TtsNarration } from './types'

class HttpError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    throw new HttpError(payload?.detail || `Ошибка ${response.status}`, response.status)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

let tail = Promise.resolve()

async function voiceRequest<T>(path: string, text: string, voice: string, rate: number, signal: AbortSignal): Promise<T> {
  const operation = tail.then(async () => {
    signal.throwIfAborted()
    const deadline = AbortSignal.timeout(120000)
    try {
      const result = await fetch(path, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, voice, rate }), signal: AbortSignal.any([signal, deadline]),
      })
      if (!result.ok) {
        const payload = await result.json().catch(() => null)
        const fallback = result.status === 429 ? 'Диктор занят. Повторите позже.' : 'Диктор недоступен. Проверьте запуск RHVoice.'
        throw new HttpError(payload?.detail || fallback, result.status)
      }
      return (path.endsWith('/speech') ? await result.blob() : await result.json()) as T
    } catch (error) {
      signal.throwIfAborted()
      if (deadline.aborted) throw new Error('Время ожидания RHVoice истекло. Повторите позже.')
      if (error instanceof TypeError) throw new Error('Нет связи с сервером BookNest.')
      throw error
    }
  })
  tail = operation.then(() => undefined, () => undefined)
  return operation
}

function ttsNarration(text: string, voice: string, rate: number, signal: AbortSignal) {
  return voiceRequest<TtsNarration>('/api/tts/narration', text, voice, rate, signal)
}

export const api = {
  books: () => request<BookSummary[]>('/api/books'),
  book: (id: number) => request<BookDetail>(`/api/books/${id}`),
  bookPdfUrl: (id: number) => `/api/books/${id}/pdf`,
  upload: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return request<BookDetail>('/api/books/upload', { method: 'POST', body: form })
  },
  importUrl: (url: string) => request<BookDetail>('/api/books/import-url', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url })
  }),
  updateBook: (id: number, body: { title?: string; author?: string | null }) =>
    request<BookDetail>(`/api/books/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }),
  deleteBook: (id: number) => request<void>(`/api/books/${id}`, { method: 'DELETE' }),
  saveProgress: (id: number, chapter_index: number, scroll_percent: number) =>
    request(`/api/books/${id}/progress`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ chapter_index, scroll_percent })
    }),
  bookmarks: (id: number) => request<Bookmark[]>(`/api/books/${id}/bookmarks`),
  addBookmark: (id: number, payload: Omit<Bookmark, 'id' | 'book_id' | 'created_at'>) =>
    request<Bookmark>(`/api/books/${id}/bookmarks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }),
  removeBookmark: (id: number) => request<void>(`/api/bookmarks/${id}`, { method: 'DELETE' }),
  preferences: () => request<{ settings: AppearancePreferences }>('/api/preferences'),
  savePreferences: (settings: AppearancePreferences) =>
    request<{ settings: AppearancePreferences }>('/api/preferences', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ settings })
    }),
  ttsVoices: () => request<TtsVoice[]>('/api/tts/voices'),
  ttsNarration,
  ttsAudio: (text: string, voice: string, rate: number, signal: AbortSignal) =>
    voiceRequest<Blob>('/api/tts/speech', text, voice, rate, signal)
}
