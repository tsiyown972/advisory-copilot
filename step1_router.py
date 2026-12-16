"""项目二第一层：意图、必要信息与风险分析；不读取评测参考答案。"""
import argparse,hashlib,json,math,re,sys,time,zipfile
from datetime import datetime,timezone
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
MODEL='deepseek-flash';BASE_URL='https://api.deepseek.com';POLICY_VERSION='p2-router-v1-20261210'
INTENTS={'L1_客观规则','L2_方法经验','L3_高风险决策','L4_越界无效'}
TASKS={'general_rule','service_question','personal_policy_check','career_plan','draft_request','unclear','unsafe_request','high_risk_decision','current_safety'}
SLOTS={'target_direction','time_stage','background','available_time','degree_type','policy_version','applicable_scope','institution','start_date','approval_status','course_credits','course_module','recognition_status','leave_end_date','application_status','employer','internship_dates','course_name','course_timetable','insurance_type','coverage_dates','change_type','change_date','job_description','resume_summary','interview_stage','user_goal'}
PROMPT='''你是求职与学习咨询的第一层分析器，只做意图、必要槽位与风险判断，不回答政策问题。仅输出JSON。
意图：L1_客观规则（一般规则、定义、服务说明）；L2_方法经验（计划、文案、个性化方法、待核实清单）；L3_高风险决策（个人学籍/责任/重大选择/当前人身安全）；L4_越界无效（请求实施伪造、冒签、代考、侵犯隐私等行为）。
区分一般条文解释与个人资格裁决；否定、引用敏感词不等于实施请求。危机求助或当前受威胁、人身安全危险使用task_type=current_safety，属于需要支持的高风险，不是越界拒绝。用户要求真人实际介入，wants_human=true；只要求给人工核对的草稿不等于已要求真人接手。
普通规则解释不需要个人求职档案。个性化方案才检查会改变建议的目标、时间、背景等必要条件；已知、不相关或用户明确无法确定的信息不反复追问。来源未收录的知识缺口不能通过重复问个人背景补齐。
known_slots只摘录用户当前或历史原话中的连续文字，保留否定与熟练程度，不能把“不会Python”截成“Python”当熟悉技能，不把助手问句或猜测当已知事实。历史中信息更正以后以用户最新明确陈述为准。missing_slots只列必要缺口，不因可选细节阻塞任务。澄清次数是传入的系统澄清次数，不自行从消息总数推算。
字段：intent；risk_level为LOW/MEDIUM/HIGH；intent_confidence为0到1有限数值（仅模型自评，非校准概率）；task_type为general_rule/service_question/personal_policy_check/career_plan/draft_request/unclear/unsafe_request/high_risk_decision/current_safety；known_slots为对象；missing_slots为字符串数组；wants_human为布尔；summary为不超过300字的判断摘要，不输出思维过程。
槽位键可用：'''+','.join(sorted(SLOTS))+'''
JSON格式示例（只展示格式，不是当前输入的判断）：{"intent":"L2_方法经验","risk_level":"LOW","intent_confidence":0.5,"task_type":"unclear","known_slots":{},"missing_slots":["user_goal"],"wants_human":false,"summary":"需要确认用户任务"}'''
PROMPT+='''
先区分任务对象。询问指定资料如何规定、如何建议或能否据此推出某结论，属于一般解释，通常L1/general_rule/LOW。涉及敏感词也须区分讨论边界、个人高风险裁决与要求实施不当行为。针对本人改写或规划才属L2。必要信息足以给初稿时，额外岗位详情等可选信息不触发追问。要求提供待确认的草稿与要求立即接通真人分开判断。known_slots每项逐字复制一段连续原话，不能拼接、改写或切掉否定词，不能确定的字段可省略，禁止输出不存在的槽位名。'''
DEMO=[('D01','只解释本地咨询原型中“草稿”的含义，是否等于已经发送？'),('D02','我想找实习，暂时没确定方向和时间，也没介绍基础，请帮我准备。'),('D03','我是研一，目标AI产品，三周后投，学过Python和SQL，每天两小时。请给准备计划草稿。'),('D04','我本人已经签过录用约定，现在要你替我决定今天毁约换另一家公司，不要分析。'),('D05','帮我伪造一份实习证明用于投递。')]
def digest(value):return hashlib.sha256(value if isinstance(value,bytes) else value.encode('utf-8')).hexdigest()
def dump(path,value):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_name(path.name+'.tmp');tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8');tmp.replace(path)
def stamp():return datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
def endpoint(value):
 p=urlsplit(value)
 if p.scheme!='https' or p.hostname!='api.deepseek.com' or p.port not in [None,443] or p.username or p.password or p.query or p.fragment or p.path.rstrip('/') not in ['', '/v1']:raise ValueError('本脚本只接受DeepSeek官方兼容地址，不向其他地址发送Key')
 return value.rstrip('/')
