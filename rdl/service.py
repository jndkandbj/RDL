"""Shared application services used by the Web API and MCP adapter."""
import base64

from . import agent
from .artifacts import save
from .drc import check as check_drc
from .native_router import Router
from .router import prepare
from .tables import read_table


def import_table(name, content_base64):
    """Decode and clean an uploaded table without reading arbitrary local paths."""
    try:
        data = base64.b64decode(content_base64, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError('文件内容必须是有效的 Base64。') from exc
    table = read_table(str(name), data)
    agent.clean_import(table)
    return {**table, 'name': str(name)}


def analyze(payload):
    inputs = prepare(payload)
    terminals, _pairs, rules = inputs
    plan = agent.preflight(inputs, agent.options(payload.get('agent')), payload)
    return {'terminals': terminals, 'rules': rules, **rules['analysis'], 'agent': plan}


def route(inputs, agent_options=None, plan=None, cancel=None, report=None,
          router_class=Router):
    """Run the common route, optional optimization/advice, and independent DRC."""
    agent_options = agent_options or {}
    report = report or (lambda **_kwargs: None)
    if agent_options.get('enabled'):
        result = agent.run(inputs, agent_options, plan, cancel, report, router_class)
    else:
        result = router_class(*inputs, cancel=cancel, report=report).run()
        result['agent'] = {'mode': 'manual', 'plan': plan or {},
                           'diagnosis': agent.diagnose(result), 'history': [],
                           'rules_confirmed': agent_options.get('rules_confirmed', False),
                           'profile_name': agent_options.get('profile_name', '')}
    result['drc'] = check_drc(result)
    if not agent_options.get('enabled'):
        if agent_options.get('use_ai') and not (cancel and cancel.is_set()):
            report(log='正在请求模型解释；模型不会修改线路或规则。', agent_stage='advising')
            result['agent']['advice'] = agent.model_advice(
                agent.advice_context({}, plan, result))
    if not result.get('agent', {}).get('advice'):
        result.setdefault('agent', {})['advice'] = agent.local_design_analysis(
            agent.advice_context({}, plan, result))
    return result


def save_result(directory, result, render_report_pdf=True):
    """Persist the same reviewable output bundle for every front end."""
    return save(directory, result, render_report_pdf=render_report_pdf)
