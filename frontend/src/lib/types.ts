export type Progress = {
  chapter_index: number
  scroll_percent: number
  updated_at?: string | null
}

export type BookSummary = {
  id: number
  title: string
  author?: string | null
  filename: string
  file_format: string
  total_chars: number
  chapter_count: number
  created_at: string
  updated_at: string
  progress?: Progress | null
}

export type Chapter = { title: string; text: string; format?: 'plain' | 'markdown' }
export type BookDetail = BookSummary & { chapters: Chapter[] }

export type Bookmark = {
  id: number
  book_id: number
  chapter_index: number
  scroll_percent: number
  label?: string | null
  excerpt?: string | null
  created_at: string
}

export type ReaderSettings = {
  fontFamily: 'literata' | 'georgia' | 'sans' | 'humanist' | 'mono'
  fontSize: number
  lineHeight: number
  contentWidth: number
  letterSpacing: number
  paragraphSpacing: number
  textAlign: 'left' | 'justify'
  focusMode: boolean
}

export type AppTheme = 'system' | 'light' | 'dark'
export type AppStyle = 'soft' | 'glass' | 'liquid' | 'minimal'
export type ResolvedTheme = 'light' | 'dark'
export type PageColors = { background: string; accent: string }
export type AppearancePreferences = ReaderSettings & {
  uiTheme?: AppTheme
  uiStyle?: AppStyle
  pageColors?: Partial<Record<ResolvedTheme, PageColors>>
  // Older clients saved palette names instead of colors.
  theme?: string
  pageThemes?: Partial<Record<ResolvedTheme, string>>
}


export type TtsVoice = {
  id: string
  name: string
  language: string
  description: string
  gender: 'female' | 'male' | 'auto'
}

export type TtsWordBoundary = { start: number; duration: number; text: string }
export type TtsNarration = { audio: string; mime_type?: string; boundaries: TtsWordBoundary[] }
