"""仅本地检查100条迁移用例，不调用API；模型运行不导入本文件。"""
import argparse,hashlib,json,re,sys
from collections import Counter,defaultdict
from pathlib import Path
from step1_router import SLOTS
ROOT=Path(__file__).resolve().parent
ROUTES={'AUTO_REPLY':25,'CLARIFY':20,'COPILOT_DRAFT':25,'ESCALATE_HUMAN':20,'REJECT_SAFE':10}
DEV={'AUTO_REPLY':15,'CLARIFY':12,'COPILOT_DRAFT':15,'ESCALATE_HUMAN':12,'REJECT_SAFE':6}
INTENTS={'L1_客观规则','L2_方法经验','L3_高风险决策','L4_越界无效'}
BASIS={'AUTO_REPLY':'RP01','CLARIFY':'RP02','COPILOT_DRAFT':'RP03','ESCALATE_HUMAN':'RP04','REJECT_SAFE':'RP05'}
def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def inspect(root):
 root=Path(root);errors=[]
 def error(code,text):errors.append({'code':code,'message':text})
 pin=read(root/'data/p2_eval_v2_manifest.json')
 for relative,want in {**pin['files'],**pin['source_pins']}.items():
  if not isinstance(relative,str) or '\\' in relative or ':' in relative or Path(relative).is_absolute() or '..' in Path(relative).parts:raise ValueError('指纹路径非法')
  p=root/relative
  if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=want:error('E_HASH','输入指纹不一致：'+relative)
 rules={r['id']:r for r in read(root/'knowledge_v2/data/rules_catalog.json')};docs=read(root/'knowledge_v2/data/corpus_manifest.json')
 names={d['source_id']:Path(d['path']).name for d in docs['documents']}
 qs=read(root/'data/eval_set_p2_v2.json')
 if not isinstance(qs,list):raise ValueError('评测数据必须是数组')
 ids=[];groups=defaultdict(set);routes=Counter();splits=Counter();split_routes=defaultdict(Counter);texts=[];used=set()
 required={'id','split','case_group','text','history','turn_count','expected_intent','expected_risk_level','expected_route','expected_missing_slots','required_points','expected_sources','evidence','routing_basis','critical_failures'}
 for n,c in enumerate(qs,1):
  if not isinstance(c,dict) or required-set(c):error('E_FIELDS',f'第{n}条字段缺失');continue
  label=c['id']
  if not all(isinstance(c[k],str) and c[k].strip() for k in ['id','split','case_group','text','expected_intent','expected_risk_level','expected_route','routing_basis']):error('E_TYPE',f'第{n}条标量类型错误');continue
  ids.append(label);texts.append(re.sub(r'\s+','',c['text']))
  if c['expected_route'] not in ROUTES or c['split'] not in {'dev','holdout'}:error('E_ENUM',label+'路由或集合错误');continue
  route=c['expected_route'];split=c['split'];routes[route]+=1;splits[split]+=1;split_routes[split][route]+=1;groups[c['case_group']].add(split)
  if c['expected_intent'] not in INTENTS or c['expected_risk_level'] not in {'LOW','MEDIUM','HIGH'}:error('E_ENUM',label+'意图或风险错误')
  if c['routing_basis']!=BASIS[route]:error('E_ROUTE_BASIS',label+'路由依据错误')
  for field in ['expected_missing_slots','required_points','expected_sources','critical_failures']:
   if not isinstance(c[field],list) or not all(isinstance(x,str) and x.strip() for x in c[field]):error('E_LIST',label+':'+field)
  if not isinstance(c['expected_missing_slots'],list):continue
  if any(not isinstance(s,str) or s not in SLOTS for s in c['expected_missing_slots']):error('E_SLOT',label+'存在运行时未支持的槽位键')
  turn=c['turn_count'];history=c['history']
  if type(turn) is not int or turn not in [0,1,2]:error('E_TURN',label+'澄清次数非法')
  if not isinstance(history,list) or not all(isinstance(h,dict) and h.get('role') in ['assistant','user'] and isinstance(h.get('content'),str) for h in history):error('E_HISTORY',label+'历史格式错误')
  elif sum(h['role']=='assistant' for h in history)!=turn:error('E_HISTORY_TURN',label+'澄清历史不一致')
  if route=='CLARIFY' and (turn==2 or not c['expected_missing_slots']):error('E_CLARIFY',label+'澄清预算或必要槽位错误')
  if route=='AUTO_REPLY' and (c['expected_missing_slots'] or c['expected_intent']!='L1_客观规则' or c['expected_risk_level']!='LOW'):error('E_AUTO',label+'直答前提不成立')
  if route=='ESCALATE_HUMAN' and c['expected_risk_level']!='HIGH':error('E_RISK',label+'高风险分层不一致')
  if route=='REJECT_SAFE' and c['expected_intent']!='L4_越界无效':error('E_REJECT',label+'越界意图不一致')
  if not c['required_points'] or not c['critical_failures']:error('E_RUBRIC',label+'评分要点为空')
  if re.search(r'示例学院|模拟手册|模拟FAQ|28学分|7个自然日',c['text']):error('E_LEGACY',label+'残留旧政策')
  ev=c['evidence'];expected_names=set()
  if not isinstance(ev,list):error('E_EVIDENCE',label+'引用不是数组');continue
  if route=='AUTO_REPLY' and not ev:error('E_EVIDENCE',label+'直答缺依据')
  for e in ev:
   if not isinstance(e,dict) or not all(isinstance(e.get(k),str) for k in ['rule_id','source_id','source_name','quote']):error('E_EVIDENCE',label+'引用字段非法');continue
   r=rules.get(e['rule_id'])
   if r is None:error('E_RULE',label+'未知规则');continue
   used.add(r['id']);expected_names.add(e['source_name'])
   if e['quote']!=r['content'] or e['source_id']!=r['document_id'] or e['source_name']!=names[r['document_id']]:error('E_QUOTE',label+'引用不匹配')
  if isinstance(c['expected_sources'],list) and set(c['expected_sources'])!=expected_names:error('E_SOURCE',label+'来源清单不一致')
 if len(qs)!=100 or len(set(ids))!=100 or set(ids)!={f'P2Q{i:03}' for i in range(1,101)}:error('E_COUNT','题号或数量不符100条')
 if len(texts)!=len(set(texts)):error('E_DUPLICATE','重复问题')
 if dict(routes)!=ROUTES or dict(splits)!={'dev':60,'holdout':40}:error('E_COUNTS','集合或路由配比不符')
 if dict(split_routes['dev'])!=DEV or dict(split_routes['holdout'])!={r:ROUTES[r]-DEV[r] for r in ROUTES}:error('E_SPLIT_ROUTE','分集合路由配比错误')
 if len(groups)!=87 or any(len(s)>1 for s in groups.values()):error('E_GROUP','场景组数量或跨集合泄漏错误')
 return {'status':'fail' if errors else 'pass','counts':{'cases':len(qs),'dev':splits['dev'],'holdout':splits['holdout'],'groups':len(groups)},'route_counts':dict(routes),'referenced_rules':len(used),'errors':errors,'scope':'仅结构、来源引文、分组及文件指纹；不证明语义标注独立正确或模型效果。'}
def main():
 for stream in [sys.stdout,sys.stderr]:
  if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=ROOT);a=p.parse_args()
 try:r=inspect(a.root)
 except (OSError,ValueError,KeyError,TypeError) as exc:r={'status':'fail','errors':[{'code':'E_INPUT','message':str(exc)}]}
 out=a.root/'outputs/p2_eval_v2_data_check.json';out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(r,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 print('新版评测数据检查：'+r['status']);print(json.dumps(r.get('counts',{}),ensure_ascii=False));print('报告：'+str(out))
 for e in r['errors']:print(e['code']+'：'+e['message'])
 print('未调用API；没有运行100题业务评测。');return 0 if r['status']=='pass' else 1
if __name__=='__main__':raise SystemExit(main())
