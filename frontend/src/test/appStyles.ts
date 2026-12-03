/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/** The app's own stylesheet, for tests about how something looks.
 *
 * jsdom applies it (selectors, cascade, :focus-visible) but paints nothing
 * and leaves var() and color-mix() unresolved, and the axe contrast rule is
 * off in jsdom (see axe.ts). So colours are resolved here against the light
 * and dark theme tokens and the WCAG contrast ratio is worked out by hand.
 */
const CSS = readFileSync(resolve(__dirname, '../index.css'), 'utf8')

/** Adds the stylesheet to the page; returns a function that takes it off. */
export function addAppStyles(): () => void {
  const style = document.createElement('style')
  style.textContent = CSS
  document.head.appendChild(style)
  return () => style.remove()
}

export type Theme = 'light' | 'dark'

type Rgb = [number, number, number]

// Each colour token is declared twice: the light :root block first, then
// the dark theme's block.
function themeTokens(theme: Theme): Record<string, string> {
  const tokens: Record<string, string> = {}
  const seen: Record<string, number> = {}
  for (const [, name, value] of CSS.matchAll(/(--[\w-]+):\s*([^;]+);/g)) {
    seen[name] = (seen[name] ?? 0) + 1
    if (seen[name] === 1 || (theme === 'dark' && seen[name] === 2)) tokens[name] = value.trim()
  }
  return tokens
}

function resolveColor(value: string, tokens: Record<string, string>): Rgb {
  const v = value.trim()
  const variable = v.match(/^var\((--[\w-]+)\)$/)
  if (variable) {
    if (!tokens[variable[1]]) throw new Error(`No token ${variable[1]}`)
    return resolveColor(tokens[variable[1]], tokens)
  }
  const mix = v.match(/^color-mix\(in srgb,\s*(.+?)\s+([\d.]+)%,\s*(.+)\)$/)
  if (mix) {
    const p = Number(mix[2]) / 100
    const a = resolveColor(mix[1], tokens)
    const b = resolveColor(mix[3], tokens)
    return [0, 1, 2].map((i) => a[i] * p + b[i] * (1 - p)) as Rgb
  }
  const hex = v.match(/^#([0-9a-f]{6})$/i)
  if (hex) return [0, 2, 4].map((i) => parseInt(hex[1].slice(i, i + 2), 16)) as Rgb
  const rgb = v.match(/^rgb\((\d+),\s*(\d+),\s*(\d+)\)$/)
  if (rgb) return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])]
  throw new Error(`Can't resolve colour ${v}`)
}

function luminance(c: Rgb): number {
  const [r, g, b] = c.map((x) => {
    const s = x / 255
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

/** Contrast of an element's text against the page background in a theme,
 * with any opacity on it or its ancestors blended in, as a browser paints it. */
export function textContrast(el: Element, theme: Theme): number {
  const tokens = themeTokens(theme)
  const bg = resolveColor('var(--bg)', tokens)
  const fg = resolveColor(getComputedStyle(el).color, tokens)
  let alpha = 1
  for (let node: Element | null = el; node; node = node.parentElement) {
    alpha *= Number(getComputedStyle(node).opacity || 1)
  }
  const painted = [0, 1, 2].map((i) => fg[i] * alpha + bg[i] * (1 - alpha)) as Rgb
  const [hi, lo] = [luminance(painted), luminance(bg)].sort((a, b) => b - a)
  return (hi + 0.05) / (lo + 0.05)
}
