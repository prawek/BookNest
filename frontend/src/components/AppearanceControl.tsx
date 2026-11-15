import { Droplets, Feather, Grid2X2, Laptop, Layers3, Moon, Palette, Sun } from 'lucide-react'
import { useAppearance, type AppStyle } from '../lib/theme'

const STYLES = [
  { key: 'soft', name: 'Editorial', Icon: Feather },
  { key: 'glass', name: 'Glass Cards', Icon: Layers3 },
  { key: 'liquid', name: 'Liquid Glass', Icon: Droplets },
  { key: 'minimal', name: 'Minimal', Icon: Grid2X2 },
] satisfies { key: AppStyle; name: string; Icon: typeof Feather }[]

export default function AppearanceControl() {
  const { theme, style, setTheme, setStyle } = useAppearance()

  return (
    <div className="appearance-control">
      <div className="appearance-group" role="group" aria-label="Тема сайта">
        <button className={theme === 'system' ? 'active' : ''} aria-pressed={theme === 'system'} onClick={() => setTheme('system')} title="Системная тема"><Laptop size={15} /> Система</button>
        <button className={theme === 'light' ? 'active' : ''} aria-pressed={theme === 'light'} onClick={() => setTheme('light')} title="Светлая тема"><Sun size={15} /> Светлая</button>
        <button className={theme === 'dark' ? 'active' : ''} aria-pressed={theme === 'dark'} onClick={() => setTheme('dark')} title="Тёмная тема"><Moon size={15} /> Тёмная</button>
      </div>
      <div className="appearance-style-row">
        <span><Palette size={14} /> Оформление</span>
        <div className="appearance-group style-choices" role="group" aria-label="Оформление">
          {STYLES.map(({ key, name, Icon }) => (
            <button key={key} className={style === key ? 'active' : ''} aria-pressed={style === key} onClick={() => setStyle(key)}><Icon size={14} /> {name}</button>
          ))}
        </div>
      </div>
    </div>
  )
}
