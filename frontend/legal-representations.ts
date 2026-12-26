import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin } from "vite";

// Dev/preview equivalent of the exact nginx locations. The API decides every
// ambiguous Accept/query; never forward a user's Cookie, Authorization or body.
export function legalRepresentations(target: string): Plugin {
  const paths = new Set(["/privacy", "/terms", "/cookies", "/data-consent"]);
  const middleware = async (
    req: IncomingMessage, res: ServerResponse, next: () => void,
  ) => {
    const raw = req.url ?? "/";
    const queryAt = raw.indexOf("?");
    const path = queryAt < 0 ? raw : raw.slice(0, queryAt);
    if (!paths.has(path) || !["GET", "HEAD"].includes(req.method ?? "")) return next();
    const accept = req.headers.accept ?? "";
    res.setHeader("Vary", "Accept");
    if (queryAt < 0 && (!accept || accept === "*/*" || /^text\/html(?:,|$)/i.test(accept))) return next();
    try {
      const headers = new Headers({ Accept: accept });
      const tag = req.headers["if-none-match"];
      if (typeof tag === "string") headers.set("If-None-Match", tag);
      const response = await fetch(new URL(raw, target), {
        method: req.method, headers, redirect: "error", signal: AbortSignal.timeout(5000),
      });
      if (response.headers.get("x-accel-redirect") === "/index.html") {
        // Vite's normal HTML fallback checks Accept, even for an explicitly selected SPA.
        req.headers.accept = "text/html";
        return next();
      }
      for (const name of ["content-type", "etag", "cache-control", "x-content-type-options"]) {
        const value = response.headers.get(name);
        if (value) res.setHeader(name, value);
      }
      const bytes = Buffer.from(await response.arrayBuffer());
      const size = req.method === "HEAD" ? response.headers.get("content-length") : bytes.length;
      if (size != null && response.status !== 304) res.setHeader("Content-Length", size);
      res.statusCode = response.status;
      res.end(bytes);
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
