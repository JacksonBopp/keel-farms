// Inactive reps are labeled "Former rep (code)" by the importer -- their
// accounts are waiting to be reassigned, so nobody actually drives them.
export function isFormerRep(name: string): boolean {
  return name.toLowerCase().startsWith('former rep')
}

// Alphabetical, with former (inactive) reps last. Shared by every rep list,
// filter, and map so legend colors stay matched to the same reps.
export function sortRepNames(names: string[]): string[] {
  return [...names].sort((a, b) => Number(isFormerRep(a)) - Number(isFormerRep(b)) || a.localeCompare(b))
}
