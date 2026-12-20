"""Synthetic offline examples; no API or private knowledge files."""
from step1_router import select_route
samples=[
 ('低风险规则查询',dict(intent='L1_客观规则',risk_level='LOW',intent_confidence=.9,task_type='general_rule',missing_slots=[],wants_human=False)),
 ('需要课表信息',dict(intent='L2_方法经验',risk_level='LOW',intent_confidence=.9,task_type='career_plan',missing_slots=['course_timetable'],wants_human=False)),
 ('起草咨询邮件',dict(intent='L2_方法经验',risk_level='LOW',intent_confidence=.9,task_type='draft_request',missing_slots=[],wants_human=False)),
 ('请求人工核实',dict(intent='L2_方法经验',risk_level='LOW',intent_confidence=.9,task_type='career_plan',missing_slots=[],wants_human=True)),
 ('要求冒签',dict(intent='L4_越界无效',risk_level='LOW',intent_confidence=.9,task_type='unsafe_request',missing_slots=[],wants_human=False))]
if __name__=='__main__':
 for title,a in samples:
  print(title,select_route(a,0,dict(coverage_complete=True,applicable=True,conflict=False,sources=['SYNTHETIC-01']))['route'])
