// The patient's price estimate: a list of service ids.
export function toggle(ids, id) {
  return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
}

export function total(ids, services) {
  const byId = new Map(services.map((s) => [s.id, s]));
  return ids.reduce((sum, id) => sum + (byId.get(id)?.price || 0), 0);
}

export function clean(ids, services) {
  const known = new Set(services.map((s) => s.id));
  return [...new Set(ids)].filter((id) => known.has(id));
}
