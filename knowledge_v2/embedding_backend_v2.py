"""百炼Embedding适配；批次校验、缓存续跑及安全用量记录。"""
from getpass import getpass
import hashlib,json,math,time
from pathlib import Path
from urllib.parse import urlsplit
BASE_URL='https://dashscope.aliyuncs.com/compatible-mode/v1'
MODEL='text-embedding-v4'
DIMENSIONS=1024
BATCH_SIZE=10

def embedding_input(chunk):
    return chunk['embedding_text']

def digest(value):
    return hashlib.sha256(value if isinstance(value,bytes) else value.encode('utf-8')).hexdigest()

def write_json(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    temp.replace(path)

def normalized_url(value):
    p=urlsplit(value)
    if p.scheme!='https' or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise ValueError('接口地址应为不含密钥、用户名或查询参数的HTTPS base_url。')
    if p.hostname not in {'dashscope.aliyuncs.com','dashscope-intl.aliyuncs.com','dashscope-us.aliyuncs.com'} or p.port not in (None,443) or p.path.rstrip('/')!='/compatible-mode/v1':
        raise ValueError('本脚本只支持百炼已列明的兼容接口地址；其他工作空间地址需先核对后适配，勿输入Key。')
    return value.rstrip('/')

def valid_vector(value,dimensions=DIMENSIONS):
    return (isinstance(value,list) and len(value)==dimensions
            and all(type(x) in (int,float) and math.isfinite(x) for x in value)
            and any(x!=0 for x in value))

def cache_key(text,base_url=BASE_URL,model=MODEL,dimensions=DIMENSIONS):
    return digest(json.dumps({'input_schema':'p2-knowledge-evidence-v2','base_url':normalized_url(base_url),
      'model':model,'dimensions':dimensions,'encoding_format':'float','text':text},ensure_ascii=False,sort_keys=True))

def make_client(base_url):
    try:from openai import OpenAI
    except ImportError:raise ValueError('当前Python无法导入openai；请保留报错并核对Anaconda环境。') from None
    key=getpass('请粘贴百炼API Key（用于Embedding，输入不显示），然后回车：').strip()
    if not key:raise ValueError('未输入百炼API Key。')
    return OpenAI(api_key=key,base_url=base_url,timeout=60.0,max_retries=0)

class IngestError(RuntimeError):
    def __init__(self,code,error_type,stats,status_code=None):
        self.code=code;self.error_type=error_type;self.stats=stats;self.status_code=status_code
        super().__init__(f'{code}：{error_type}'+(f'，HTTP {status_code}' if status_code else ''))

def embed_chunks(chunks,cache_path,client=None,base_url=BASE_URL,model=MODEL,dimensions=DIMENSIONS,on_batch=None):
    """每批校验后缓存；不保存密钥或原始接口异常文本。client只供测试/复用客户端。"""
    base_url=normalized_url(base_url);cache_path=Path(cache_path)
    cache={'schema_version':1,'entries':{}}
    if cache_path.exists():
        def reject_constant(value):raise ValueError('缓存含非有限数值')
        try:cache=json.loads(cache_path.read_text(encoding='utf-8-sig'),parse_constant=reject_constant)
        except (OSError,UnicodeError,ValueError):raise ValueError('向量缓存无法读取，先保留文件核查，不要删除重跑。') from None
        if not isinstance(cache,dict) or cache.get('schema_version')!=1 or not isinstance(cache.get('entries'),dict):
            raise ValueError('向量缓存结构不兼容，请先保留文件核查。')
    entries=cache['entries'];pending={};keys=[];hits=0
    for chunk in chunks:
        text=embedding_input(chunk);key=cache_key(text,base_url,model,dimensions);keys.append(key)
        if valid_vector(entries.get(key),dimensions):hits+=1
        else:pending[key]=text
    stats={'new_unique_inputs':len(pending),'cache_hit_chunks':hits,'api_requests':0,
           'reported_total_tokens':0,'usage_complete':True,'events':[]}
    owned=False
    if pending and client is None:client=make_client(base_url);owned=True
    try:
        items=list(pending.items())
        for offset in range(0,len(items),BATCH_SIZE):
            batch=items[offset:offset+BATCH_SIZE];event={'input_count':len(batch),'usage_tokens':None,'state':'pending'}
            stats['api_requests']+=1;stats['events'].append(event);started=time.perf_counter()
            try:
                response=client.embeddings.create(model=model,input=[text for _,text in batch],dimensions=dimensions,encoding_format='float')
            except Exception as exc:
                event.update(state='error',error_type=type(exc).__name__,status_code=getattr(exc,'status_code',None),latency_ms=round((time.perf_counter()-started)*1000,1))
                stats['usage_complete']=False
                raise IngestError('API_ERROR',type(exc).__name__,stats,getattr(exc,'status_code',None)) from None
            event['latency_ms']=round((time.perf_counter()-started)*1000,1)
            tokens=getattr(getattr(response,'usage',None),'total_tokens',None)
            if type(tokens) is int and tokens>=0:event['usage_tokens']=tokens;stats['reported_total_tokens']+=tokens
            else:stats['usage_complete']=False
            try:
                returned={}
                if len(response.data)!=len(batch):raise ValueError('count')
                for item in response.data:
                    if type(item.index) is not int or item.index in returned:raise ValueError('indices')
                    if not valid_vector(item.embedding,dimensions):raise ValueError('vector')
                    returned[item.index]=[float(x) for x in item.embedding]
                if set(returned)!=set(range(len(batch))):raise ValueError('indices')
            except (AttributeError,TypeError,ValueError):
                event.update(state='error',error_type='InvalidEmbeddingResponse')
                raise IngestError('INVALID_RESPONSE','InvalidEmbeddingResponse',stats) from None
            for i,(key,_) in enumerate(batch):entries[key]=returned[i]
            try:write_json(cache_path,cache)
            except OSError as exc:
                event.update(state='error',error_type=type(exc).__name__)
                raise IngestError('CACHE_WRITE_FAILED',type(exc).__name__,stats) from None
            event['state']='ok'
            if on_batch is not None:on_batch(min(offset+BATCH_SIZE,len(items)),len(items))
    finally:
        if owned:
            try:client.close()
            except Exception:pass
    ready=[{**c,'embedding':entries[key],'embedding_model':model,'embedding_dimensions':dimensions,
            'embedding_base_url':base_url,'embedding_key':key} for c,key in zip(chunks,keys)]
    return ready,stats
