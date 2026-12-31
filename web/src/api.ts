import type { Config, Plan, RunEvent, Trip, TripSummary } from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: init.body ? { "Content-Type": "application/json" } : undefined,
    });
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new ApiError("Can't reach the server. Check that it's running, then try again.", 0);
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === "string" ? body.detail : "The server couldn't do that.";
    throw new ApiError(detail, response.status);
  }
  return response;
}

const json = async <T>(path: string, init?: RequestInit): Promise<T> =>
  (await request(path, init)).json();
const send = (method: string, body: unknown): RequestInit => ({
  method,
  body: JSON.stringify(body),
});

export const api = {
  config: () => json<Config>("/api/config"),
  saveKey: (key: string) => json<Config>("/api/config/key", send("PUT", { groq_api_key: key })),
  forgetKey: () => json<Config>("/api/config/key", { method: "DELETE" }),
  trips: () => json<TripSummary[]>("/api/trips"),
  trip: (id: string) => json<Trip>(`/api/trips/${id}`),
  deleteTrip: (id: string) => request(`/api/trips/${id}`, { method: "DELETE" }),
  stop: (id: string) => request(`/api/trips/${id}/stop`, { method: "POST" }),
  share: (id: string, shared: boolean) =>
    json<{ share_token: string | null }>(`/api/trips/${id}/share`, send("PUT", { shared })),
  shared: (token: string) => json<{ title: string; plan: Plan }>(`/api/shared/${token}`),
  sample: () => json<Plan>("/sample.json"),
};

/** Start or resume a run and report each event as it arrives. */
export async function run(
  body: { message?: string; trip_id?: string; resume?: boolean },
  onEvent: (event: RunEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await request("/api/runs", { ...send("POST", body), signal });
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let finished = false;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += value;
    const frames = buffer.split("\n\n");
    buffer = frames.pop()!;
    for (const frame of frames) {
      if (!frame.startsWith("data: ")) continue;
      const event = JSON.parse(frame.slice(6)) as RunEvent;
      if (event.type === "done" || event.type === "error") finished = true;
      onEvent(event);
    }
  }
  if (!finished) throw new ApiError("The connection dropped before the plan was finished.", 0);
}
