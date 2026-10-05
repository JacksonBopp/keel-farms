import { useEffect, useRef, useState } from 'react'
import type { ButtonHTMLAttributes, ReactNode } from 'react'
import { Button, type ButtonVariant } from './Button'

export type ConfirmButtonProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'onClick'> & {
  variant?: ButtonVariant
  confirmLabel?: ReactNode
  onConfirm: () => void
  resetAfterMs?: number
}

// A destructive/irreversible action (Remove Stop, Approve Plan) shouldn't
// fire on a single accidental click. First click arms it and swaps the
// label to `confirmLabel`; a second click within resetAfterMs actually
// confirms, otherwise it quietly re-arms back to the original label.
// Deliberately not a native window.confirm() dialog or a modal -- keeps
// the interaction inline and dependency-free.
export function ConfirmButton({
  children,
  onConfirm,
  confirmLabel = 'Confirm?',
  resetAfterMs = 3000,
  variant = 'danger',
  ...props
}: ConfirmButtonProps) {
  const [confirming, setConfirming] = useState(false)
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(
    () => () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current)
    },
    [],
  )

  function handleClick() {
    if (confirming) {
      if (timeoutRef.current) clearTimeout(timeoutRef.current)
      setConfirming(false)
      onConfirm()
      return
    }
    setConfirming(true)
    timeoutRef.current = setTimeout(() => setConfirming(false), resetAfterMs)
  }

  return (
    <Button variant={variant} onClick={handleClick} {...props}>
      {confirming ? confirmLabel : children}
    </Button>
  )
}
