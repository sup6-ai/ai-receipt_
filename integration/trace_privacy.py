# ==============================================================================
# File: integration/trace_privacy.py
# What this file does in our project:
#   Implements a strict local allow-list sanitizer for OpenTelemetry (OTLP)
#   trace payloads before they leave the user's machine via telemetry_relay.py.
# What it is responsible for:
#   - Decompressing/parsing JSON or Protobuf OTLP trace batches safely (<= 16 MB).
#   - Keeping only safe operational labels, SHA-256 hashed session IDs, and token counts.
#   - Dropping prompt text, arbitrary span names, span events, links, and unknown fields.
#   - Validating trace/span IDs, numeric timestamps, and normalized error status codes.
# ==============================================================================

"""Local metadata-only OTLP filter used by the standalone installer relay.
Unknown fields, span events, links, status messages and resource content are dropped.
"""
# Import standard library modules for JSON parsing, regex validation, gzip inflation,
# in-memory byte streams, SHA-256 hashing of session IDs, and base64 ID decoding.
import json,re,gzip,io,hashlib,base64
# Maximum allowed uncompressed OTLP payload size in bytes (16 MB).
MAX=16_000_000
# Allow-listed string attribute keys representing safe model/tool/service metadata.
LABELS={'gen_ai.operation.name','gen_ai.provider.name','gen_ai.request.model','gen_ai.response.model','model','gen_ai.tool.name','service.name'}
# Allow-listed session/conversation ID keys whose raw values are one-way SHA-256 hashed.
IDS={'gen_ai.conversation.id','copilot_chat.chat_session_id','copilot_chat.session_id'}
# Allow-listed non-negative integer attribute keys representing token usage counts.
COUNTS={'gen_ai.usage.input_tokens','gen_ai.usage.output_tokens','gen_ai.usage.cache_read.input_tokens','gen_ai.usage.cache_write.input_tokens','gen_ai.usage.cache_creation.input_tokens','input_tokens','output_tokens','prompt_tokens','completion_tokens','input_token_count','output_token_count','cache_read_tokens','cached_token_count','cache_creation_tokens'}

# Filter and normalize an OTLP attributes list so only safe metadata leaves the device.
def attributes(items):
    # Accumulate sanitized attribute dictionaries in output order.
    out=[]
    # Inspect each key/value attribute object from the resource or span.
    for a in items:
        # Read the attribute key name.
        k=a.get('key')
        # Read the OTLP AnyValue dictionary (defaults to empty dict if missing).
        v=a.get('value',{})
        # Extract any stringValue field for label/ID inspection.
        s=v.get('stringValue')
        # Keep allow-listed label strings only if they match safe identifier characters (<=180 chars).
        if k in LABELS and isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9_.:@-]{1,180}',s):
            # Append the validated label attribute in canonical OTLP JSON format.
            out.append({'key':k,'value':{'stringValue':s}})
        # Hash allow-listed conversation/session IDs so sessions correlate without exposing raw IDs.
        elif k in IDS and isinstance(s,str):
            # Replace the raw session identifier with its SHA-256 hex digest.
            out.append({'key':k,'value':{'stringValue':hashlib.sha256(s.encode()).hexdigest()}})
        # Keep allow-listed token usage counts only if they are valid non-boolean 64-bit integers.
        elif k in COUNTS:
            # Guard integer conversion against malformed or non-numeric attribute values.
            try:
                # Read the raw intValue field (Protobuf JSON encodes 64-bit ints as strings or ints).
                raw=v.get('intValue')
                # Parse the raw count as a Python integer.
                n=int(raw)
                # Exclude booleans (subclass of int in Python) and negative or overflowing values.
                if not isinstance(raw,bool) and 0<=n<2**63:
                    # Store the validated count as a canonical OTLP intValue string.
                    out.append({'key':k,'value':{'intValue':str(n)}})
            # Ignore invalid or unparseable token count entries rather than failing the whole batch.
            except (ValueError,TypeError):
                pass
        # Redact arbitrary error.type values to a fixed safe marker so error strings cannot leak prompts/paths.
        elif k=='error.type':
            # Emit a constant placeholder indicating an error occurred without details.
            out.append({'key':k,'value':{'stringValue':'reported_error'}})
    # Return the strictly filtered attribute list.
    return out

# Validate that an OTLP traceId (16 bytes) or spanId (8 bytes) is non-zero hex or valid base64.
def valid_id(value,size):
    # Reject non-string IDs immediately.
    if not isinstance(value,str):
        # Return False when the ID is missing or not a string.
        return False
    # Check if the ID is an exact-length hexadecimal string (JSON OTLP format: 2 hex chars per byte).
    if re.fullmatch(r'[0-9a-fA-F]{%d}'%(size*2),value):
        # Reject all-zero trace/span IDs as invalid per the OpenTelemetry specification.
        return int(value,16)!=0
    # Otherwise try strict base64 decoding (Protobuf MessageToDict encodes bytes fields as base64).
    try:
        # Decode with validate=True so non-base64 characters are rejected.
        raw=base64.b64decode(value,validate=True)
        # Ensure the decoded byte length matches `size` and at least one byte is non-zero.
        return len(raw)==size and any(raw)
    # Any base64 decoding failure means the ID is invalid.
    except Exception:
        # Return False for malformed base64 IDs.
        return False

