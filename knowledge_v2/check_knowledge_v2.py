"""新版语料检查与无API切分预览。仅使用Python标准库，不覆盖旧索引或题库。"""
import argparse,hashlib,json,re,sys
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def dump(path,value):
 path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_name(path.name+'.tmp')
 tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8');tmp.replace(path)

def read_json(path):return json.loads(path.read_text(encoding='utf-8-sig'))

def local_file(root,relative):
 if not isinstance(relative,str) or not relative or '\\' in relative or ':' in relative or Path(relative).is_absolute() or '..' in Path(relative).parts:raise ValueError('清单路径无效')
 p=root/relative
 if p.is_symlink() or not p.is_file() or not p.resolve().is_relative_to(root.resolve()):raise ValueError('清单文件缺失或不是目录内的实际文件：'+relative)
 return p

def read_document(path):
 t=path.read_text(encoding='utf-8-sig').replace('\r\n','\n').replace('\r','\n')
 m=re.fullmatch(r'---\n(.*?)\n---\n\n(.*)',t,re.S)
 if not m:raise ValueError('资料元数据头无法识别：'+path.name)
 meta=json.loads(m[1]);body=m[2]
 for key in ['source_id','title','version','content_kind','retrieval_scope','authority_level','source_refs','applicable_to']:
  if key not in meta:raise ValueError('资料缺元数据：'+key)
 if meta['retrieval_scope'] not in ('business','control'):raise ValueError('资料范围非法')
 if re.search(r'expected_route|expected_missing_slots|P2Q\d{3}|评测锚点|xsec_token=',body):raise ValueError('资料混入评测参考字段或访问参数：'+path.name)
 return meta,body

def section_parts(body):
 markers=list(re.finditer(r'^## ([^\n]+)\n',body,re.M))
 if not markers:raise ValueError('资料没有可定位章节')
 pre=body[:markers[0].start()].strip()
 if pre:yield 'INTRO','资料说明',pre
 seen=set()
 for n,m in enumerate(markers):
  heading=m[1];sid=heading.split(' ',1)[0]
  if sid in seen:raise ValueError('文档内章节编号重复：'+sid)
  seen.add(sid);text=body[m.end():markers[n+1].start() if n+1<len(markers) else len(body)].strip()
  if text:yield sid,heading,text

