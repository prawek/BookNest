import type { AppearancePreferences, AppStyle, AppTheme, PageColors, ReaderSettings, ResolvedTheme } from './types'

export const MIN_READER_FONT_SIZE = 10
export const MAX_READER_FONT_SIZE = 34

export const DEFAULT_READER_SETTINGS: ReaderSettings = {
  fontFamily: 'literata', fontSize: 19, lineHeight: 1.75,
  contentWidth: 760, letterSpacing: 0, paragraphSpacing: 1, textAlign: 'left', focusMode: false,
}
export const DEFAULT_COLORS: Record<ResolvedTheme, PageColors> = {
  light: { background: '#f4efe5', accent: '#4d725f' },
  dark: { background: '#1b1c1b', accent: '#8fae9d' },
}
const legacyColors = {
  light: { paper: DEFAULT_COLORS.light, ivory: { background: '#ece8dc', accent: '#575f92' }, sepia: { background: '#d9cbb4', accent: '#806143' } },
  dark: { night: DEFAULT_COLORS.dark, midnight: { background: '#111821', accent: '#8aaae0' }, dusk: { background: '#231d1b', accent: '#ccaa85' } },
}

export function isHexColor(value: unknown): value is string {
  return typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value)
}

export function savedColors(preferences: Partial<AppearancePreferences>, mode: ResolvedTheme): PageColors | undefined {
  const colors = preferences.pageColors?.[mode]
  if (isHexColor(colors?.background) && isHexColor(colors?.accent)) return colors
  const palettes: Record<string, PageColors> = legacyColors[mode]
  for (const name of [preferences.pageThemes?.[mode], preferences.theme]) {
    if (typeof name === 'string' && Object.hasOwn(palettes, name)) return palettes[name]
  }
}

function luminance(hex: string) {
  const [r, g, b] = [1, 3, 5].map((start) => {
    const channel = parseInt(hex.slice(start, start + 2), 16) / 255
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

export function pagePalette({ background, accent }: PageColors) {
  const bg = luminance(background)
  const highlight = luminance(accent)
  const dark = bg < 0.179
  const ink = bg < 0.1 ? '#e4e2dc' : bg > 0.3 ? '#2f2c27' : dark ? '#ffffff' : '#000000'
  const contrast = (Math.max(bg, highlight) + 0.05) / (Math.min(bg, highlight) + 0.05)
  return {
    dark, ink,
    accentInk: highlight < 0.179 ? '#ffffff' : '#000000',
    accentText: contrast >= 4.5 ? accent : ink,
  }
}

export type AppearanceState = {
  theme: AppTheme
  style: AppStyle
  systemDark: boolean
  pageColors: Record<ResolvedTheme, PageColors>
  readerSettings: ReaderSettings
}
export type AppearanceAction =
  | { type: 'theme'; theme: AppTheme }
  | { type: 'style'; style: AppStyle }
  | { type: 'system'; dark: boolean }
  | { type: 'colors'; colors: PageColors }
  | { type: 'settings'; settings: ReaderSettings }
  | { type: 'hydrate'; preferences: AppearancePreferences; preserveMode: boolean; preserveStyle: boolean; preservePages: boolean; preserveSettings: boolean }

export function resolveTheme(theme: AppTheme, systemDark: boolean): ResolvedTheme {
  return theme === 'system' ? (systemDark ? 'dark' : 'light') : theme
}
export function createAppearanceState(preferences: Partial<AppearancePreferences> = {}, systemDark = false): AppearanceState {
  const pageColors = {
    light: savedColors(preferences, 'light') ?? DEFAULT_COLORS.light,
    dark: savedColors(preferences, 'dark') ?? DEFAULT_COLORS.dark,
  }
  const readerSettings = { ...DEFAULT_READER_SETTINGS }
  for (const key of Object.keys(readerSettings) as (keyof ReaderSettings)[]) {
    if (preferences[key] !== undefined) Object.assign(readerSettings, { [key]: preferences[key] })
  }
  return {
    theme: ['light', 'dark', 'system'].includes(preferences.uiTheme ?? '') ? preferences.uiTheme! : 'system',
    style: ['soft', 'glass', 'liquid', 'minimal'].includes(preferences.uiStyle ?? '') ? preferences.uiStyle! : 'liquid',
    systemDark, pageColors, readerSettings,
  }
}
export function appearanceReducer(state: AppearanceState, action: AppearanceAction): AppearanceState {
  switch (action.type) {
    case 'theme': return { ...state, theme: action.theme }
    case 'style': return { ...state, style: action.style }
    case 'system': return { ...state, systemDark: action.dark }
    case 'settings': return { ...state, readerSettings: action.settings }
    case 'colors': {
      const mode = resolveTheme(state.theme, state.systemDark)
      return { ...state, pageColors: { ...state.pageColors, [mode]: action.colors } }
    }
    case 'hydrate': {
      const loaded = createAppearanceState(action.preferences, state.systemDark)
      return {
        ...state,
        theme: action.preserveMode ? state.theme : loaded.theme,
        style: action.preserveStyle ? state.style : loaded.style,
        pageColors: action.preservePages ? state.pageColors : loaded.pageColors,
        readerSettings: action.preserveSettings ? state.readerSettings : loaded.readerSettings,
      }
    }
  }
}
