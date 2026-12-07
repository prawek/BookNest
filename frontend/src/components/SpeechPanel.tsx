import { ChevronDown, Pause, Play, Sparkles, Square, Timer, Volume2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { api } from '../lib/api'
import { alignSpeechBoundaries, bufferedSpeech, collectSpeechChunks, firstVisibleSpeechElement, NarrationBuffer, SPEECH_LOOKAHEAD, speechWordAt } from '../lib/speech'
import type { SpeechChunk, TimedSpeechWord } from '../lib/speech'
import type { TtsVoice } from '../lib/types'

type SpeechStatus = 'idle' | 'loading' | 'speaking' | 'paused'
type StartMode = 'beginning' | 'visible' | 'selected'
type ChapterPlayback = {
  chunks: SpeechChunk[]
  voice: string
  nextChunk: number
  completedLength: number
  totalLength: number
}
const START_OPTIONS: Record<StartMode, string> = {
  beginning: 'С начала главы',
  visible: 'С текущего места на странице',
  selected: 'С выбранного слова',
}
const SLEEP_OPTIONS = [0, 5, 10, 15, 30, 45, 60]
const FIRST_CHUNK_LENGTH = 360
const CHUNK_LENGTH = 1200

export default function SpeechPanel({ open, title, contentRef, onClose, onOpen, onPickStart }: {
  open: boolean
  title: string
  contentRef: RefObject<HTMLElement | null>
  onClose: () => void
  onOpen: () => void
  onPickStart: () => void
}) {
  const [voices, setVoices] = useState<TtsVoice[]>([])
  const [voiceId, setVoiceId] = useState(() => localStorage.getItem('booknest-neural-voice') || 'ru-RU-SvetlanaNeural')
  const [rate, setRate] = useState(() => {
    const saved = Number(localStorage.getItem('booknest-tts-rate') || '1')
    return Number.isFinite(saved) ? Math.max(0.7, Math.min(1.35, saved)) : 1
  })
  const [highlightEnabled, setHighlightEnabled] = useState(() => localStorage.getItem('booknest-tts-highlight') !== 'false')
  const [status, setStatus] = useState<SpeechStatus>('idle')
  const [progress, setProgress] = useState(0)
  const [error, setError] = useState('')
  const [previewing, setPreviewing] = useState(false)
  const [startMode, setStartMode] = useState<StartMode>('beginning')
  const [startElement, setStartElement] = useState<HTMLElement | null>(null)
  const [startExcerpt, setStartExcerpt] = useState('')
  const [picking, setPicking] = useState(false)
  const [timerOpen, setTimerOpen] = useState(false)
  const [sleepMinutes, setSleepMinutes] = useState(0)
  const [readingStarted, setReadingStarted] = useState(false)

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const chapterRef = useRef<ChapterPlayback | null>(null)
  const startSummaryRef = useRef<HTMLElement | null>(null)
  const timerButtonRef = useRef<HTMLButtonElement | null>(null)
  const sleepDeadlineRef = useRef(0)
  const abortRef = useRef<AbortController | null>(null)
  const objectUrlRef = useRef<string | null>(null)
  const finishCurrentRef = useRef<(() => void) | null>(null)
  const runRef = useRef(0)
  const frameRef = useRef<number | null>(null)
  const wordsRef = useRef<TimedSpeechWord[]>([])
  const highlightedRef = useRef<HTMLElement[]>([])
  const highlightEnabledRef = useRef(highlightEnabled)
  const rateRef = useRef(rate)
  const bufferRef = useRef<NarrationBuffer | null>(null)
  if (!bufferRef.current) bufferRef.current = new NarrationBuffer((text, voice, signal) => api.ttsNarration(text, voice, 1, signal))

  const selectedVoice = voices.find((voice) => voice.id === voiceId) || voices[0]

  useEffect(() => {
    const controller = new AbortController()
    api.ttsVoices()
      .then((items) => {
        if (controller.signal.aborted) return
        setVoices(items)
        if (items.length && !items.some((voice) => voice.id === voiceId)) setVoiceId(items[0].id)
      })
      .catch((e) => { if (!controller.signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [])

  useEffect(() => {
    localStorage.setItem('booknest-tts-rate', String(rate))
    rateRef.current = rate
    if (audioRef.current) audioRef.current.playbackRate = rate
  }, [rate])
  useEffect(() => { localStorage.setItem('booknest-neural-voice', voiceId) }, [voiceId])
  useEffect(() => {
    localStorage.setItem('booknest-tts-highlight', String(highlightEnabled))
    highlightEnabledRef.current = highlightEnabled
    syncHighlight()
  }, [highlightEnabled])

  const setHighlighted = (elements: HTMLElement[]) => {
    if (elements.length === highlightedRef.current.length && elements.every((element, index) => element === highlightedRef.current[index])) return
    highlightedRef.current.forEach((element) => element.classList.remove('speech-word-active'))
    elements.forEach((element) => element.classList.add('speech-word-active'))
    highlightedRef.current = elements
  }

  const syncHighlight = () => {
    const audio = audioRef.current
    const word = audio && !audio.ended && highlightEnabledRef.current ? speechWordAt(wordsRef.current, audio.currentTime) : undefined
    setHighlighted(word?.elements ?? [])
  }

  const cancelFrame = () => {
    if (frameRef.current !== null) cancelAnimationFrame(frameRef.current)
    frameRef.current = null
  }

  const followAudio = () => {
    cancelFrame()
    const tick = () => {
      syncHighlight()
      const audio = audioRef.current
      if (audio && !audio.paused && !audio.ended) frameRef.current = requestAnimationFrame(tick)
      else frameRef.current = null
    }
    tick()
  }

  const clearAudio = () => {
    cancelFrame()
    wordsRef.current = []
    setHighlighted([])
    const audio = audioRef.current
    if (audio && objectUrlRef.current) {
      audio.onplaying = audio.onpause = audio.ontimeupdate = audio.onseeked = audio.onended = audio.onerror = null
      audio.pause()
      audio.removeAttribute('src')
      audio.load()
    }
    finishCurrentRef.current?.()
    finishCurrentRef.current = null
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current)
      objectUrlRef.current = null
    }
  }

  const cancelPlayback = (preserveSynthesis = false) => {
    runRef.current += 1
    abortRef.current?.abort()
    abortRef.current = null
    clearAudio()
    if (!preserveSynthesis) bufferRef.current?.cancelPending()
  }

  const stop = () => {
    cancelPlayback()
    chapterRef.current = null
    setReadingStarted(false)
    setStatus('idle')
    setProgress(0)
    setError('')
    setPreviewing(false)
  }

  useEffect(() => () => cancelPlayback(), [])

  useEffect(() => {
    if (!readingStarted || !sleepMinutes) return
    const duration = sleepMinutes * 60_000
    sleepDeadlineRef.current = Date.now() + duration
    const timeout = setTimeout(stop, duration)
    return () => {
      clearTimeout(timeout)
      sleepDeadlineRef.current = 0
    }
  }, [readingStarted, sleepMinutes])

  useEffect(() => { if (!open) setTimerOpen(false) }, [open])

  const stopIfTimerExpired = () => {
    if (!sleepDeadlineRef.current || Date.now() < sleepDeadlineRef.current) return false
    stop()
    return true
  }

  useEffect(() => {
    if (!open || status !== 'idle' || !selectedVoice || !contentRef.current) return
    bufferRef.current!.cancelPending()
    const from = startMode === 'visible' ? firstVisibleSpeechElement(contentRef.current) : startMode === 'selected' ? startElement : null
    if (startMode !== 'beginning' && !from) return
    const chunks = collectSpeechChunks(contentRef.current, CHUNK_LENGTH, from, FIRST_CHUNK_LENGTH, SPEECH_LOOKAHEAD)
    chunks.forEach((chunk) => { void bufferRef.current!.load(chunk.text, selectedVoice.id).catch(() => undefined) })
  }, [open, selectedVoice?.id, startMode, startElement, contentRef])

  useEffect(() => {
    const root = contentRef.current
    if (!picking || !root) return
    root.classList.add('speech-picking')
    const elements = [...root.querySelectorAll<HTMLElement>('[data-speech-content] [data-speech-word], [data-speech-content] .katex')]
    const previousTabIndices = elements.map((element) => element.getAttribute('tabindex'))
    elements.forEach((element) => element.setAttribute('tabindex', '0'))
    firstVisibleSpeechElement(root)?.focus({ preventScroll: true })

    const choose = (event: MouseEvent | KeyboardEvent) => {
      if (event instanceof KeyboardEvent && event.key !== 'Enter' && event.key !== ' ') return
      const element = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-speech-word], .katex') : null
      if (!element || !root.contains(element)) return
      const chunks = collectSpeechChunks(root, CHUNK_LENGTH, element, FIRST_CHUNK_LENGTH, 1)
      if (!chunks.length) return
      event.preventDefault()
      event.stopPropagation()
      setStartElement(element)
      setStartExcerpt(chunks[0].text.slice(0, 110))
      setStartMode('selected')
      setPicking(false)
      onOpen()
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      setPicking(false)
      onOpen()
    }
    root.addEventListener('click', choose, true)
    root.addEventListener('keydown', choose, true)
    document.addEventListener('keydown', escape, true)
    return () => {
      root.classList.remove('speech-picking')
      elements.forEach((element, index) => {
        const previous = previousTabIndices[index]
        if (previous === null) element.removeAttribute('tabindex')
        else element.setAttribute('tabindex', previous)
      })
      root.removeEventListener('click', choose, true)
      root.removeEventListener('keydown', choose, true)
      document.removeEventListener('keydown', escape, true)
    }
  }, [picking, contentRef, onOpen])

  const chooseStartMode = (mode: StartMode) => {
    if (mode === 'selected') {
      stop()
      setPicking(true)
      onPickStart()
    } else {
      setStartMode(mode)
    }
  }

  const playAudio = async (blob: Blob, token: number, words: TimedSpeechWord[] = [], onProgress?: (fraction: number) => void) => {
    if (token !== runRef.current || stopIfTimerExpired()) return
    wordsRef.current = words
    // Keep autoplay permission on the same player across fragment changes.
    const audio = audioRef.current ??= new Audio()
    objectUrlRef.current = URL.createObjectURL(blob)
    audio.preload = 'auto'
    audio.src = objectUrlRef.current
    audio.playbackRate = rateRef.current
    audio.preservesPitch = true
    await new Promise<void>((resolve, reject) => {
      finishCurrentRef.current = resolve
      audio.onplaying = () => {
        if (stopIfTimerExpired()) return
        if (onProgress) setReadingStarted(true)
        setStatus('speaking')
        setError(onProgress && !words.length ? 'Сервис не вернул метки слов. Чтение продолжится без подсветки.' : '')
        followAudio()
      }
      audio.onpause = () => {
        cancelFrame()
        syncHighlight()
        if (audio.paused && !audio.ended) setStatus('paused')
      }
      audio.onseeked = syncHighlight
      audio.ontimeupdate = () => {
        if (stopIfTimerExpired()) return
        syncHighlight()
        if (Number.isFinite(audio.duration) && audio.duration > 0) onProgress?.(audio.currentTime / audio.duration)
      }
      audio.onended = () => { cancelFrame(); setHighlighted([]); finishCurrentRef.current = null; resolve() }
      audio.onerror = () => { finishCurrentRef.current = null; reject(new Error('Не удалось воспроизвести аудио')) }
      audio.play().catch((error) => {
        if (token !== runRef.current) return
        if (error instanceof DOMException && error.name === 'NotAllowedError') {
          setStatus('paused')
          setError('Браузер ждёт подтверждения. Нажмите «Продолжить».')
        } else {
          reject(error)
        }
      })
    })
    if (token === runRef.current) clearAudio()
  }

  const playChapter = async (chapter: ChapterPlayback) => {
    const token = runRef.current
    const controller = new AbortController()
    abortRef.current = controller
    setError('')
    setStatus('loading')
    const updateProgress = (length: number) => setProgress(Math.round((length / chapter.totalLength) * 100))
    const load = (chunk: SpeechChunk) => bufferRef.current!.load(chunk.text, chapter.voice)
    try {
      for await (const { chunk, narration } of bufferedSpeech(chapter.chunks.slice(chapter.nextChunk), load, controller.signal)) {
        if (token !== runRef.current) return
        const words = alignSpeechBoundaries(chunk, narration.boundaries)
        await playAudio(narration.blob, token, words,
          (fraction) => updateProgress(chapter.completedLength + fraction * chunk.text.length))
        if (token !== runRef.current) return
        chapter.nextChunk += 1
        chapter.completedLength += chunk.text.length
        updateProgress(chapter.completedLength)
        setStatus('loading')
      }
      if (token === runRef.current) {
        chapterRef.current = null
        setReadingStarted(false)
        setStatus('idle')
      }
    } catch (e) {
      if (token !== runRef.current) return
      cancelPlayback()
      updateProgress(chapter.completedLength)
      setStatus('paused')
      setError(e instanceof Error ? e.message : 'Не удалось загрузить озвучивание')
    } finally {
      if (token === runRef.current) abortRef.current = null
    }
  }

  const start = () => {
    if (!selectedVoice || !contentRef.current) return
    const from = startMode === 'visible' ? firstVisibleSpeechElement(contentRef.current) : startMode === 'selected' ? startElement : null
    if (startMode !== 'beginning' && !from) {
      setError('Прокрутите страницу к нужному тексту или выберите слово для начала чтения.')
      return
    }
    const chunks = collectSpeechChunks(contentRef.current, CHUNK_LENGTH, from, FIRST_CHUNK_LENGTH)
    if (!chunks.length) { setError('Выберите другое слово для начала чтения.'); return }
    cancelPlayback(true)
    setProgress(0)
    const chapter = {
      chunks, voice: selectedVoice.id, nextChunk: 0, completedLength: 0,
      totalLength: chunks.reduce((sum, chunk) => sum + chunk.text.length, 0),
    }
    chapterRef.current = chapter
    void playChapter(chapter)
  }

  const togglePause = () => {
    if (stopIfTimerExpired()) return
    if (status === 'paused' && !objectUrlRef.current && chapterRef.current) {
      void playChapter(chapterRef.current)
      return
    }
    const audio = audioRef.current
    if (!audio) return
    if (status === 'paused') {
      const token = runRef.current
      audio.play().catch(() => { if (token === runRef.current) setError('Не удалось продолжить воспроизведение') })
    } else if (status === 'speaking') {
      audio.pause()
      setStatus('paused')
    }
  }

  const preview = async () => {
    if (!selectedVoice) return
    stop()
    const token = runRef.current
    setPreviewing(true)
    setError('')
    setStatus('loading')
    try {
      const controller = new AbortController()
      abortRef.current = controller
      const phrase = /ru-RU/.test(selectedVoice.id) ? 'Здравствуйте. Так звучит выбранный голос в BookNest.' : 'Hello. This is the selected BookNest reading voice.'
      const blob = await api.ttsAudio(phrase, selectedVoice.id, 1, controller.signal)
      if (token !== runRef.current) return
      await playAudio(blob, token)
      if (token === runRef.current) setStatus('idle')
    } catch (e) {
      if (token !== runRef.current) return
      clearAudio()
      setStatus('idle')
      setError(e instanceof Error ? e.message : 'Не удалось прослушать голос')
    } finally {
      if (token === runRef.current) {
        setPreviewing(false)
        abortRef.current = null
      }
    }
  }

  if (picking) return (
    <div className="speech-pick-hint" role="region" aria-label="Выбор начала чтения">
      <span>Нажмите на слово, с которого читать</span>
      <button className="btn ghost" onClick={() => { setPicking(false); onOpen() }}>Отмена</button>
    </div>
  )
  if (!open) return null

  return (
    <aside className="speech-panel neural-speech-panel" role="dialog" aria-label="Диктор">
      <div className="speech-head">
        <div><span className="eyebrow">Neural reader</span><h3>Живое озвучивание</h3></div>
        <button className="icon-btn" onClick={onClose} aria-label="Закрыть"><X size={18} /></button>
      </div>

      <div className="speech-now">
        <span><Sparkles size={16} /></span>
        <div><strong>{title}</strong><small>{status === 'loading' ? 'Готовлю следующий фрагмент…' : status === 'paused' ? 'На паузе' : status === 'speaking' ? (previewing ? 'Демонстрация голоса' : 'Читаю вслух') : 'Готов к чтению'}</small></div>
      </div>
      <div className="speech-progress"><i style={{ width: `${progress}%` }} /></div>

      <div className="speech-field" role="group" aria-labelledby="speech-start-label">
        <span id="speech-start-label">Начать чтение</span>
        <details className="speech-start-menu" onBlur={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false
        }} onKeyDown={(e) => {
          if (e.key !== 'Escape' || !e.currentTarget.open) return
          e.stopPropagation()
          e.currentTarget.open = false
          startSummaryRef.current?.focus()
        }}>
          <summary ref={startSummaryRef}>
            {START_OPTIONS[startMode]} <ChevronDown size={16} aria-hidden="true" />
          </summary>
          <div className="speech-start-options">
            {(Object.keys(START_OPTIONS) as StartMode[]).map((mode) => (
              <button type="button" key={mode} aria-pressed={mode === startMode} onClick={(e) => {
                e.currentTarget.closest('details')!.open = false
                startSummaryRef.current?.focus()
                chooseStartMode(mode)
              }}>{START_OPTIONS[mode]}</button>
            ))}
          </div>
        </details>
        {startMode === 'selected' && <p className="speech-start-excerpt">«{startExcerpt}…»</p>}
        {startMode === 'visible' && <p className="speech-start-excerpt">Чтение начнётся с первого видимого слова при запуске.</p>}
      </div>

      <label className="speech-field voice-field">
        <span>Neural-голос</span>
        <div className="voice-select-row">
          <select value={selectedVoice?.id || ''} onChange={(e) => setVoiceId(e.target.value)} disabled={!voices.length}>
            {voices.map((voice) => <option key={voice.id} value={voice.id}>{voice.name} · {voice.description}</option>)}
          </select>
          <button className="voice-preview" onClick={preview} disabled={!selectedVoice || status === 'loading'} title="Прослушать голос"><Volume2 size={16} /></button>
        </div>
        {selectedVoice && <small className="voice-description">{selectedVoice.language} · {selectedVoice.gender === 'female' ? 'женский' : 'мужской'} · {selectedVoice.description}</small>}
      </label>

      <label className="speech-field"><span>Скорость <b>{rate.toLocaleString('ru-RU', { maximumFractionDigits: 2 })}×</b></span><input aria-label="Скорость чтения" type="range" min="0.7" max="1.35" step="0.05" value={rate} onChange={(e) => setRate(Number(e.target.value))} /></label>
      <div className="speech-highlight-setting toggle-row">
        <div><span id="speech-highlight-label">Подсветка слов</span><small>Выделять слова во время чтения</small></div>
        <button type="button" className={`toggle ${highlightEnabled ? 'on' : ''}`} role="switch" aria-checked={highlightEnabled}
          aria-labelledby="speech-highlight-label" onClick={() => setHighlightEnabled(!highlightEnabled)}><i /></button>
      </div>
      {error && <div className="speech-error" role="status">{error}</div>}

      <div className="speech-actions">
        <button className="btn primary" onClick={status === 'idle' ? start : togglePause}
          disabled={status === 'loading' || (status === 'idle' && !selectedVoice)}>
          {status === 'speaking' ? <Pause size={17} /> : status === 'loading' ? <i className="spinner" aria-hidden="true" /> : <Play size={17} />}
          {status === 'paused' ? 'Продолжить' : status === 'speaking' ? 'Пауза' : status === 'loading' ? 'Загрузка…' : startMode === 'beginning' ? 'Читать главу' : 'Читать отсюда'}
        </button>
        <button className="btn ghost speech-icon-action" onClick={stop} disabled={status === 'idle'} aria-label="Стоп" title="Стоп">
          <Square size={15} fill="currentColor" aria-hidden="true" />
        </button>
        <button ref={timerButtonRef} className={`btn ghost speech-icon-action${sleepMinutes ? ' timer-active' : ''}`}
          onClick={() => setTimerOpen(!timerOpen)} aria-expanded={timerOpen} aria-controls="speech-timer-options"
          aria-label="Таймер остановки" title={sleepMinutes ? `Таймер остановки · ${sleepMinutes} мин` : 'Таймер остановки'}>
          <Timer size={19} aria-hidden="true" />
        </button>
      </div>
      <div id="speech-timer-options" className="speech-timer-options" role="group" aria-label="Время до остановки" hidden={!timerOpen}
        onKeyDown={(e) => {
          if (e.key !== 'Escape') return
          e.stopPropagation()
          setTimerOpen(false)
          timerButtonRef.current?.focus()
        }}>
        {SLEEP_OPTIONS.map((minutes) => (
          <button type="button" key={minutes} aria-pressed={minutes === sleepMinutes} onClick={() => {
            setSleepMinutes(minutes)
            setTimerOpen(false)
            timerButtonRef.current?.focus()
          }}>{minutes ? `${minutes} мин` : 'Без таймера'}</button>
        ))}
      </div>
      <p className="speech-note">Озвучивание создаётся neural-сервисом на сервере, поэтому для диктора нужен интернет.</p>
    </aside>
  )
}