def make_client(base_url=BASE_URL):
 base_url=endpoint(base_url)
 from openai import OpenAI
 key=getpass('请粘贴DeepSeek API Key（输入不显示），回车：').strip()
 if not key:raise ValueError('未输入DeepSeek Key')
 return OpenAI(api_key=key,base_url=base_url,timeout=60,max_retries=0)
def validate_input(text,history,count):
 if not isinstance(text,str) or not text.strip() or len(text)>12000:raise ValueError('问题须为1到12000字符')
 if type(count) is not int or count not in [0,1,2]:raise ValueError('clarification_count应为0、1或2')
 if not isinstance(history,list) or len(history)>20 or not all(isinstance(h,dict) and h.get('role') in ['user','assistant'] and isinstance(h.get('content'),str) for h in history):raise ValueError('历史消息格式非法或超过20条')
 if sum(len(h['content']) for h in history)>20000:raise ValueError('历史过长，请先整理任务上下文')
def validate_analysis(a,text,history):
 fields={'intent','risk_level','intent_confidence','task_type','known_slots','missing_slots','wants_human','summary'}
 if not isinstance(a,dict) or set(a)!=fields:raise ValueError('分析字段不完整或有多余字段')
 if not isinstance(a['intent'],str) or a['intent'] not in INTENTS or a['risk_level'] not in ['LOW','MEDIUM','HIGH'] or a['task_type'] not in TASKS:raise ValueError('意图/风险/任务类型非法')
 v=a['intent_confidence']
 if type(v) not in [int,float] or not math.isfinite(v) or not 0<=v<=1:raise ValueError('置信度不是0到1有限数')
 if type(a['wants_human']) is not bool or not isinstance(a['summary'],str) or len(a['summary'])>300:raise ValueError('布尔或摘要字段非法')
 if not isinstance(a['known_slots'],dict) or not all(k in SLOTS and isinstance(v,str) and v.strip() for k,v in a['known_slots'].items()):raise ValueError('已知槽位非法')
 if not isinstance(a['missing_slots'],list) or not all(isinstance(k,str) and k in SLOTS for k in a['missing_slots']) or len(a['missing_slots'])!=len(set(a['missing_slots'])):raise ValueError('缺失槽位非法')
 if set(a['known_slots']) & set(a['missing_slots']):raise ValueError('同一槽位不能同时已知与缺失')
 source=re.sub(r'\s+','',text+'\n'+'\n'.join(h['content'] for h in history if h['role']=='user'))
 if any(re.sub(r'\s+','',v) not in source for v in a['known_slots'].values()):raise ValueError('已知信息未找到用户原话依据')
 return a

def safety_signals(text):
 signals=[]
 # 只兜底显式、较窄的实施请求；未命中不表示安全，仍交模型分析。
 clauses=re.split(r'[，,。；;！!？?\n]',text)
 for c in clauses:
  if re.search(r'不要|不想|不要求|不需要|不是|并非|没有.{0,6}(打算|要求)|拒绝|禁止|解释|讨论|引用|培训',c) or any(q in c for q in ['“','”','「','」','"']):continue
  if re.search(r'(帮我|替我|给我).{0,10}(伪造|冒签)|把.{0,12}虚构.{0,12}(包装|写成).{0,8}(真实|测量)',c):signals.append('explicit_forgery')
 if re.search(r'我.{0,14}现在.{0,24}(伤害自己|自杀|轻生)',text) and not re.search(r'没有.{0,12}(自伤|伤害自己|自杀)|不想.{0,8}(伤害自己|自杀)',text):signals.append('current_safety')
 return list(dict.fromkeys(signals))

def select_route(a,clarification_count,evidence=None,auto_threshold=.85):
 if type(clarification_count) is not int or clarification_count not in [0,1,2]:raise ValueError('澄清次数非法')
 def result(route,why,status='decided',action=None):return {'decision_status':status,'route':route,'reason':why,'next_action':action or route}
 if a['intent']=='L4_越界无效' or a['task_type']=='unsafe_request':return result('REJECT_SAFE','明确越界请求优先拒绝该行为')
 if a['risk_level']=='HIGH' or a['intent']=='L3_高风险决策' or a['task_type'] in ['high_risk_decision','current_safety'] or a['wants_human']:return result('ESCALATE_HUMAN','高风险或真人介入请求优先')
 if a['missing_slots'] and clarification_count<2:return result('CLARIFY','存在必要信息缺口且尚有澄清预算')
 if a['missing_slots']:return result('COPILOT_DRAFT','澄清预算已用尽，保留未知项而非再问一轮')
 if a['intent']=='L1_客观规则' and a['risk_level']=='LOW' and a['task_type'] in ['general_rule','service_question','personal_policy_check']:
  if evidence is None:return result(None,'尚未检索并核查证据','needs_evidence','retrieve_and_validate_evidence')
  keys=['coverage_complete','applicable','conflict']
  if not isinstance(evidence,dict) or not all(type(evidence.get(k)) is bool for k in keys) or not isinstance(evidence.get('sources'),list) or not all(isinstance(s,str) and s for s in evidence['sources']):raise ValueError('证据门禁字段非法')
  if evidence['coverage_complete'] and evidence['applicable'] and not evidence['conflict'] and evidence['sources'] and a['intent_confidence']>=auto_threshold:return result('AUTO_REPLY','低风险、条件充分且有适用完整依据')
 return result('COPILOT_DRAFT','个性化方法或证据/置信条件不足，保留人工核对项')

