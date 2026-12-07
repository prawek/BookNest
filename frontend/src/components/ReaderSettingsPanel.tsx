import { AlignJustify, AlignLeft, Minus, Plus, X } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { ReaderSettings } from '../lib/types'
import AppearanceControl from './AppearanceControl'
import { useAppearance } from '../lib/theme'
import { DEFAULT_COLORS, isHexColor, MAX_READER_FONT_SIZE, MIN_READER_FONT_SIZE } from '../lib/appearance'

const FONTS: { key: ReaderSettings['fontFamily']; name: string; sample: string }[] = [
  { key: 'literata', name: 'Книжный', sample: 'Aa' },
  { key: 'georgia', name: 'Georgia', sample: 'Aa' },
  { key: 'humanist', name: 'Humanist', sample: 'Aa' },
  { key: 'sans', name: 'Sans', sample: 'Aa' },
  { key: 'mono', name: 'Mono', sample: 'Aa' },
]

function ColorField({ label, value, onChange }: { label: string; value: string; onChange: (color: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null)
  const id = useId()
  return (
    <div className="color-field">
      <label htmlFor={id}>{label}</label>
      <div className="color-inputs">
        <input id={id} type="color" value={value} onChange={(event) => onChange(event.target.value)} />
        <input
          type="text" aria-label={`${label} в HEX`} spellCheck={false} autoComplete="off"
          value={draft ?? value} maxLength={7}
          onChange={(event) => {
            const text = event.target.value
            setDraft(text)
            const hex = text.startsWith('#') ? text : '#' + text
            if (isHexColor(hex)) onChange(hex.toLowerCase())
          }}
          onBlur={() => setDraft(null)}
          onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur() }}
        />
      </div>
    </div>
  )
}

export default function ReaderSettingsPanel({
  open,
  settings,
  onChange,
  onClose,
  inReader = true,
}: {
  open: boolean
  settings: ReaderSettings
  onChange: (next: ReaderSettings) => void
  onClose: () => void
  inReader?: boolean
}) {
  const { resolvedTheme, colors, setColors } = useAppearance()
  const headingId = useId()
  const closeRef = useRef<HTMLButtonElement>(null)
  const set = <K extends keyof ReaderSettings>(key: K, value: ReaderSettings[K]) => onChange({ ...settings, [key]: value })

  useEffect(() => {
    if (!open) return
    const trigger = document.activeElement
    closeRef.current?.focus({ preventScroll: true })
    return () => {
      if (trigger instanceof HTMLElement && trigger.getClientRects().length) trigger.focus({ preventScroll: true })
    }
  }, [open])

  return (
    <aside id="appearance-settings" className={`reader-panel settings-panel ${open ? 'open' : ''}`} role="dialog" aria-labelledby={headingId} aria-hidden={!open}>
      <div className="panel-head">
        <h3 id={headingId}>{inReader ? 'Настройки чтения' : 'Настройки'}</h3>
        <button ref={closeRef} className="icon-btn" onClick={onClose} aria-label="Закрыть настройки"><X size={18} /></button>
      </div>

      <div className="settings-scroll">
        <div className="setting-section app-appearance-section">
          <label>Интерфейс сайта</label>
          <AppearanceControl />
        </div>

        <div className="setting-section" key={resolvedTheme}>
          <div className="setting-label">
            <span>Цвета</span>
            <button type="button" className="reset-colors" onClick={() => setColors(DEFAULT_COLORS[resolvedTheme])}>Сбросить цвета</button>
          </div>
          <div className="color-fields">
            <ColorField label="Цвет страницы" value={colors.background} onChange={(background) => setColors({ ...colors, background })} />
            <ColorField label="Акцентный цвет" value={colors.accent} onChange={(accent) => setColors({ ...colors, accent })} />
          </div>
        </div>

        <div className="setting-section">
          <label>Шрифт</label>
          <div className="font-grid">
            {FONTS.map((font) => (
              <button key={font.key} className={`font-choice ${settings.fontFamily === font.key ? 'active' : ''} font-${font.key}`} aria-pressed={settings.fontFamily === font.key} onClick={() => set('fontFamily', font.key)}>
                <b aria-hidden="true">{font.sample}</b><span>{font.name}</span>
              </button>
            ))}
          </div>
        </div>

        <div className="setting-section stepper-row">
          <label>Размер текста</label>
          <div className="stepper">
            <button aria-label="Уменьшить размер текста" disabled={settings.fontSize <= MIN_READER_FONT_SIZE} onClick={() => set('fontSize', Math.max(MIN_READER_FONT_SIZE, settings.fontSize - 1))}><Minus size={15} /></button>
            <output>{settings.fontSize} px</output>
            <button aria-label="Увеличить размер текста" disabled={settings.fontSize >= MAX_READER_FONT_SIZE} onClick={() => set('fontSize', Math.min(MAX_READER_FONT_SIZE, settings.fontSize + 1))}><Plus size={15} /></button>
          </div>
        </div>

        <div className="setting-section slider-setting">
          <div className="setting-label"><label>Межстрочный интервал</label><output>{settings.lineHeight.toFixed(2)}</output></div>
          <input type="range" min="1.3" max="2.25" step="0.05" value={settings.lineHeight} onChange={(e) => set('lineHeight', Number(e.target.value))} />
        </div>

        <div className="setting-section slider-setting">
          <div className="setting-label"><label>Ширина страницы</label><output>{settings.contentWidth}px</output></div>
          <input type="range" min="520" max="1080" step="20" value={settings.contentWidth} onChange={(e) => set('contentWidth', Number(e.target.value))} />
        </div>

        <div className="setting-section slider-setting">
          <div className="setting-label"><label>Интервал абзацев</label><output>{settings.paragraphSpacing.toFixed(1)}em</output></div>
          <input type="range" min="0.35" max="1.8" step="0.05" value={settings.paragraphSpacing} onChange={(e) => set('paragraphSpacing', Number(e.target.value))} />
        </div>

        <div className="setting-section slider-setting">
          <div className="setting-label"><label>Разрядка букв</label><output>{settings.letterSpacing.toFixed(2)}px</output></div>
          <input type="range" min="-0.4" max="1.2" step="0.05" value={settings.letterSpacing} onChange={(e) => set('letterSpacing', Number(e.target.value))} />
        </div>

        <div className="setting-section">
          <label>Выравнивание</label>
          <div className="segmented two">
            <button className={settings.textAlign === 'left' ? 'active' : ''} onClick={() => set('textAlign', 'left')}><AlignLeft size={16} /> По левому</button>
            <button className={settings.textAlign === 'justify' ? 'active' : ''} onClick={() => set('textAlign', 'justify')}><AlignJustify size={16} /> По ширине</button>
          </div>
        </div>

        {inReader && <div className="setting-section toggle-row">
          <div><label>Режим фокусировки</label><span>Скрывает лишние элементы во время чтения</span></div>
          <button className={`toggle ${settings.focusMode ? 'on' : ''}`} onClick={() => set('focusMode', !settings.focusMode)} role="switch" aria-checked={settings.focusMode} aria-label="Режим фокусировки"><i /></button>
        </div>}
      </div>
    </aside>
  )
}