# Decompress, parse, and sanitize an incoming OTLP trace export payload into minimal JSON bytes.
def clean(payload,ctype,encoding):
    # If the payload is gzip-compressed, decompress up to MAX + 1 bytes to detect zip bombs.
    if encoding=='gzip':
        # Stream-decompress safely with a hard read cap.
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as f:
            # Read one byte past MAX so oversized uncompressed payloads are caught below.
            payload=f.read(MAX+1)
    # Enforce the 16 MB upper bound on uncompressed payload bytes.
    if len(payload)>MAX:
        # Abort with ValueError so the relay returns HTTP 400.
        raise ValueError('payload too large')
    # Parse JSON payloads directly when Content-Type is application/json.
    if ctype=='application/json':
        # Decode JSON bytes into a Python dictionary.
        doc=json.loads(payload)
    # Otherwise parse binary Protobuf OTLP ExportTraceServiceRequest messages into a dict.
    else:
        # Import generated OTLP protobuf message class lazily (only needed for protobuf traffic).
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        # Import protobuf-to-dict helper to normalize the parsed message structure.
        from google.protobuf.json_format import MessageToDict
        # Allocate an empty ExportTraceServiceRequest protobuf container.
        msg=ExportTraceServiceRequest()
        # Deserialize the binary protobuf payload into the message object.
        msg.ParseFromString(payload)
        # Convert the protobuf message into the same JSON-style dict schema as JSON OTLP.
        doc=MessageToDict(msg)
    # Prepare the stripped output root structure and track total span count across the batch.
    result={'resourceSpans':[]}
    # Count spans processed so far to enforce a hard per-request cap of 5000 spans.
    total=0
    # Iterate over each resourceSpans group in the incoming OTLP document.
    for rs in doc.get('resourceSpans',[]):
        # Build a clean resourceSpans entry keeping only sanitized resource attributes.
        row={'resource':{'attributes':attributes(rs.get('resource',{}).get('attributes',[]))},'scopeSpans':[]}
        # Iterate over each instrumentation scopeSpans group inside this resource.
        for ss in rs.get('scopeSpans',[]):
            # Collect sanitized spans belonging to this scope.
            spans=[]
            # Iterate over each individual span in the scope.
            for s in ss.get('spans',[]):
                # Increment total span counter across the entire request.
                total+=1
                # Reject batches with more than 5000 spans to bound CPU and memory usage.
                if total>5000:
                    # Abort with ValueError so oversized batches are rejected cleanly.
                    raise ValueError('too many spans')
                # Filter the span's attributes down to allow-listed metadata only.
                a=attributes(s.get('attributes',[]))
                # Do not forward arbitrary span names (can include prompt text).
                # Prefer the explicit gen_ai.operation.name attribute as the safe canonical span name.
                op=next((x['value']['stringValue'] for x in a if x['key']=='gen_ai.operation.name'),None)
                # Fall back to matching known safe operation prefixes in the raw span name if attribute is absent.
                if not op:
                    # Convert raw span name to string safely.
                    name=str(s.get('name',''))
                    # Match only exact or prefix-delimited GenAI operation names ('chat', 'execute_tool', 'invoke_agent').
                    op=next((x for x in ('chat','execute_tool','invoke_agent') if name==x or name.startswith(x+' ')),None)
                # Drop any span that is not one of the recognized GenAI/LLM/tool/agent operation types.
                if op not in ('chat','execute_tool','invoke_agent','llm_call','tool_call','agent_call'):
                    # Skip non-GenAI spans so unrelated telemetry is never forwarded.
                    continue
                # Drop spans missing a valid 16-byte traceId or 8-byte spanId.
                if not valid_id(s.get('traceId'),16) or not valid_id(s.get('spanId'),8):
                    # Skip malformed spans.
                    continue
                # Initialize the sanitized span dictionary with verified traceId and spanId.
                span={'traceId':s['traceId'],'spanId':s['spanId']}
                # Include parentSpanId only if it is a valid non-zero 8-byte span ID.
                if valid_id(s.get('parentSpanId'),8):
                    # Attach parentSpanId so span hierarchy is preserved.
                    span['parentSpanId']=s['parentSpanId']
                # Preserve start and end nanosecond timestamps when formatted as 1-20 digit integers.
                for k in ('startTimeUnixNano','endTimeUnixNano'):
                    # Read the timestamp value from the raw span.
                    value=s.get(k)
                    # Accept string or int timestamps (excluding bool) matching purely numeric digits.
                    if isinstance(value,(str,int)) and not isinstance(value,bool) and re.fullmatch(r'[0-9]{1,20}',str(value)):
                        # Store timestamps as canonical strings matching OTLP JSON convention.
                        span[k]=str(value)
                # Extract the span's status code (defaulting to 0 = UNSET).
                code=s.get('status',{}).get('code',0)
                # Normalize status to numeric code 2 (ERROR) or 0 (OK/UNSET), dropping any free-text status message.
                span.update(name=op,attributes=a,status={'code':2 if code in (2,'2','STATUS_CODE_ERROR') else 0})
                # Append the sanitized span to the current scope's span list.
                spans.append(span)
            # Attach the sanitized spans list to this scopeSpans entry (dropping scope metadata).
            row['scopeSpans'].append({'spans':spans})
        # Append the cleaned resourceSpans entry to the output document.
        result['resourceSpans'].append(row)
    # Serialize the sanitized OTLP document as compact UTF-8 JSON bytes with no extra whitespace.
    return json.dumps(result,separators=(',',':')).encode()