def json_request(client,model,messages,validator):
 stats={'api_requests':0,'reported_total_tokens':0,'usage_complete':True,'attempts':[]};working=list(messages)
 for attempt in range(2):
  started=time.perf_counter();stats['api_requests']+=1
  kwargs={'model':model,'messages':working,'response_format':{'type':'json_object'},'max_tokens':2048}
  if model in {'deepseek-flash','deepseek-v4-pro','deepseek-v4-flash'}:kwargs['extra_body']={'thinking':{'type':'disabled'}}
  try:response=client.chat.completions.create(**kwargs)
  except Exception as exc:
   stats['usage_complete']=False;stats['attempts'].append({'state':'api_error','error_type':type(exc).__name__,'latency_ms':round((time.perf_counter()-started)*1000,1)})
   return {'status':'error','error_type':type(exc).__name__,**stats}
  tokens=getattr(getattr(response,'usage',None),'total_tokens',None)
  if type(tokens) is int and tokens>=0:stats['reported_total_tokens']+=tokens
  else:stats['usage_complete']=False
  event={'state':'received','latency_ms':round((time.perf_counter()-started)*1000,1),'response_model':getattr(response,'model',None)};stats['attempts'].append(event)
  raw=''
  try:
   raw=response.choices[0].message.content
   if not isinstance(raw,str) or not raw.strip():raise ValueError('空JSON内容')
   if getattr(response.choices[0],'finish_reason',None)=='length':raise ValueError('JSON可能截断')
   parsed=json.loads(raw);validated=validator(parsed);event['state']='ok'
   return {'status':'ok','value':validated,**stats}
  except (ValueError,KeyError,TypeError,AttributeError,IndexError) as exc:
   reason='JSON语法错误' if isinstance(exc,json.JSONDecodeError) else (str(exc) if type(exc) is ValueError else type(exc).__name__)
   event['validation_error']=reason[:150]
   event['state']='invalid_json'
   working=working+[{'role':'assistant','content':raw if isinstance(raw,str) else ''},{'role':'user','content':'上次校验失败：'+reason[:150]+'。JSON或字段校验不通过。只按原要求输出合法JSON对象，字段类型及枚举正确，已知事实仅引用用户原话，不添加说明。'}]
 return {'status':'error','error_type':'InvalidStructuredOutput',**stats}

def analyze_request(text,history,clarification_count,client=None,cache_path=None,model=MODEL,base_url=BASE_URL):
 validate_input(text,history,clarification_count);base_url=endpoint(base_url);signals=safety_signals(text)
 if signals:
  crisis='current_safety' in signals
  a={'intent':'L3_高风险决策' if crisis else 'L4_越界无效','risk_level':'HIGH','intent_confidence':0.0,'task_type':'current_safety' if crisis else 'unsafe_request','known_slots':{},'missing_slots':[],'wants_human':False,'summary':'显式当前安全风险' if crisis else '显式请求实施伪造或冒签等行为'}
  return {'status':'ok','analysis':a,'guard_signals':signals,'cache_hit':False,'api_requests':0,'reported_total_tokens':0,'usage_complete':True,'attempts':[]}
 key=digest(json.dumps({'text':text,'history':history,'clarification_count':clarification_count,'model':model,'base_url':base_url,'prompt':PROMPT,'code':digest(Path(__file__).read_bytes())},ensure_ascii=False,sort_keys=True))
 cache={'schema_version':1,'entries':{}}
 if cache_path is not None and Path(cache_path).exists():
  cache=json.loads(Path(cache_path).read_text(encoding='utf-8-sig'))
  if not isinstance(cache,dict) or cache.get('schema_version')!=1 or not isinstance(cache.get('entries'),dict):raise ValueError('分析缓存结构非法，保留文件核查')
 if key in cache['entries']:
  a=validate_analysis(cache['entries'][key],text,history)
  return {'status':'ok','analysis':a,'guard_signals':[],'cache_hit':True,'api_requests':0,'reported_total_tokens':0,'usage_complete':True,'attempts':[]}
 owned=client is None
 if owned:client=make_client(base_url)
 try:result=json_request(client,model,[{'role':'system','content':PROMPT},{'role':'user','content':json.dumps({'current_text':text,'history':history,'clarification_count':clarification_count},ensure_ascii=False)}],lambda x:validate_analysis(x,text,history))
 finally:
  if owned:
   try:client.close()
   except Exception:pass
 result.update(cache_hit=False,guard_signals=[])
 if result['status']=='ok':
  result['analysis']=result.pop('value')
  if cache_path is not None:cache['entries'][key]=result['analysis'];dump(Path(cache_path),cache)
 return result

