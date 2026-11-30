// Cognito sign-in: authorization code flow with PKCE. Tokens live in sessionStorage (cleared when the tab closes).
(function () {
  const KEY = "dd.tokens";
  let config = null;

  const b64url = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  const randomString = () => b64url(crypto.getRandomValues(new Uint8Array(32)));
  const redirectUri = () => window.location.origin + "/";

  function save(tokens) {
    const expiresAt = Date.now() + (tokens.expires_in || 3600) * 1000 - 60000;
    const prev = JSON.parse(sessionStorage.getItem(KEY) || "{}");
    sessionStorage.setItem(KEY, JSON.stringify({ ...prev, ...tokens, expiresAt }));
  }
  const load = () => JSON.parse(sessionStorage.getItem(KEY) || "null");

  async function tokenRequest(params) {
    const resp = await fetch(config.loginDomain + "/oauth2/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ client_id: config.clientId, ...params }),
    });
    if (!resp.ok) throw new Error("Sign-in failed (" + resp.status + ")");
    return resp.json();
  }

  async function init(cfg) {
    config = cfg;
    const url = new URL(window.location.href);
    const code = url.searchParams.get("code");
    if (code) {
      const state = url.searchParams.get("state");
      const verifier = sessionStorage.getItem("dd.verifier");
      if (!verifier || state !== sessionStorage.getItem("dd.state")) throw new Error("Sign-in state mismatch, please try again.");
      save(await tokenRequest({ grant_type: "authorization_code", code, redirect_uri: redirectUri(), code_verifier: verifier }));
      sessionStorage.removeItem("dd.verifier");
      sessionStorage.removeItem("dd.state");
      window.history.replaceState({}, "", "/");
    }
    return !!load();
  }

  async function signIn() {
    const verifier = randomString();
    const state = randomString();
    const challenge = b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
    sessionStorage.setItem("dd.verifier", verifier);
    sessionStorage.setItem("dd.state", state);
    const params = new URLSearchParams({
      response_type: "code", client_id: config.clientId, redirect_uri: redirectUri(),
      scope: "openid email profile", code_challenge_method: "S256", code_challenge: challenge, state,
    });
    window.location.assign(config.loginDomain + "/oauth2/authorize?" + params);
  }

  function signOut() {
    sessionStorage.removeItem(KEY);
    const params = new URLSearchParams({ client_id: config.clientId, logout_uri: redirectUri() });
    window.location.assign(config.loginDomain + "/logout?" + params);
  }

  async function accessToken() {
    let t = load();
    if (!t) return null;
    if (Date.now() > t.expiresAt) {
      if (!t.refresh_token) { sessionStorage.removeItem(KEY); return null; }
      try {
        save(await tokenRequest({ grant_type: "refresh_token", refresh_token: t.refresh_token }));
        t = load();
      } catch (e) { sessionStorage.removeItem(KEY); return null; }
    }
    return t.access_token;
  }

  function claims() {
    const t = load();
    if (!t || !t.id_token) return {};
    try {
      const b64 = t.id_token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      return JSON.parse(decodeURIComponent(escape(atob(b64))));
    } catch (e) { return {}; }
  }

  window.Auth = { init, signIn, signOut, accessToken, claims };
})();
