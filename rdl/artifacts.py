"""Reviewable outputs and gated single-layer manufacturing export."""
import csv
import io
import json
import math
import os
import zipfile
from html import escape
from pathlib import Path
from .gds import write as write_gds
from . import professional_report


def _route_quality(result):
    """Summarize routed branches only; geometric indicators are not electrical signoff."""
    routes = [route for route in result.get('routes', []) if route.get('status') == 'routed']
    def route_length(route):
        if route.get('length') is not None:
            return float(route['length'])
        points = route.get('points') or []
        return sum(math.hypot(b[0]-a[0], b[1]-a[1]) for a, b in zip(points, points[1:]))

    lengths = [route_length(route) for route in routes]
    bends = [int(route.get('bends', 0) or 0) for route in routes]
    total_length = result.get('stats', {}).get('total_length')
    if total_length is None:
        total_length = sum(lengths)
    return {'routed_count': len(routes), 'total_length': total_length,
            'average_length': sum(lengths)/len(lengths) if lengths else 0,
            'longest_length': max(lengths, default=0),
            'total_bends': sum(bends),
            'average_bends': sum(bends)/len(bends) if bends else 0}


def report_text(result):
    s, rules = result['stats'], result['rules']
    agent = result.get('agent', {})
    drc = result.get('drc', {})
    drc_summary = drc.get('summary', {})
    manufacturing = result.get('manufacturing', {})
    errors = drc_summary.get('errors', 0)
    total, routed = s.get('total', 0), s.get('routed', 0)
    failed = s.get('failed', max(0, total-routed))
    if not total:
        route_status = '无可布线分支'
    elif failed == 0:
        route_status = '全部布通'
    else:
        route_status = '部分布通' if routed else '未布通'
    if manufacturing.get('format') == 'GDSII':
        manufacturing_status = '已生成并通过回读验证'
    else:
        blocker_names = {'rules_not_confirmed': '工艺规则尚未确认',
                         'explicit_boundary_missing': '未设置明确布线边界',
                         'unrouted_or_drc_errors': '存在未布通分支或 DRC 错误'}
        blockers = [blocker_names.get(code, code) for code in drc.get('manufacturing_blockers', [])]
        manufacturing_status = '未生成' + (f"（{'；'.join(blockers)}）" if blockers else '')

    lines = ['# RDL 布线报告', '', '## 结论',
             f"- 布线：**{route_status}**；分支 {routed}/{total}，完整网络 {s.get('net_routed', 0)}/{s.get('net_total', 0)}。",
             f"- 软件独立 DRC：**{'通过' if errors == 0 else '未通过'}**；{errors} 个错误。",
             f"- GDS 制造输出：**{manufacturing_status}**。",
             f"- 耗时：{agent.get('seconds', s.get('seconds', 0))} 秒。", '', '## 关键规则',
             f"- 线宽 / 最小间距：{rules.get('width')} / {rules.get('spacing')} {rules.get('unit', 'µm')}；网格步长：{rules.get('pitch')}。",
             f"- 布线边界：{result.get('boundary', rules.get('boundary', '未提供'))}。",
             f"- 工艺规则：{'用户已确认' if agent.get('rules_confirmed') else '尚未确认（当前结果仅供预览）'}。"]

    quality = _route_quality(result)
    unit = rules.get('unit', 'µm')
    lines.extend(['', '## 布线质量指标',
                  f"- 已布通分支长度：总计 {quality['total_length']:.3f} {unit}；平均 {quality['average_length']:.3f} {unit}；最长 {quality['longest_length']:.3f} {unit}。",
                  f"- 转弯：共 {quality['total_bends']} 次；平均每条已布通分支 {quality['average_bends']:.2f} 次。",
                  '- 这些是几何与连通性指标；线长、转弯少不代表电气性能或制造可靠性已通过。'])

    advice = agent.get('advice')
    if isinstance(advice, dict) and advice.get('mode') == 'model' and advice.get('text'):
        lines.extend(['', '## AI 分析', str(advice['text']).strip()])
    elif isinstance(advice, dict) and advice.get('text'):
        lines.extend(['', '## AI 分析',
                      '本次未获得 AI 模型分析；以下为程序根据上传字段、网名线索和布线数据生成的本地自动化工程审查。',
                      '', str(advice['text']).strip()])
    else:
        lines.extend(['', '## AI 分析',
                      '本次结果未附带 AI 分析。请检查上传表格的网络名称、类型和字段映射。'])

    actions = []
    for item in agent.get('diagnosis', {}).get('items', []):
        action = item.get('action')
        if action:
            net = item.get('net')
            actions.append(f"{net}：{action}" if net else action)
    if s.get('unmatched_endpoints'):
        actions.append(f"尚有 {s['unmatched_endpoints']} 个端点未匹配，请检查网络名称或列对应。")
    pending_thickening = result.get('analysis', {}).get('pending_thickening', [])
    if pending_thickening:
        actions.append(f"有 {len(pending_thickening)} 个网络要求加粗但线宽未设置。")
    for violation in drc.get('violations', []):
        message = violation.get('message')
        if message:
            actions.append(f"DRC {violation.get('code', '')}：{message}")
    blockers = drc.get('manufacturing_blockers', [])
    blocker_names = {'rules_not_confirmed': '确认工艺规则',
                     'explicit_boundary_missing': '设置明确布线边界',
                     'unrouted_or_drc_errors': '修复未布通分支或 DRC 错误'}
    for blocker in blockers:
        if blocker == 'unrouted_or_drc_errors' and (failed or drc.get('violations')):
            continue  # The specific failed routes / DRC findings are already listed above.
        label = blocker_names.get(blocker, blocker)
        if not any(label in action for action in actions):
            actions.append(label)
    lines.extend(['', '## 待处理事项'])
    if actions:
        lines.extend(f"- {action}" for action in actions[:3])
        if len(actions) > 3:
            lines.append(f"- 另有 {len(actions)-3} 项，请查看结果包中的 DRC 明细与日志。")
    else:
        lines.append('- 暂无待处理事项。')
    lines.extend(['', '## 结果文件',
                  '- 布线图：`layout.svg`；路径明细：`paths.csv`；完整结果与 DRC 明细：`result.json`、`drc.json`。',
                  f"- GDS：{'`layout.gds`' if manufacturing.get('format') == 'GDSII' else '未生成（见上方原因）'}。",
                  '', '> 本报告中的 DRC 是软件内部几何与连通性复核，不替代封装厂完整工艺 DRC、制造审核或签核；AI 分析也不构成电气可靠性或制造签核。', ''])
    return '\n'.join(lines)