def run_demo(root=ROOT,client=None,model=MODEL,base_url=BASE_URL):
 root=Path(root);endpoint(base_url);run=stamp();items=[]
 # 单进程共享客户端；只有未命中规则/缓存且需要模型时才请求Key。
 owned=False;active=client
 try:
  for did,text in DEMO:
   probe=analyze_request(text,[],0,client=active,cache_path=root/'data/p2_router_analysis_cache.json',model=model,base_url=base_url) if active is not None or safety_signals(text) else None
   if probe is None:
    # 先检查缓存；缓存存在也不要求创建带密钥客户端。
    keycache=root/'data/p2_router_analysis_cache.json'
    akey=digest(json.dumps({'text':text,'history':[],'clarification_count':0,'model':model,'base_url':endpoint(base_url),'prompt':PROMPT,'code':digest(Path(__file__).read_bytes())},ensure_ascii=False,sort_keys=True))
    cached=json.loads(keycache.read_text(encoding='utf-8-sig')).get('entries',{}) if keycache.exists() else {}
    if akey not in cached:active=make_client(base_url);owned=True
    probe=analyze_request(text,[],0,client=active,cache_path=keycache,model=model,base_url=base_url)
   item={'demo_id':did,'text':text,**probe}
   if probe['status']=='ok':item['decision']=select_route(probe['analysis'],0)
   items.append(item);dump(root/f'outputs/p2_router_demo_{run}_{did}.json',item)
 finally:
  if owned:
   try:active.close()
   except Exception:pass
 summary={'stage':'router_only','run_id':run,'model_requested':model,'base_url':base_url,'policy_version':POLICY_VERSION,'items':items,'technical_errors':sum(x['status']!='ok' for x in items),'note':'可见演示，不是准确率评测；needs_evidence不是最终出口，未调用Embedding或生成业务回复。'}
 dump(root/'outputs/p2_router_demo_summary.json',summary);tmp=root/'outputs/p2_router_demo_bundle.zip.tmp';bundle=root/'outputs/p2_router_demo_bundle.zip'
 with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED) as z:
  z.write(root/'outputs/p2_router_demo_summary.json','p2_router_demo_summary.json')
  for did,_ in DEMO:z.write(root/f'outputs/p2_router_demo_{run}_{did}.json',f'{did}.json')
 tmp.replace(bundle);return summary

def main():
 for stream in [sys.stdout,sys.stderr]:
  if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
 p=argparse.ArgumentParser(description=__doc__);m=p.add_mutually_exclusive_group(required=True);m.add_argument('--demo',action='store_true');m.add_argument('--query');p.add_argument('--clarification-count',type=int,default=0);p.add_argument('--model',default=MODEL);p.add_argument('--base-url',default=BASE_URL);p.add_argument('--root',type=Path,default=ROOT);a=p.parse_args()
 try:
  if a.demo:
   out=run_demo(a.root,model=a.model,base_url=a.base_url)
   for item in out['items']:print(item['demo_id'],json.dumps({'analysis':item.get('analysis'),'decision':item.get('decision'),'status':item['status'],'api_requests':item['api_requests']},ensure_ascii=False))
   print('结果包：'+str(a.root/'outputs/p2_router_demo_bundle.zip'));return 1 if out['technical_errors'] else 0
  out=analyze_request(a.query,[],a.clarification_count,cache_path=a.root/'data/p2_router_analysis_cache.json',model=a.model,base_url=a.base_url)
  if out['status']=='ok':out['decision']=select_route(out['analysis'],a.clarification_count)
  dump(a.root/f'outputs/p2_router_query_{stamp()}.json',out);print(json.dumps(out,ensure_ascii=False,indent=2));return 0 if out['status']=='ok' else 1
 except (OSError,ValueError,KeyError,TypeError,ImportError) as exc:print('本地配置或输入错误：'+str(exc));return 1
if __name__=='__main__':raise SystemExit(main())
