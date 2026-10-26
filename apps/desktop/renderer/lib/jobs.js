export function delay(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

export async function waitForJob(api, accepted, { timeoutMs = 120_000, intervalMs = 700 } = {}) {
  let current = accepted?.job || accepted;
  if (!current?.job_id) throw new Error("后端没有返回任务 ID");
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const state = String(current.state || current.status || "queued").toLowerCase();
    if (["failed", "error"].includes(state)) throw new Error(current.error || "后台任务失败");
    if (["completed", "complete"].includes(state)) return current.result || current;
    await delay(intervalMs);
    current = await api.getJob(current.job_id);
  }
  throw new Error(`后台任务在 ${Math.round(timeoutMs / 1000)} 秒内未完成`);
}
