"""项目二新版知识库：--build入库，--check本地检查，--smoke两题检索。"""
import argparse,hashlib,json,math,re,sys,zipfile
from datetime import datetime,timezone
from pathlib import Path
import check_knowledge_v2 as corpus
import embedding_backend_v2 as backend
ROOT=Path(__file__).resolve().parent
INPUT_SCHEMA='p2-knowledge-evidence-v2'
SMOKE_QUERIES=['管理科学与工程培养方案要求修课多少学分？补修课算不算学分？','校外实习续假至少提前几天申请？需要向谁提出申请？']

def sha_file(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def payload_hash(payload):
 return backend.digest(json.dumps({k:v for k,v in payload.items() if k!='payload_hash'},ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False))
def stamp():return datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
def embedding_text(chunk):
 return (f"主题：{chunk['section_title']}\n来源：{chunk['source_name']}\n证据类型：{chunk['authority_level']} / {chunk['content_kind']}\n"
         f"版本：{chunk['version']}\n适用对象：{chunk['applicable_to']}\n正文：{chunk['text']}")
def current_chunks(root):
 report,chunks,_=corpus.inspect(root)
 return report,[{**c,'embedding_text':embedding_text(c)} for c in chunks]
def safe_log(path,report):
 try:backend.write_json(path,report);return True
 except OSError:return False

def build_index(root=ROOT,client=None,base_url=backend.BASE_URL,progress=None):
 root=Path(root);base_url=backend.normalized_url(base_url)
 manifest_hash=sha_file(root/'data/corpus_manifest.json');source_report,chunks=current_chunks(root)
 report={'state':'started','corpus_id':source_report['corpus_id'],'business_chunks':len(chunks),'model':backend.MODEL,'dimensions':backend.DIMENSIONS,'base_url':base_url}
 log=root/f'outputs/p2_index_build_{stamp()}.json';stats=None
 try:
  ready,stats=backend.embed_chunks(chunks,root/'data/embedding_cache_v2.json',client=client,base_url=base_url,on_batch=progress)
  _,fresh=current_chunks(root)
  if fresh!=chunks or sha_file(root/'data/corpus_manifest.json')!=manifest_hash:raise ValueError('入库期间资料发生变化；保留缓存，核对来源后重跑')
  payload={'schema_version':2,'input_schema':INPUT_SCHEMA,'corpus_id':source_report['corpus_id'],'corpus_manifest_sha256':manifest_hash,
    'embedding_config':{'base_url':base_url,'model':backend.MODEL,'dimensions':backend.DIMENSIONS},'chunking':source_report['chunking'],'chunks':ready}
  payload['payload_hash']=payload_hash(payload);backend.write_json(root/'data/policy_chunks.json',payload)
  report.update(state='ok',stats=stats,index_file='data/policy_chunks.json',index_payload_hash=payload['payload_hash']);report['log_saved']=safe_log(log,report)
  return ready,report
 except backend.IngestError as exc:
  report.update(state='error',error_code=exc.code,error_type=exc.error_type,status_code=exc.status_code,stats=exc.stats)
  safe_log(log,report);raise
 except (OSError,ValueError) as exc:
  report.update(state='error',error_type=type(exc).__name__)
  if stats is not None:report['stats']=stats
  safe_log(log,report);raise

def load_index(root=ROOT):
 root=Path(root);p=root/'data/policy_chunks.json'
 try:payload=json.loads(p.read_text(encoding='utf-8-sig'))
 except (OSError,UnicodeError,json.JSONDecodeError):raise ValueError('找不到有效正式索引，请先执行--build') from None
 if not isinstance(payload,dict) or payload.get('schema_version')!=2 or payload.get('input_schema')!=INPUT_SCHEMA:raise ValueError('正式索引结构与新版不兼容')
 if payload.get('payload_hash')!=payload_hash(payload):raise ValueError('索引内容或向量校验失败')
 if payload.get('corpus_manifest_sha256')!=sha_file(root/'data/corpus_manifest.json'):raise ValueError('语料版本已变化，不能继续使用旧索引')
 source_report,expected=current_chunks(root);actual=payload.get('chunks');config=payload.get('embedding_config',{})
 if (config.get('model')!=backend.MODEL or config.get('dimensions')!=backend.DIMENSIONS
     or backend.normalized_url(config.get('base_url',''))!=config.get('base_url')):raise ValueError('索引向量配置无效')
 if payload.get('corpus_id')!=source_report['corpus_id'] or payload.get('chunking')!=source_report['chunking']:raise ValueError('索引与当前语料配置不一致')
 if not isinstance(actual,list) or len(actual)!=len(expected):raise ValueError('正式索引片段数量不完整')
 for got,want in zip(actual,expected):
  if not isinstance(got,dict) or any(got.get(k)!=v for k,v in want.items()):raise ValueError('正式索引文本、来源或范围与当前资料不一致')
  if not backend.valid_vector(got.get('embedding'),backend.DIMENSIONS):raise ValueError('正式索引有无效向量')
  key=backend.cache_key(want['embedding_text'],config['base_url'],config['model'],config['dimensions'])
  if got.get('embedding_key')!=key or got.get('embedding_model')!=config['model'] or got.get('embedding_dimensions')!=config['dimensions'] or got.get('embedding_base_url')!=config['base_url']:raise ValueError('向量与输入配置不一致')
 return payload

def check_index(root=ROOT):
 root=Path(root);payload=load_index(root);chunks=payload['chunks']
 report={'status':'pass','corpus_id':payload['corpus_id'],'chunk_count':len(chunks),'dimensions':sorted({len(c['embedding']) for c in chunks}),
   'business_source_count':len({c['source_id'] for c in chunks}),'control_chunk_count':sum(c['retrieval_scope']=='control' for c in chunks),'api_calls':0,
   'scope':'本地检查数量、向量维度与数值、语料指纹、来源/范围与输入配置，不证明检索质量或政策现行性'}
 backend.write_json(root/'outputs/p2_index_check.json',report);return report

def features(text):
 text=re.sub(r'\s+','',text.lower());tokens=set(re.findall(r'[a-z0-9_]+',text))
 for seq in re.findall(r'[\u4e00-\u9fff]+',text):
  tokens.update(seq[i:i+2] for i in range(len(seq)-1))
 return tokens

def unit_vector(vector):
 if not isinstance(vector,list) or not vector or not all(type(x) in (int,float) and math.isfinite(x) for x in vector):raise ValueError('检索向量数值无效')
 scale=max(abs(x) for x in vector)
 if scale==0:raise ValueError('检索向量不能为全零')
 scaled=[x/scale for x in vector];norm=math.hypot(*scaled)
 return [x/norm for x in scaled]

def rank_hits(query,chunks,query_vector,top_k=5):
 if not isinstance(query,str) or not query.strip() or type(top_k) is not int or top_k<=0:raise ValueError('检索问题不能为空，top_k需为正整数')
 if not isinstance(query_vector,list) or not query_vector or not all(type(x) in (int,float) and math.isfinite(x) for x in query_vector):raise ValueError('问题向量无效')
 qunit=unit_vector(query_vector)
 qterms=features(query);hits=[]
 for c in chunks:
  v=c['embedding']
  if len(v)!=len(query_vector):raise ValueError('检索向量维度不一致')
  cosine=max(-1.,min(1.,sum(a*b for a,b in zip(unit_vector(v),qunit))))
  overlap=len(qterms & features(c['section_title']+' '+c['text']))/max(1,len(qterms))
  hit={k:c[k] for k in ['chunk_id','source_id','text']}
  for k in ['source_name','section_id','section_title','authority_level','content_kind','applicable_to','source_refs']:
   if k in c:hit[k]=c[k]
  hit.update(cosine_score=round(cosine,6),keyword_score=round(overlap,6),combined_score=round(.8*cosine+.2*overlap,6));hits.append(hit)
 return sorted(hits,key=lambda c:c['combined_score'],reverse=True)[:top_k]

def run_smoke(root=ROOT,client=None):
 root=Path(root);payload=load_index(root);check=check_index(root);config=payload['embedding_config'];sid=stamp();report={'state':'started','run_id':sid,'queries':[]}
 matching_log=None
 for log in sorted((root/'outputs').glob('p2_index_build_*.json'),reverse=True):
  try:record=json.loads(log.read_text(encoding='utf-8-sig'))
  except (OSError,ValueError):continue
  if (isinstance(record,dict) and record.get('state')=='ok' and record.get('index_payload_hash')==payload['payload_hash'] and record.get('corpus_id')==payload['corpus_id']):
   matching_log=log;break
 if matching_log is None:raise ValueError('缺少当前索引对应的成功入库日志；保留缓存重新执行--build，再运行--smoke')
 try:
  queries=[{'query':q,'embedding_text':q} for q in SMOKE_QUERIES]
  vectors,stats=backend.embed_chunks(queries,root/'data/query_embedding_cache_v2.json',client=client,base_url=config['base_url'],model=config['model'],dimensions=config['dimensions'])
  # 查询期间也不能在被修改的语料上继续宣告验收通过。
  current=load_index(root)
  if current['payload_hash']!=payload['payload_hash']:raise ValueError('检索期间正式索引发生变化，请重新运行检索')
  for q in vectors:report['queries'].append({'query':q['query'],'hits':rank_hits(q['query'],payload['chunks'],q['embedding'],5)})
  report.update(status='completed_pending_content_review',state='ok',query_stats=stats,
      note='这里只展示候选资料，未调用DeepSeek、未生成答案、未判断直答/澄清/拒答；相似度不等于事实正确概率。')
  backend.write_json(root/'outputs/p2_retrieval_smoke.json',report)
  paths=[root/'outputs/p2_index_check.json',root/'outputs/p2_retrieval_smoke.json']
  paths.append(matching_log)
  bundle=root/'outputs/p2_index_acceptance_bundle.zip';temp_bundle=bundle.with_name(bundle.name+'.tmp')
  with zipfile.ZipFile(temp_bundle,'w',zipfile.ZIP_DEFLATED) as z:
   for p in paths:z.write(p,p.name)
  temp_bundle.replace(bundle)
  return report
 except backend.IngestError as exc:
  report.update(state='error',error_code=exc.code,error_type=exc.error_type,status_code=exc.status_code,query_stats=exc.stats)
  safe_log(root/f'outputs/p2_retrieval_error_{sid}.json',report);raise

def main():
 for stream in (sys.stdout,sys.stderr):
  if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
 p=argparse.ArgumentParser(description=__doc__);m=p.add_mutually_exclusive_group(required=True)
 for name in ['build','check','smoke']:m.add_argument('--'+name,action='store_true')
 p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--base-url',default=backend.BASE_URL,help='仅入库时使用；沿用百炼已成功的base_url，不包含Key')
 a=p.parse_args();root=a.root.resolve()
 try:
  if a.build:
   ready,r=build_index(root,base_url=a.base_url,progress=lambda done,total:print(f'新向量进度：{done}/{total}',flush=True));s=r['stats']
   print(f"入库完成：业务片段{len(ready)}；每段{backend.DIMENSIONS}维；控制规范未向量化")
   print(f"缓存复用：{s['cache_hit_chunks']}段；本次接口请求：{s['api_requests']}次；返回报告Token：{s['reported_total_tokens']}；用量是否完整：{s['usage_complete']}")
   print('正式索引：'+str(root/'data/policy_chunks.json'))
   if not r['log_saved']:print('正式索引已保存，但日志写入失败，请保留本次终端统计。')
  elif a.check:
   r=check_index(root);print(f"索引检查通过：{r['chunk_count']}段；向量维度{r['dimensions']}；业务来源{r['business_source_count']}；控制片段{r['control_chunk_count']}；API调用0次")
  else:
   r=run_smoke(root)
   for i,q in enumerate(r['queries'],1):
    print(f"\n问题{i}：{q['query']}")
    for j,h in enumerate(q['hits'],1):print(f"[S{j}] {h['source_name']} | {h['section_id']} | 向量{h['cosine_score']:.4f} | 综合{h['combined_score']:.4f}\n{h['text']}\n")
   print(r['note']);print('本次查询接口请求：'+str(r['query_stats']['api_requests']))
   print('结果包：'+str(root/'outputs/p2_index_acceptance_bundle.zip'))
  return 0
 except backend.IngestError as exc:
  print(str(exc));print('本次接口步骤未完成，保留缓存和outputs错误日志；不要删除缓存反复重跑。');return 1
 except (OSError,ValueError,KeyError,TypeError) as exc:
  print('本地检查未通过：'+str(exc));return 1
if __name__=='__main__':raise SystemExit(main())
