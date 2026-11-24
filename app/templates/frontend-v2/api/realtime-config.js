const isValidBackendUrl = (url) =>
  url.protocol === "https:" &&
  !url.username &&
  !url.password &&
  !url.search &&
  !url.hash;

export default function handler(request, response) {
  if (request.method !== "GET") {
    response.setHeader("Allow", "GET");
    response.status(405).json({ message: "Method not allowed." });
    return;
  }

  try {
    const configured = process.env.HF_REALTIME_WS_URL?.trim();
    const backend = new URL(process.env.HF_BACKEND_URL?.trim() || "");
    if (!isValidBackendUrl(backend)) throw new Error("Invalid backend URL");

    const socket = configured ? new URL(configured) : new URL(backend);
    if (configured) {
      if (socket.protocol !== "wss:") throw new Error("Invalid realtime URL");
    } else {
      socket.protocol = "wss:";
      socket.pathname = `${socket.pathname.replace(/\/+$/, "")}/api/v1/realtime/ws`;
    }
    if (
      socket.protocol !== "wss:" ||
      !socket.hostname ||
      socket.username ||
      socket.password ||
      socket.search ||
      socket.hash
    ) {
      throw new Error("Invalid realtime URL");
    }

    response.setHeader("Cache-Control", "no-store");
    response.setHeader("Content-Type", "application/json; charset=utf-8");
    response.status(200).json({ url: socket.toString() });
  } catch {
    response.setHeader("Cache-Control", "no-store");
    response.status(503).json({
      message: "Realtime is not configured.",
      code: "REALTIME_NOT_CONFIGURED",
    });
  }
}
