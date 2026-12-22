/** A key pressed in a field belongs to the field, not to a shortcut. */
export function isTyping(event: KeyboardEvent): boolean {
  const target = event.target
  return target instanceof HTMLElement && target.closest('input, textarea, select') !== null
}