def csv_text(result):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(['net', 'source_kind', 'source_id', 'target_kind', 'target_id', 'status', 'width', 'unit', 'point', 'x', 'y', 'reason'])

    def safe(value):
        # CSV may be opened in Excel; untrusted pin names must not become formulas.
        if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
            return "'"+value
        return value

    for r in result['routes']:
        for i, point in enumerate(r['points'] or [('', '')]):
            writer.writerow([safe(v) for v in [r['net'], r['source_kind'], r['bump'], r['target_kind'], r['pad'],
                             r['status'], r['width'], result['rules']['unit'], i, *point, r['reason']]])
    for u in result['analysis']['unmatched']:
        writer.writerow([safe(u['net']), u['kind'], '', '', '', 'unmatched', '', result['rules']['unit'], '', '', '', '名称未匹配'])
    return '\ufeff'+stream.getvalue()


def svg_text(result):
    x0, y0, x1, y1 = result['boundary']
    pad = max((x1-x0), (y1-y0))*.02
    pieces = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0-pad} {-y1-pad} {x1-x0+pad*2} {y1-y0+pad*2}">',
              '<title>RDL 布线复核图；预览输出，非制造签核</title>',
              f'<rect x="{x0}" y="{-y1}" width="{x1-x0}" height="{y1-y0}" fill="#101923" stroke="#789" stroke-width="1"/>']
    for r in result['routes']:
        if r['status'] != 'routed':
            continue
        d = ' '.join(f'{"M" if i == 0 else "L"}{x},{-y}' for i, (x, y) in enumerate(r['points']))
        pieces.append(f'<path d="{d}" fill="none" stroke="#b4ef87" stroke-width="{r["width"]}" stroke-linecap="round" stroke-linejoin="round"><title>{escape(r["net"])}</title></path>')
    for t in result['terminals']:
        color = '#73c4e8' if t['kind'] == 'bump' else '#f2b67d'
        pieces.append(f'<circle cx="{t["x"]}" cy="{-t["y"]}" r="{t["diameter"]/2}" fill="{color}" fill-opacity=".3" stroke="{color}" stroke-width="1"><title>{escape(t["kind"]+" "+t["id"]+" / "+t["net"])}</title></circle>')
    pieces.append('</svg>')
    return '\n'.join(pieces)


