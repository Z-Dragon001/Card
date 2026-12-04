function configuredApiBaseUrl() {
  const permissions = chrome.runtime.getManifest().host_permissions;
  const configError = "请在 manifest.json 的 host_permissions 中配置一个审核服务地址，格式为 http://服务器IP:端口/* 或 https://服务器域名/*。";
  if (!Array.isArray(permissions) || permissions.length !== 1) {
    throw new Error(configError);
  }
  const pattern = permissions[0];
  if (typeof pattern !== "string" || !/^https?:\/\/[^/?#@\s*]+\/\*$/.test(pattern)) {
    throw new Error(configError);
  }
  try {
    return new URL(pattern).origin;
  } catch {
    throw new Error(configError);
  }
}

const SESSION_TOKEN_KEY = "cardAuditSessionToken";

async function requestApi(path, options = {}) {
  const baseUrl = configuredApiBaseUrl();
  let response;
  const token = path === "/api/auth/login"
    ? ""
    : (await chrome.storage.session.get(SESSION_TOKEN_KEY))[SESSION_TOKEN_KEY] || "";
  try {
    response = await fetch(`${baseUrl}${path}`, {
      ...options,
      credentials: "omit",
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(options.headers || {}),
      },
    });
  } catch {
    throw new Error(`无法连接审核服务 ${baseUrl}，请检查服务地址、网络和扩展访问权限。修改 manifest.json 后请重新加载扩展。`);
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/auth/login") {
      await chrome.storage.session.remove(SESSION_TOKEN_KEY);
    }
    const detail = body.detail || `审核服务请求失败（${response.status}）`;
    const error = new Error(String(detail).replace(/^['"]|['"]$/g, ""));
    error.needsLogin = response.status === 401 && path !== "/api/auth/login";
    throw error;
  }
  return body;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || !["health", "audit", "login", "logout"].includes(message.type)) return false;

  const task = message.type === "login"
    ? requestApi("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({username: message.username, password: message.password}),
      }).then(async (data) => {
        if (!data.session_token) throw new Error("审核服务没有返回登录会话，请重新登录。");
        await chrome.storage.session.set({[SESSION_TOKEN_KEY]: data.session_token});
        return {username: data.username};
      })
    : message.type === "logout"
      ? chrome.storage.session.remove(SESSION_TOKEN_KEY).then(() => ({ok: true}))
      : message.type === "health"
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
      error: error.message,
      needsLogin: Boolean(error.needsLogin),
    }));
  return true;
});
