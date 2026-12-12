/** Route params are strings; ids are positive integers. Invalid ids become 0, which the API 404s/422s. */
export function parseId(value: string | undefined): number {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : 0;
}
