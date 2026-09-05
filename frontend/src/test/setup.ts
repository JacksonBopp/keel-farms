import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'
import '@testing-library/jest-dom/vitest'

// RTL's auto-cleanup relies on detecting a global `afterEach`; our vitest
// config uses `globals: false`, so register it explicitly instead.
afterEach(() => {
  cleanup()
})
