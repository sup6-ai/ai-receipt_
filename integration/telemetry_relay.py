# ==============================================================================
# File: integration/telemetry_relay.py
# What this file does in our project:
#   Runs a local loopback-only HTTP relay server that receives OpenTelemetry
#   (OTLP) trace exports from the editor/tool on 127.0.0.1 and forwards only
#   authenticated, optionally sanitized trace payloads to our backend server.
# What it is responsible for:
#   - Listening strictly on loopback (127.0.0.1) behind a secret random capability path.
#   - Enforcing strict request bounds (no browser Origin, bounded concurrency, 16 MB cap).
#   - Optionally stripping sensitive fields via trace_privacy.clean() before forwarding.
#   - Shutting down automatically when the parent VS Code extension closes stdin.
# ==============================================================================

"""Loopback-only trace relay. No prompt requests, no logs or metrics forwarded.
A random local capability path guards ingestion; upstream token comes from the device vault.
The parent extension owns this process via its stdin pipe.
"""
# Import standard library modules for HTTP server, thread concurrency, upstream HTTP requests,
# constant-time HMAC secret comparison, and reading stdin lifecycle signals.
import http.server, threading, urllib.request, urllib.error, hmac, sys
# Import local config loader and URL validator to ensure upstream targets are safe.
from client import load, validate_url
# Cap accepted OTLP trace payload size at 16 MB to prevent local memory exhaustion.
MAX=16_000_000

# Custom HTTP redirect handler that refuses all upstream redirects so bearer tokens never leak.
class NoRedirect(urllib.request.HTTPRedirectHandler):
    # Override redirect handling to return None and block automatic 3xx redirections.
    def redirect_request(self,*a,**k):
        # Refuse the redirect target instead of forwarding Authorization headers elsewhere.
        return None

# Multi-threaded loopback HTTP server with bounded worker slots to prevent DoS.
class Server(http.server.ThreadingHTTPServer):
    # Mark worker threads as daemons so shutdown is never blocked by hanging sockets.
    daemon_threads=True
    # Disable SO_REUSEADDR so another local process cannot hijack the bound loopback port.
    allow_reuse_address=False
    # Initialize the relay with its capability key, optional sanitizer flag, and concurrency limit.
    def __init__(self,port,key,sanitize=False):
        # Store the secret local path prefix required on every incoming request.
        self.key=key
        # Store whether payloads must pass through trace_privacy.clean() before upstream upload.
        self.sanitize=sanitize
        # Limit concurrent in-flight trace forwarding requests to 8 using a bounded semaphore.
        self.slots=threading.BoundedSemaphore(8)
        # Bind the HTTP server strictly to 127.0.0.1 on the assigned port using our Handler class.
        super().__init__(('127.0.0.1',port),Handler)
    # Acquire a concurrency slot before dispatching a new connection to a worker thread.
    def process_request(self,request,client_address):
        # Try non-blocking slot acquisition; immediately drop the socket if all 8 slots are busy.
        if not self.slots.acquire(False):
            # Close the rejected client socket cleanly to avoid queuing unbounded connections.
            self.shutdown_request(request)
            # Exit early without spawning a thread.
            return
        # Delegate to ThreadingHTTPServer; release the semaphore slot if thread creation fails.
        try:
            # Start handling the accepted request in a worker thread.
            super().process_request(request,client_address)
        # Ensure the semaphore slot is not leaked if spawning the thread raises an exception.
        except Exception:
            # Release the acquired slot before re-raising the error.
            self.slots.release()
            # Propagate the unexpected exception to the server loop.
            raise
    # Wrap worker-thread execution so the concurrency slot is always released when done.
    def process_request_thread(self,*a):
        # Run the standard request thread handler inside a try/finally block.
        try:
            # Invoke BaseHTTPRequestHandler lifecycle for the connection.
            super().process_request_thread(*a)
        # Always free the concurrency slot once the request finishes or errors out.
        finally:
            # Release one slot back to the bounded semaphore.
            self.slots.release()

