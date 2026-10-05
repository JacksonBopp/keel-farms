import type { ButtonHTMLAttributes } from 'react'

export type ButtonVariant = 'primary' | 'secondary' | 'danger' | 'ghost'

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
}

// Drop-in replacement for a plain <button> -- same props/behavior, just a
// consistent visual variant instead of each view hand-rolling its own
// button styling (see index.css's .btn/.btn-* rules).
export function Button({ variant = 'secondary', className, ...props }: ButtonProps) {
  const classes = ['btn', `btn-${variant}`, className].filter(Boolean).join(' ')
  return <button className={classes} {...props} />
}
