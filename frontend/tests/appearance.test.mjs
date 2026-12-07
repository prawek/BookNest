import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import { appearanceReducer, createAppearanceState, DEFAULT_COLORS, pagePalette, resolveTheme } from '../src/lib/appearance.ts'

const light = { background: '#feeedc', accent: '#550080' }
const dark = { background: '#001122', accent: '#ee9988' }
const current = (state) => state.pageColors[resolveTheme(state.theme, state.systemDark)]
const select = (state, colors) => appearanceReducer(state, { type: 'colors', colors })
const hydrate = (state, preferences, flags = {}) => appearanceReducer(state, { type: 'hydrate', preferences, preserveMode: false, preserveStyle: false, preservePages: false, preserveSettings: false, ...flags })

test('changing colors keeps typography and the other mode intact', () => {
  let state = createAppearanceState({ uiTheme: 'light', fontSize: 26, focusMode: true })
  state = select(state, light)
  state = appearanceReducer(state, { type: 'theme', theme: 'dark' })
  assert.deepEqual(current(state), DEFAULT_COLORS.dark)
  state = select(state, dark)
  state = appearanceReducer(state, { type: 'theme', theme: 'light' })
  assert.deepEqual(current(state), light)
  assert.equal(state.readerSettings.fontSize, 26)
  assert.equal(state.readerSettings.focusMode, true)
  assert.deepEqual(select(state, DEFAULT_COLORS.light).pageColors, { light: DEFAULT_COLORS.light, dark })
})

test('custom colors never change the selected mode, even with an inverted background', () => {
  let state = select(createAppearanceState(), dark)
  assert.equal(state.theme, 'system')
  state = appearanceReducer(state, { type: 'system', dark: true })
  assert.deepEqual(current(state), DEFAULT_COLORS.dark)
  state = select(state, light)
  state = appearanceReducer(state, { type: 'system', dark: false })
  assert.deepEqual(current(state), dark)
  state = appearanceReducer(state, { type: 'theme', theme: 'light' })
  state = appearanceReducer(state, { type: 'system', dark: true })
  assert.deepEqual(current(state), dark)
})

test('saved colors, mode, style and typography round-trip via server preferences', () => {
  const saved = { uiTheme: 'dark', uiStyle: 'glass', fontFamily: 'mono', fontSize: 24, pageColors: { light, dark } }
  const state = hydrate(createAppearanceState(), JSON.parse(JSON.stringify(saved)))
  assert.deepEqual(state.pageColors, { light, dark })
  assert.equal(state.readerSettings.fontFamily, 'mono')
  assert.equal(state.readerSettings.fontSize, 24)
  assert.equal(state.theme, 'dark')
  assert.equal(state.style, 'glass')
})

test('late server preferences preserve local changes and load untouched settings', () => {
  const local = select(createAppearanceState({ uiTheme: 'light', uiStyle: 'minimal', fontSize: 30 }), light)
  const saved = { uiTheme: 'dark', uiStyle: 'soft', theme: 'sepia', fontSize: 27 }
  const flags = { preserveMode: true, preserveStyle: true, preservePages: true }
  const state = hydrate(local, saved, flags)
  assert.equal(state.theme, 'light')
  assert.equal(state.style, 'minimal')
  assert.deepEqual(current(state), light)
  assert.equal(state.readerSettings.fontSize, 27)
  assert.equal(hydrate(local, saved, { ...flags, preserveSettings: true }).readerSettings.fontSize, 30)
})

test('old themes supply the original background and accent until custom colors are saved', () => {
  const legacy = { theme: 'sepia', pageThemes: { light: 'night', dark: 'midnight' } }
  assert.deepEqual(createAppearanceState(legacy).pageColors, {
    light: { background: '#d9cbb4', accent: '#806143' },
    dark: { background: '#111821', accent: '#8aaae0' },
  })
  assert.deepEqual(createAppearanceState({ ...legacy, pageColors: { light, dark } }).pageColors, { light, dark })
})

test('invalid saved colors fall back to safe defaults', () => {
  for (const invalid of ['#fff', null, 123, '#ffeezz', 'red', '#12345678', ['#abcdef']]) {
    const pageColors = { light: { ...light, background: invalid }, dark: { ...dark, accent: invalid } }
    assert.deepEqual(createAppearanceState({ pageColors, theme: 'constructor' }).pageColors, DEFAULT_COLORS)
  }
})

test('text follows background brightness and button labels follow the accent', () => {
  assert.equal(pagePalette(dark).dark, true)
  assert.equal(pagePalette(light).dark, false)
  assert.equal(pagePalette(light).accentInk, '#ffffff')
  assert.equal(pagePalette(dark).accentInk, '#000000')
  assert.equal(pagePalette(light).accentText, light.accent)
  const same = pagePalette({ background: '#ffffff', accent: '#ffffff' })
  assert.equal(same.accentText, same.ink)
})

test('the initial loading screen uses the saved background on both routes', () => {
  const script = readFileSync(new URL('../index.html', import.meta.url), 'utf8').match(/<script>([\s\S]*?)<\/script>/)[1]
  const cases = [
    { uiTheme: 'light', theme: 'sepia' },
    { uiTheme: 'dark', theme: 'midnight', pageThemes: { dark: 'dusk' } },
    { uiTheme: 'system', pageThemes: { light: 'ivory', dark: 'night' } },
    { uiTheme: 'system', pageColors: { light, dark } },
    { uiTheme: 'dark', pageColors: { dark: light } },
    { uiTheme: 'light', pageColors: { light: { ...light, accent: 'invalid' } } },
  ]
  for (const saved of cases) for (const systemDark of [false, true]) for (const path of ['/', '/read/42']) {
    const state = createAppearanceState(saved, systemDark)
    const storage = { 'booknest-ui-theme': saved.uiTheme, 'booknest-reader-theme': saved.theme, 'booknest-page-themes': JSON.stringify(saved.pageThemes), 'booknest-page-colors': JSON.stringify(saved.pageColors) }
    const root = { dataset: {}, style: { setProperty(key, value) { this[key] = value } } }
    const meta = {}
    vm.runInNewContext(script, { document: { documentElement: root, querySelector: () => meta }, location: { pathname: path }, localStorage: { getItem: (key) => storage[key] ?? null }, matchMedia: () => ({ matches: systemDark }) })
    assert.equal(root.dataset.resolvedTheme, resolveTheme(state.theme, systemDark))
    assert.equal(root.style['--boot-bg'], current(state).background)
    assert.equal(meta.content, current(state).background)
    if (root.style['--reader-accent']) assert.equal(root.style['--reader-accent'], current(state).accent)
  }
})
