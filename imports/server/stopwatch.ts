// Times the steps of something slow, for logging. Each call to the returned
// function records how long it's been since the last one, in milliseconds.
export default function stopwatch() {
  const startedAt = performance.now();
  let lastAt = startedAt;
  const times: Record<string, number> = {};
  return {
    lap(name: string) {
      const now = performance.now();
      times[name] = Math.round(now - lastAt);
      lastAt = now;
    },
    times() {
      return { ...times, totalMs: Math.round(performance.now() - startedAt) };
    },
  };
}
