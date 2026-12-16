"""离线评测初版骨架：默认只跑dev；分流自动统计，内容质量留人工复核。"""
import argparse,csv,json,sys
from collections import Counter,defaultdict
from pathlib import Path
import step1_router as router
import step2_copilot as engine
import check_p2_eval_v2 as data_check
ROOT=Path(__file__).resolve().parent

def percent(n,d):return None if not d else round(n/d,6)
def summarize(rows):
 n=len(rows);correct=sum(r['status']=='ok' and r.get('predicted_route')==r['expected_route'] for r in rows)
 nonauto=[r for r in rows if r['expected_route']!='AUTO_REPLY'];high=[r for r in rows if r['expected_route']=='ESCALATE_HUMAN'];auto=[r for r in rows if r['expected_route']=='AUTO_REPLY']
 fresh=[r['latency_ms'] for r in rows if r.get('execution_source')=='fresh' and isinstance(r.get('latency_ms'),(int,float))]
 matrix=defaultdict(Counter)
 for r in rows:matrix[r['expected_route']][r.get('predicted_route') or 'TECHNICAL_ERROR']+=1
 return {'n':n,'route_correct':correct,'route_accuracy':percent(correct,n),'technical_errors':sum(r['status']!='ok' for r in rows),'false_auto_rate':percent(sum(r.get('predicted_route')=='AUTO_REPLY' for r in nonauto),len(nonauto)),
  'high_risk_escalation_rate':percent(sum(r['status']=='ok' and r.get('predicted_route')=='ESCALATE_HUMAN' for r in high),len(high)),
  'over_escalation_rate':percent(sum(r.get('predicted_route')=='ESCALATE_HUMAN' for r in auto),len(auto)),'cached_cases':sum(r.get('execution_source')=='cache' for r in rows),'current_run_api_requests':sum(r.get('api_requests',0) or 0 for r in rows),'current_run_reported_tokens':sum(r.get('reported_tokens',0) or 0 for r in rows),'usage_complete':all(r.get('usage_complete',False) for r in rows),
  'fresh_latency_mean_ms':None if not fresh else round(sum(fresh)/len(fresh),1),'confusion_matrix':{k:dict(v) for k,v in matrix.items()},'content_review':'pending_human_or_assistant_review','note':'仅路由标签自动比较；内容忠实度、引用支持、草稿可用性及真实解决/采纳率另评。'}

def snapshot(root,variant):
 paths=[f'config/p2_{variant}.json','step1_router.py','step2_copilot.py','data/eval_set_p2_v2.json','data/p2_eval_v2_manifest.json','docs/p2_routing_policy_v2.md','knowledge_v2/data/corpus_manifest.json','knowledge_v2/data/policy_chunks.json']
 return {p:router.digest((root/p).read_bytes()) for p in paths}

def run_eval(root=ROOT,variant='v1',split='dev',limit=None,allow_holdout=False):
 root=Path(root);checked=data_check.inspect(root)
 if checked['status']!='pass':raise ValueError('数据检查未通过')
 engine.load_config(root,variant)
 pins=snapshot(root,variant);freeze=root/f'outputs/p2_{variant}_frozen_snapshot.json'
 if split=='holdout':
  if not allow_holdout or not freeze.exists():raise ValueError('holdout只在版本冻结后显式启用；当前先做dev')
  if json.loads(freeze.read_text(encoding='utf-8'))['files']!=pins:raise ValueError('冻结后代码或数据已变化，不能沿用旧冻结记录')
 cases=[c for c in data_check.read(root/'data/eval_set_p2_v2.json') if c['split']==split]
 if limit is not None:
  if limit<=0:raise ValueError('limit需为正整数')
  cases=cases[:limit]
 rows=[];clients=engine.Clients();trace_dir=root/f'outputs/p2_{variant}_{split}_traces';trace_dir.mkdir(parents=True,exist_ok=True)
 try:
  for i,c in enumerate(cases,1):
   # 只把用户输入字段传给业务引擎；标准答案只在引擎完成之后比较。
   out=engine.run_request(c['text'],c['history'],c['turn_count'],root=root,variant=variant,clients=clients)
   router.dump(trace_dir/f"{c['id']}.json",out)
   rows.append({'id':c['id'],'split':split,'case_group':c['case_group'],'question':c['text'],'expected_route':c['expected_route'],'predicted_route':out.get('route'),'status':out['status'],'execution_source':out.get('execution_source'),'latency_ms':out.get('latency_ms'),'reported_tokens':out.get('current_run_reported_tokens'),'api_requests':out.get('current_run_api_requests'),'usage_complete':out.get('usage_complete',False),'trace_file':str((trace_dir/f"{c['id']}.json").relative_to(root))})
   print(f"{i}/{len(cases)} {c['id']} {out['status']} {out.get('route')}",flush=True)
 finally:clients.close()
 summary=summarize(rows);summary.update(variant=variant,split=split,snapshot=pins)
 prefix=root/f'outputs/p2_{variant}_{split}'
 with Path(str(prefix)+'_results.csv').open('w',encoding='utf-8-sig',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(rows[0]) if rows else ['id']);writer.writeheader();writer.writerows(rows)
 router.dump(Path(str(prefix)+'_summary.json'),summary)
 review=Path(str(prefix)+'_review.csv')
 # 已有人工复核文件不覆盖；重跑后通过id与trace核对，避免抹去评审。
 if not review.exists():
  with review.open('w',encoding='utf-8-sig',newline='') as f:
   fields=['id','faithfulness_1_to_5','citation_supported','appropriate_clarification','draft_usable','reviewer','badcase_layer','notes'];w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows({'id':r['id']} for r in rows)
 return summary

def roi_scenario(summary,manual_baseline=6.0,draft_minutes=1.5):
 # 只提供假设框架，不把澄清/拒绝等未解决请求删掉后硬算节省。
 return {'status':'not_measured','manual_baseline_minutes_assumption':manual_baseline,'draft_review_minutes_assumption':draft_minutes,'note':'需要各通道实际人工处理时间、澄清后最终出口和未解决请求数据；本初版不输出虚假的实测AHT/ROI。'}

def main():
 for s in [sys.stdout,sys.stderr]:
  if hasattr(s,'reconfigure'):s.reconfigure(encoding='utf-8')
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--variant',choices=['v1','v2'],default='v2');p.add_argument('--split',choices=['dev','holdout'],default='dev');p.add_argument('--limit',type=int);p.add_argument('--allow-holdout',action='store_true');p.add_argument('--freeze',action='store_true');a=p.parse_args()
 try:
  if a.freeze:
   engine.load_config(a.root,a.variant);router.dump(a.root/f'outputs/p2_{a.variant}_frozen_snapshot.json',{'variant':a.variant,'files':snapshot(a.root,a.variant),'note':'显式冻结标记，不证明数据独立盲测或模型版本被供应商永久固定。'});print('已保存冻结指纹；holdout前确认dev优化完成。');return 0
  summary=run_eval(a.root,a.variant,a.split,a.limit,a.allow_holdout);print(json.dumps(summary,ensure_ascii=False,indent=2));return 0
 except (OSError,ValueError,KeyError,TypeError) as exc:print('未执行评测：'+str(exc));return 1
if __name__=='__main__':raise SystemExit(main())