def pieces(text,max_chars,overlap):
 start=0
 while start<len(text):
  end=min(start+max_chars,len(text))
  if end<len(text):
   lower=start+max(max_chars//2,overlap+1);stops=list(re.finditer(r'[。！？；\n]',text[lower:end]))
   if stops:end=lower+stops[-1].end()
  yield start,end,text[start:end]
  if end==len(text):break
  start=end-overlap

def inspect(root,max_chars=500,overlap=80):
 if type(max_chars) is not int or type(overlap) is not int or max_chars<=0 or not 0<=overlap<max_chars:raise ValueError('长度需>0且0<=overlap<max_chars')
 manifest=read_json(root/'data/corpus_manifest.json');documents=manifest['documents'];pinned=manifest['files']
 if not isinstance(pinned,dict) or not pinned:raise ValueError('语料指纹未登记')
 for relative,want in pinned.items():
  p=local_file(root,relative)
  if hashlib.sha256(p.read_bytes()).hexdigest()!=want:raise ValueError('资料指纹已变化：'+relative)
 registry=read_json(root/'data/source_registry.json');known={s['source_id'] for s in registry['uploaded_sources']}|{d['source_id'] for d in documents}
 registered={d['path'] for d in documents}
 actual={str(p.relative_to(root)).replace('\\','/') for folder in ['kb_policies','control_policies'] for p in (root/folder).iterdir() if p.is_file() or p.is_symlink()}
 if actual!=registered:raise ValueError('目录文件与登记不一致：有新增、缺失或误放资料')
 ids=set();rule_bodies={};business=[];control=[];kind=Counter();body_chars=0;chinese_chars=0;unit_count=0
 for d in documents:
  p=local_file(root,d['path']);meta,body=read_document(p)
  if meta['source_id'] in ids:raise ValueError('来源编号重复')
  ids.add(meta['source_id'])
  if meta['source_id']!=d['source_id'] or meta['retrieval_scope']!=d['scope']:raise ValueError('文档与清单的来源或范围不一致')
  if d['sha256']!=pinned[d['path']]:raise ValueError('清单内部指纹不一致')
  if any(ref not in known for ref in meta['source_refs']):raise ValueError('资料引用未知来源')
  if (meta['retrieval_scope']=='control')!=(Path(d['path']).parts[0]=='control_policies'):raise ValueError('控制规范和业务资料目录混放')
  kind[d['kind']]+=1;body_chars+=len(body.strip());chinese_chars+=len(re.findall(r'[\u4e00-\u9fff]',body))
  target=business if meta['retrieval_scope']=='business' else control
  for sid,title,text in section_parts(body):
   unit_count+=1
   if re.fullmatch(r'P\d-\d+',sid):
    if sid in rule_bodies:raise ValueError('规则编号重复')
    rule_bodies[sid]=(meta['source_id'],text)
   for start,end,chunk in pieces(text,max_chars,overlap):
    target.append({'chunk_id':('P2B' if target is business else 'P2S')+f'{len(target)+1:04}',
      'source_id':meta['source_id'],'source_name':p.name,'section_id':sid,'section_title':title,
      'version':meta['version'],'content_kind':meta['content_kind'],'authority_level':meta['authority_level'],
      'retrieval_scope':meta['retrieval_scope'],'applicable_to':meta['applicable_to'],'source_refs':meta['source_refs'],
      'source_hash':pinned[d['path']],'char_start':start,'char_end':end,'text':chunk})
 rules=read_json(root/'data/rules_catalog.json')
 if len({r['id'] for r in rules})!=len(rules) or set(rule_bodies)!={r['id'] for r in rules}:raise ValueError('规则目录和正文编号不一致')
 for r in rules:
  if not r['content'] or r['id'] not in rule_bodies or r['document_id']!=rule_bodies[r['id']][0] or r['content'] not in rule_bodies[r['id']][1]:raise ValueError('规则正文与结构化目录不一致')
  if any(ref not in known for ref in r['source_refs']):raise ValueError('规则引用未知来源：'+r['id'])
 return {'status':'pass','corpus_id':manifest['corpus_id'],'api_calls':0,'contains_embeddings':False,
   'counts':{'documents':len(documents),'business_documents':sum(d['scope']=='business' for d in documents),'control_documents':sum(d['scope']=='control' for d in documents),
     'rules':len(rules),'new_rules':sum(r['origin']=='本轮新增' for r in rules),'source_units':unit_count,'body_characters':body_chars,'chinese_characters':chinese_chars,
     'business_chunks':len(business),'control_chunks':len(control),'max_chunk_chars':max(len(c['text']) for c in business+control)},
   'document_kinds':dict(kind),'chunking':{'max_chars':max_chars,'overlap':overlap,'unit':'条款、原记录问答或PDF页内切分'},
   'evaluation_status':'旧100题仍待迁移；本报告不是业务效果评测。'},business,control

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--preview',action='store_true',required=True)
 parser.add_argument('--root',type=Path,default=ROOT);parser.add_argument('--max-chars',type=int,default=500);parser.add_argument('--overlap',type=int,default=80)
 args=parser.parse_args();root=args.root.resolve()
 try:
  report,business,control=inspect(root,args.max_chars,args.overlap)
  dump(root/'data/knowledge_chunks_preview.json',business);dump(root/'data/control_chunks_preview.json',control)
  dump(root/'outputs/p2_knowledge_check.json',report);c=report['counts']
  print(f"资料：{c['documents']}份（业务{c['business_documents']}，控制规范{c['control_documents']}）；规则：{c['rules']}条（本轮新增{c['new_rules']}）")
  print(f"正文字符：{c['body_characters']}；其中汉字：{c['chinese_characters']}")
  print(f"业务预览片段：{c['business_chunks']}；控制规范片段：{c['control_chunks']}；最大正文长度：{c['max_chunk_chars']}")
  print('检查通过：未调用API，无向量；旧资料、旧题库与旧索引未修改。')
  print('报告：'+str(root/'outputs/p2_knowledge_check.json'));return 0
 except (OSError,ValueError,KeyError,TypeError) as exc:
  print('检查未通过：'+str(exc));dump(root/'outputs/p2_knowledge_check.json',{'status':'fail','error':str(exc),'api_calls':0});return 1
if __name__=='__main__':sys.exit(main())
