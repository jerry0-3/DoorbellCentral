/** HTTP error wrapper carrying the response status code and localized backend message. */
export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

/**
 * Sends a same-origin JSON request to DoorbellCentral with HttpOnly admin cookies attached.
 * Parses FastAPI error payloads and throws `ApiError` on non-2xx responses.
 */
export async function apiRequest<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const resp = await fetch(path, {
    ...options,
    credentials: "include",
    headers,
  });

  if (!resp.ok) {
    let msg = `Błąd HTTP ${resp.status}`;
    try {
      const errBody = await resp.json();
      if (typeof errBody?.detail === "string") {
        msg = errBody.detail;
      } else if (typeof errBody?.detail?.message === "string") {
        msg = errBody.detail.message;
      }
    } catch {
      // ignore non-json error body
    }
    throw new ApiError(msg, resp.status);
  }

  return (await resp.json()) as T;
}
