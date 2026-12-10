/**
 * Idempotent system-prompt block injection.
 *
 * OpenCode may call `experimental.chat.system.transform` with a system array
 * that already carries this plugin's block (a second pass in the same request,
 * a cached prefix, a session restart). Each injected block is wrapped in HTML
 * comment markers and pushed as its own array element. `injectBlock` removes
 * every complete wrapper-shaped element owned by the plugin, then appends the
 * current block once.
 *
 * Safety (round-4 review P5): stripping is element-scoped and shape-checked. An
 * element is removable only when it starts with the start marker, ends with the
 * matching end marker, and contains no second start or end marker. Marker text
 * that merely appears inside prose, a code fence, a nested/ambiguous wrapper, or
 * an unterminated start is never edited.
 */

/** Markers must be unique per plugin/slot and absent from user text. */
export interface BlockMarkers {
  start: string
  end: string
}

/**
 * True only for a complete plugin-owned wrapper element: starts with
 * `startMarker`, ends with `endMarker`, exactly one start marker, exactly one
 * end marker and that end marker is the trailing one. Anything else is left
 * untouched.
 */
function isWrapper(text: string, startMarker: string, endMarker: string): boolean {
  if (text.length < startMarker.length + endMarker.length) return false
  if (!text.startsWith(startMarker)) return false
  if (!text.endsWith(endMarker)) return false
  // A second start marker means a nested or ambiguous wrapper.
  if (text.indexOf(startMarker, startMarker.length) !== -1) return false
  // The first end marker must be the final one (no earlier/duplicate end).
  if (text.indexOf(endMarker) !== text.length - endMarker.length) return false
  return true
}

/**
 * Remove every complete wrapper-shaped element owned by this plugin from
 * `system`. Elements that merely contain marker text are never modified.
 */
export function stripBlock(system: string[], startMarker: string, endMarker: string): void {
  for (let index = system.length - 1; index >= 0; index--) {
    if (isWrapper(system[index], startMarker, endMarker)) system.splice(index, 1)
  }
}

/**
 * Append `block` wrapped in the markers, after removing any previous copy.
 * Applying this twice yields the same system array as applying it once.
 */
export function injectBlock(
  system: string[],
  startMarker: string,
  endMarker: string,
  block: string,
): void {
  stripBlock(system, startMarker, endMarker)
  system.push(`${startMarker}${block}${endMarker}`)
}