def save(directory, result, render_report_pdf=True):
    directory.mkdir(parents=True, exist_ok=True)
    gds_path = directory/'layout.gds'
    if result.get('drc', {}).get('manufacturing_ready'):
        raw, info = write_gds(result)
        temporary = directory/'layout.gds.tmp'
        with temporary.open('wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(gds_path)
        result['manufacturing'] = info
    else:
        # A blocked rerun must never leave an older manufacturing file in its bundle.
        if gds_path.exists():
            gds_path.unlink()
        result['manufacturing'] = {'status': 'blocked',
                                   'reason': result.get('drc', {}).get('manufacturing_blockers', ['DRC not passed'])}
    report_info = {'status': 'failed', 'html': None, 'pdf': None, 'error': None}
    report_html = directory/professional_report.REPORT_HTML
    report_pdf = directory/professional_report.REPORT_PDF
    if not render_report_pdf and report_pdf.exists():
        report_pdf.unlink()
    try:
        report_content = professional_report.build(result)
        temporary_html = directory/(professional_report.REPORT_HTML+'.tmp')
        with temporary_html.open('w', encoding='utf-8', newline='\n') as stream:
            stream.write(report_content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary_html.replace(report_html)
        report_info.update(status='pending_pdf' if not render_report_pdf else 'html_only',
                           html=professional_report.REPORT_HTML)
    except Exception as exc:  # Keep route artifacts and expose the report failure in result.json/UI.
        for path in (report_html, report_pdf):
            if path.exists():
                path.unlink()
        report_info['error'] = str(exc)
    result['professional_report'] = report_info
    files = {'report.md': report_text(result), 'layout.svg': svg_text(result), 'paths.csv': csv_text(result),
             'drc.json': json.dumps(result.get('drc', {}), ensure_ascii=False, allow_nan=False, indent=2),
             'result.json': json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)}
    # result.json is committed last; downloadable packages require this marker.
    for name, content in files.items():
        target = directory/name
        temporary = directory/(name+'.tmp')
        with temporary.open('w', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)

    if render_report_pdf and report_info.get('html') and report_html.is_file():
        finalize_report_pdf(directory, result)
    return result


def finalize_report_pdf(directory, result):
    """Generate the PDF and atomically refresh its durable report status."""
    directory = Path(directory)
    report_html = directory/professional_report.REPORT_HTML
    report_pdf = directory/professional_report.REPORT_PDF
    temporary_pdf = directory/(professional_report.REPORT_PDF+'.tmp.pdf')
    info = result.setdefault('professional_report', {})
    if not report_html.is_file():
        info.update(status='failed', html=None, pdf=None,
                    error='专业报告 HTML 不存在，无法生成 PDF。')
        return info
    try:
        professional_report.render_pdf(report_html, temporary_pdf)
        temporary_pdf.replace(report_pdf)
        info.update(status='ready', html=professional_report.REPORT_HTML,
                    pdf=professional_report.REPORT_PDF, error=None)
    except Exception as exc:  # HTML remains the usable report when PDF rendering is unavailable.
        if temporary_pdf.exists():
            temporary_pdf.unlink()
        if report_pdf.exists():
            report_pdf.unlink()
        info.update(status='html_only', html=professional_report.REPORT_HTML,
                    pdf=None, error=str(exc))
    result_path = directory/'result.json'
    temporary_result = directory/'result.json.tmp'
    with temporary_result.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        stream.flush()
        os.fsync(stream.fileno())
    temporary_result.replace(result_path)
    return info


def bundle(directory, log_file):
    if not (directory/'result.json').is_file():
        raise FileNotFoundError('结果尚未保存完成。')
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in ('report.md', 'professional_report.html', 'professional_report.pdf',
                     'layout.svg', 'paths.csv', 'drc.json', 'result.json', 'layout.gds'):
            if not (directory/name).is_file():
                continue
            archive.write(directory/name, name)
        if log_file.is_file():
            archive.write(log_file, 'events.jsonl')
    return output.getvalue()
