import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin } from "vite";

const LEGAL_PATHS = new Set(["/privacy", "/terms", "/cookies", "/data-consent"]);
const RESPONSE_HEADERS = ["content-type", "etag", "cache-control", "x-content-type-options"];

function legalRequest(req: IncomingMessage) {
  const raw = req.url ?? "/";
  const queryAt = raw.indexOf("?");
  const path = queryAt < 0 ? raw : raw.slice(0, queryAt);
  if (!LEGAL_PATHS.has(path) || !["GET", "HEAD"].includes(req.method ?? "")) return null;
  return { raw, hasQuery: queryAt >= 0, accept: req.headers.accept ?? "" };
}

function isPlainSpaRequest(request: NonNullable<ReturnType<typeof legalRequest>>): boolean {
  const { accept, hasQuery } = request;
  if (hasQuery || Buffer.byteLength(accept, "utf8") > 8192) return false;
  return !accept || accept === "*/*" || /^text\/html(?:,|$)/i.test(accept);
}

function legalHeaders(request: IncomingMessage, accept: string): Headers {
  const headers = new Headers({ Accept: accept });
  const tag = request.headers["if-none-match"];
  if (typeof tag === "string") headers.set("If-None-Match", tag);
  return headers;
}

async function writeLegalResponse(req: IncomingMessage, res: ServerResponse, response: Response) {
  for (const name of RESPONSE_HEADERS) {
    const value = response.headers.get(name);
    if (value) res.setHeader(name, value);
  }
  const bytes = Buffer.from(await response.arrayBuffer());
  const size = req.method === "HEAD" ? response.headers.get("content-length") : bytes.length;
  if (size != null && response.status !== 304) res.setHeader("Content-Length", size);
  res.statusCode = response.status;
  res.end(bytes);
}

// Dev/preview equivalent of the exact nginx locations. The API decides every
// ambiguous Accept/query; never forward a user's Cookie, Authorization or body.
export function legalRepresentations(target: string): Plugin {
  const middleware = async (
    req: IncomingMessage, res: ServerResponse, next: () => void,
  ) => {
    const request = legalRequest(req);
    if (!request) return next();
    res.setHeader("Vary", "Accept");
    if (isPlainSpaRequest(request)) return next();
    try {
      const response = await fetch(new URL(request.raw, target), {
        method: req.method,
        headers: legalHeaders(req, request.accept),
        redirect: "error",
        signal: AbortSignal.timeout(5000),
      });
      if (response.headers.get("x-accel-redirect") === "/index.html") {
        // Vite's normal HTML fallback checks Accept, even for an explicitly selected SPA.
        req.headers.accept = "text/html";
        return next();
      }
      await writeLegalResponse(req, res, response);
    } catch {
      res.statusCode = 502;
      res.setHeader("Cache-Control", "no-store");
      res.end();
    }
  };
  return {
    name: "public-legal-representations",
    configureServer(server) { server.middlewares.use(middleware); },
    configurePreviewServer(server) { server.middlewares.use(middleware); },
  };
}
