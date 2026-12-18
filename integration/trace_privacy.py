"""Local metadata-only OTLP filter used by the standalone installer relay.
Unknown fields, span events, links, status messages and resource content are dropped.
"""
import json,re,gzip,io,hashlib,base64
MAX=16_000_000
LABELS={'gen_ai.operation.name','gen_ai.provider.name','gen_ai.request.model','gen_ai.response.model','model','gen_ai.tool.name','service.name'}
IDS={'gen_ai.conversation.id','copilot_chat.chat_session_id','copilot_chat.session_id'}
COUNTS={'gen_ai.usage.input_tokens','gen_ai.usage.output_tokens','gen_ai.usage.cache_read.input_tokens','gen_ai.usage.cache_write.input_tokens','gen_ai.usage.cache_creation.input_tokens','input_tokens','output_tokens','prompt_tokens','completion_tokens','input_token_count','output_token_count','cache_read_tokens','cached_token_count','cache_creation_tokens'}

def attributes(items):
    out=[]
    for a in items:
        k=a.get('key');v=a.get('value',{});s=v.get('stringValue')
        if k in LABELS and isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9_.:@-]{1,180}',s):out.append({'key':k,'value':{'stringValue':s}})
        elif k in IDS and isinstance(s,str):out.append({'key':k,'value':{'stringValue':hashlib.sha256(s.encode()).hexdigest()}})
        elif k in COUNTS:
            try:
                raw=v.get('intValue');n=int(raw)
                if not isinstance(raw,bool) and 0<=n<2**63:out.append({'key':k,'value':{'intValue':str(n)}})
            except (ValueError,TypeError):pass
        elif k=='error.type':out.append({'key':k,'value':{'stringValue':'reported_error'}})
    return out

def valid_id(value,size):
    if not isinstance(value,str):return False
    if re.fullmatch(r'[0-9a-fA-F]{%d}'%(size*2),value):return int(value,16)!=0
    try:
        raw=base64.b64decode(value,validate=True);return len(raw)==size and any(raw)
    except Exception:return False

def clean(payload,ctype,encoding):
    if encoding=='gzip':
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as f:payload=f.read(MAX+1)
    if len(payload)>MAX:raise ValueError('payload too large')
    if ctype=='application/json':doc=json.loads(payload)
    else:
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        from google.protobuf.json_format import MessageToDict
        msg=ExportTraceServiceRequest();msg.ParseFromString(payload);doc=MessageToDict(msg)
    result={'resourceSpans':[]};total=0
    for rs in doc.get('resourceSpans',[]):
        row={'resource':{'attributes':attributes(rs.get('resource',{}).get('attributes',[]))},'scopeSpans':[]}
        for ss in rs.get('scopeSpans',[]):
            spans=[]
            for s in ss.get('spans',[]):
                total+=1
                if total>5000:raise ValueError('too many spans')
                a=attributes(s.get('attributes',[]))
                # Do not forward arbitrary span names (can include prompt text).
                op=next((x['value']['stringValue'] for x in a if x['key']=='gen_ai.operation.name'),None)
                if not op:
                    name=str(s.get('name',''));op=next((x for x in ('chat','execute_tool','invoke_agent') if name==x or name.startswith(x+' ')),None)
                if op not in ('chat','execute_tool','invoke_agent','llm_call','tool_call','agent_call'):continue
                if not valid_id(s.get('traceId'),16) or not valid_id(s.get('spanId'),8):continue
                span={'traceId':s['traceId'],'spanId':s['spanId']}
                if valid_id(s.get('parentSpanId'),8):span['parentSpanId']=s['parentSpanId']
                for k in ('startTimeUnixNano','endTimeUnixNano'):
                    value=s.get(k)
                    if isinstance(value,(str,int)) and not isinstance(value,bool) and re.fullmatch(r'[0-9]{1,20}',str(value)):span[k]=str(value)
                code=s.get('status',{}).get('code',0)
                span.update(name=op,attributes=a,status={'code':2 if code in (2,'2','STATUS_CODE_ERROR') else 0})
                spans.append(span)
            row['scopeSpans'].append({'spans':spans})
        result['resourceSpans'].append(row)
    return json.dumps(result,separators=(',',':')).encode()
