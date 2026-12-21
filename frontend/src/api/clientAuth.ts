export const AUTH_EXPIRED_EVENT = "auth:expired";

const TOKEN_KEY = "obsidian-ai-hub:api-token";

// TODO: migrate to httpOnly cookie once backend supports cookie-based auth
// to prevent token exfiltration via XSS.

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(token: string): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_KEY);
  }
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  /** Untyped JSON error payload; consumers narrow it per endpoint. */
  body: any;
  constructor(status: number, message: string, body: any = null) {
    super(message);
    this.status = status;
    this.body = body;
  }
}
