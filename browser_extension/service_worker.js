const API_BASE_URL = "http://127.0.0.1:8010";

async function requestApi(path, options = {}) {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = body.detail || `本地审核服务请求失败（${response.status}）`;
    throw new Error(String(detail).replace(/^['"]|['"]$/g, ""));
  }
  return body;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || !["health", "audit"].includes(message.type)) return false;

  const task = message.type === "health"
    ? requestApi("/api/health")
    : requestApi("/api/audits/single", {
        method: "POST",
        body: JSON.stringify({
          application_no: String(message.applicationNo || "").trim(),
          business_type: message.businessType === "CANCEL" ? "CANCEL" : "NEW",
          include_enterprise_check: true,
          include_llm_summary: true,
        }),
      });

  task
    .then((data) => sendResponse({ ok: true, data }))
    .catch((error) => sendResponse({
      ok: false,
      error: error instanceof TypeError
        ? "无法连接本地审核服务，请确认 http://127.0.0.1:8010 已启动。"
        : error.message,
    }));
  return true;
});