# HTTP request handler implementing health checks and trace ingestion/forwarding.
class Handler(http.server.BaseHTTPRequestHandler):
    # Configure per-connection socket timeout so stalled local clients cannot tie up slots.
    def setup(self):
        # Initialize standard BaseHTTPRequestHandler streams first.
        super().setup()
        # Set a 15-second read/write timeout on the underlying TCP socket.
        self.connection.settimeout(15)
    # Suppress default stderr access logging because URLs contain the secret capability key.
    def log_message(self,*args):
        pass # paths contain the local capability; never log them
    # Helper to send a complete HTTP response with safe no-store caching headers.
    def reply(self,status,body=b'',ctype='application/json'):
        # Write the HTTP status line.
        self.send_response(status)
        # Declare the response MIME type.
        self.send_header('Content-Type',ctype)
        # Specify exact byte length so keep-alive/clients know when the body ends.
        self.send_header('Content-Length',str(len(body)))
        # Prevent any local proxy or client from caching relay responses.
        self.send_header('Cache-Control','no-store')
        # Finish writing HTTP headers.
        self.end_headers()
        # Write the response body bytes to the client socket.
        self.wfile.write(body)
    # Validate Host/Origin headers and match the request path against the secret capability key.
    def allowed(self,suffixes):
        # Block browser CSRF requests (Origin header) and require exact loopback Host header.
        if self.headers.get('Origin') or self.headers.get('Host')!=f'127.0.0.1:{self.server.server_port}':
            # Reject requests from unexpected origins or mismatched Host headers.
            return False
        # Compare the path against each permitted suffix in constant time to resist timing attacks.
        return any(hmac.compare_digest(self.path,'/'+self.server.key+suffix) for suffix in suffixes)
    # Handle local health-check probes from the extension or diagnostic scripts.
    def do_GET(self):
        # Only respond to the capability-prefixed /health route; hide all other routes with 404.
        if not self.allowed(['/health']):
            # Return 404 Not Found for unauthorized or unknown GET paths.
            return self.reply(404)
        # Verify the active config still matches this server's relay key.
        try:
            # Load current pairing configuration from disk.
            cfg=load()
            # Return 410 Gone if the relay key was rotated or cleared in config.
            if not hmac.compare_digest(cfg.get('relay_key',''),self.server.key):
                # Signal caller that this relay instance is stale and should no longer be used.
                return self.reply(410)
            # Confirm the relay is alive and healthy with a minimal JSON payload.
            self.reply(200,b'{"relay":"ai-receipt"}')
        # Return 503 Service Unavailable if the config file cannot be read.
        except Exception:
            # Inform the health probe that local configuration is temporarily unavailable.
            self.reply(503)
    # Handle OTLP trace POST submissions and forward them securely to the configured backend.
    def do_POST(self):
        # Accept only capability-prefixed root or OTLP v1/traces routes.
        if not self.allowed(['','/v1/traces','/v1/traces/v1/traces']):
            # Return 404 Not Found when the capability key or route suffix does not match.
            return self.reply(404)
        # Extract the base MIME content type (stripping parameters like charset) in lowercase.
        ctype=self.headers.get('Content-Type','').split(';',1)[0].strip().lower()
        # Extract the content encoding header, defaulting to uncompressed 'identity'.
        encoding=self.headers.get('Content-Encoding','identity').lower()
        # Reject unsupported payload formats or compression algorithms with 415 Unsupported Media Type.
        if ctype not in ('application/json','application/x-protobuf','application/protobuf') or encoding not in ('identity','gzip'):
            # Inform client that only JSON/Protobuf and identity/gzip are accepted.
            return self.reply(415)
        # Reject chunked Transfer-Encoding so every request has an upfront Content-Length check.
        if self.headers.get('Transfer-Encoding'):
            # Return 411 Length Required when Transfer-Encoding is used.
            return self.reply(411)
        # Parse the Content-Length header as an integer.
        try:
            # Convert Content-Length string to int, defaulting to -1 if missing.
            n=int(self.headers.get('Content-Length','-1'))
        # Return 400 Bad Request if Content-Length is not a valid integer.
        except ValueError:
            # Reject malformed Content-Length headers.
            return self.reply(400)
        # Reject missing/negative lengths or payloads exceeding the 16 MB MAX limit.
        if n<0 or n>MAX:
            # Return 413 Payload Too Large when the size is out of bounds.
            return self.reply(413)
        # Read, optionally sanitize, and forward the OTLP trace payload upstream.
        try:
            # Reload the device config to get the latest backend URL, auth token, and relay key.
            cfg=load()
            # Return 410 Gone if this relay's capability key is no longer active in config.
            if not hmac.compare_digest(cfg.get('relay_key',''),self.server.key):
                # Stop forwarding if the user disconnected or restarted with a new key.
                return self.reply(410)
            # Read the exact declared Content-Length bytes from the request stream.
            payload=self.rfile.read(n)
            # Verify the full payload arrived (protects against truncated client disconnects).
            if len(payload)!=n:
                # Return 400 Bad Request on incomplete body reads.
                return self.reply(400)
            # Remember the original Content-Type so protobuf responses match what the OTLP exporter expects.
            original_ctype=ctype
            # When privacy sanitization is enabled, strip unknown/prompt fields before forwarding.
            if self.server.sanitize:
                # Run the local metadata-only OTLP filter inside a dedicated error handler.
                try:
                    # Import trace_privacy lazily so non-sanitizing modes have zero extra dependency overhead.
                    from trace_privacy import clean
                    # Convert protobuf/gzip input into a stripped, canonical JSON byte payload.
                    payload=clean(payload,ctype,encoding)
                # Return 415 if protobuf dependencies for cleaning are missing.
                except ImportError:
                    # Signal unsupported media handling when protobuf parsing is unavailable.
                    return self.reply(415)
                # Return 400 if the payload is malformed or exceeds span/size limits during cleaning.
                except Exception:
                    # Reject invalid or oversized OTLP payloads.
                    return self.reply(400)
                # Update headers to reflect that clean() outputs plain uncompressed JSON.
                ctype='application/json'
                # Clear gzip encoding since clean() already decompressed and re-serialized as JSON.
                encoding='identity'
            # Build upstream headers carrying the user's Bearer token from the device vault.
            headers={'Authorization':'Bearer '+cfg['token'],'Content-Type':ctype}
            # Preserve gzip Content-Encoding header when forwarding unsanitized gzipped payloads.
            if encoding=='gzip':
                # Attach gzip header so the upstream server decompresses the body properly.
                headers['Content-Encoding']='gzip'
            # Construct a validated POST request targeting the upstream /v1/traces endpoint.
            req=urllib.request.Request(validate_url(cfg['url'])+'/v1/traces',data=payload,headers=headers,method='POST')
            # Send the request with NoRedirect enforced and a 12-second upstream timeout.
            with urllib.request.build_opener(NoRedirect()).open(req,timeout=12) as resp:
                # If a protobuf client sent data that was sanitized to JSON and succeeded, reply with empty protobuf.
                if self.server.sanitize and original_ctype!='application/json' and resp.status==200:
                    # Return 200 OK with protobuf content-type so strict OTLP protobuf SDKs accept the response.
                    self.reply(200,b'','application/x-protobuf')
                # Otherwise pass through the upstream status, bounded response body (<=1 MB), and content type.
                else:
                    # Relay the backend's response back to the local OTLP exporter.
                    self.reply(resp.status,resp.read(1_000_000),resp.headers.get('Content-Type','application/json'))
        # Map known upstream HTTP error codes directly; collapse unexpected HTTP statuses to 502 Bad Gateway.
        except urllib.error.HTTPError as e:
            # Forward safe, actionable HTTP status codes or fall back to 502.
            self.reply(e.code if e.code in (400,401,403,413,429,503) else 502)
        # Catch network timeouts, DNS errors, or URL validation errors as 502 Bad Gateway.
        except Exception:
            # Report upstream reachability failure to the local exporter.
            self.reply(502)

# Start the loopback relay server and tie its lifetime to the parent process's stdin pipe.
def run():
    # Load local relay port and secret capability key from the saved configuration.
    cfg=load()
    # Instantiate the loopback HTTP server on the configured port and key.
    server=Server(cfg['relay_port'],cfg['relay_key'])
    # Define a background watcher function that shuts down the server when stdin closes (EOF).
    def parent():
        # Block reading stdin until the parent extension exits or closes the pipe.
        sys.stdin.buffer.read()
        # Trigger clean HTTP server shutdown once stdin reaches EOF.
        server.shutdown()
    # Launch the stdin watcher as a daemon thread so it never prevents process exit.
    threading.Thread(target=parent,daemon=True).start()
    # Serve incoming local trace requests until shutdown() is called, then close the socket cleanly.
    try:
        # Poll every 0.5 seconds so shutdown signals are noticed promptly.
        server.serve_forever(poll_interval=.5)
    # Ensure the listening socket is always released on exit or keyboard interrupt.
    finally:
        # Close the server socket.
        server.server_close()

# Run the relay when this module is executed directly as a standalone process.
if __name__=='__main__':
    # Start the relay server loop.
    run()
