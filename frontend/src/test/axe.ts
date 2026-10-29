import axe from 'axe-core'
import { expect } from 'vitest'

/** S-N5.1: no WCAG 2.1 A or AA violations axe can find in what's rendered.
 *
 * jsdom does no layout or painting, so color contrast can't be measured
 * here and that rule is off; contrast needs a check in a real browser.
 * Everything structural -- labels, names, roles, headings, lists, table
 * markup, ARIA use -- is checked.
 */
export async function expectNoA11yViolations(container: Element = document.body): Promise<void> {
  const results = await axe.run(container, {
    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] },
    rules: { 'color-contrast': { enabled: false } },
  })
  const found = results.violations.map(
    (v) => `${v.id} (${v.impact}): ${v.help}\n  ${v.nodes.map((n) => n.target.join(' ')).join('\n  ')}`,
  )
  expect(found, found.join('\n')).toEqual([])
}
