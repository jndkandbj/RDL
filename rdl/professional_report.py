"""Generate a self-contained professional HTML/PDF review from a route result."""
from __future__ import annotations

import html
import math
import os
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from .agent import CATEGORIES, infer_design_intent


REPORT_HTML = 'professional_report.html'
REPORT_PDF = 'professional_report.pdf'

BLOCKER_LABELS = {
    'rules_not_confirmed': '工艺规则尚未由用户或封装厂确认',
    'explicit_boundary_missing': '尚未设置封装厂确认的明确布线边界',
    'pending_thickening': '存在要求加粗但尚未指定线宽的网络',
    'unrouted_routes': '存在未布通分支',
    'drc_errors': '软件内部 DRC 存在错误',
    'unmatched_endpoints': '存在未匹配端点',
}


def esc(value):
    return html.escape(str(value), quote=True)


def route_length(route):
    if route.get('length') is not None:
        return float(route['length'])
    points = route.get('points') or []
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def route_metrics(result):
    rows = []
    for route in result.get('routes', []):
        if route.get('status') != 'routed':
            continue
        source, target = route.get('source', (0, 0)), route.get('target', (0, 0))
        dx, dy = abs(float(source[0])-float(target[0])), abs(float(source[1])-float(target[1]))
        ideal = max(dx, dy)+(math.sqrt(2)-1)*min(dx, dy)
        length = route_length(route)
        rows.append({**route, '_length': length, '_detour': length/ideal if ideal else 1.0,
                     '_bends': int(route.get('bends', 0) or 0)})
    rows.sort(key=lambda item: (item['_detour'], item['_length'], item['_bends']), reverse=True)
    return rows


def percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return 0
    return ordered[min(len(ordered)-1, max(0, round((len(ordered)-1)*fraction)))]


def color_for(role):
    return {'power': '#ff8a65', 'ground': '#64b5f6', 'clock': '#ffd166',
            'reset': '#f48fb1', 'spi': '#4dd0e1', 'receive': '#9b8cff',
            'test': '#81c784', 'program': '#f6b26b', 'other': '#b9c6d3'}.get(role, '#b9c6d3')


def make_svg(result, roles, highlight=(), zoom=None):
    boundary = result.get('boundary') or result.get('rules', {}).get('boundary') or [-1, -1, 1, 1]
    x0, y0, x1, y1 = map(float, zoom or boundary)
    pad = max(x1-x0, y1-y0, 1)*.035
    vx0, vy0, vx1, vy1 = x0-pad, y0-pad, x1+pad, y1+pad
    highlighted = set(highlight)
    pieces = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vx0:.3f} {-vy1:.3f} {vx1-vx0:.3f} {vy1-vy0:.3f}" preserveAspectRatio="xMidYMid meet">',
        '<defs><filter id="glow"><feGaussianBlur stdDeviation="8" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>',
        f'<rect x="{x0}" y="{-y1}" width="{x1-x0}" height="{y1-y0}" rx="16" fill="#0b1220" stroke="#34465e" stroke-width="8"/>',
    ]
    die = result.get('rules', {}).get('die') or result.get('die')
    if die and len(die) == 4:
        pieces.append(f'<rect x="{die[0]}" y="{-die[3]}" width="{die[2]-die[0]}" height="{die[3]-die[1]}" fill="none" stroke="#8291a6" stroke-width="4" opacity=".65"/>')
    for route in result.get('routes', []):
        points = route.get('points') or []
        if route.get('status') != 'routed' or not points:
            continue
        key = (route.get('net'), route.get('bump'), route.get('pad'))
        selected = key in highlighted
        opacity = 1 if selected or not highlighted else .16
        width = max(float(route.get('width', 1))*(2.1 if selected else 1), 1.6)
        path = ' '.join(('M' if index == 0 else 'L')+f'{point[0]:.3f},{-point[1]:.3f}'
                        for index, point in enumerate(points))
        if selected:
            pieces.append(f'<path d="{path}" fill="none" stroke="#fff" stroke-width="{width+9:.2f}" opacity=".35" filter="url(#glow)"/>')
        pieces.append(f'<path d="{path}" fill="none" stroke="{color_for(roles.get(route.get("net"), "other"))}" stroke-width="{width:.2f}" stroke-linecap="round" stroke-linejoin="round" opacity="{opacity}"/>')
    for terminal in result.get('terminals', []):
        x, y = float(terminal['x']), float(terminal['y'])
        if not (vx0 <= x <= vx1 and vy0 <= y <= vy1):
            continue
        color = '#5bd6ff' if terminal.get('kind') == 'bump' else '#ffb56b'
        pieces.append(f'<circle cx="{x}" cy="{-y}" r="{float(terminal.get("diameter", 1))/2:.2f}" fill="{color}" fill-opacity=".22" stroke="{color}" stroke-width="3"/>')
    pieces.append('</svg>')
    return ''.join(pieces)


def _list(items, empty='无'):
    return ''.join(f'<li>{item}</li>' for item in items) if items else f'<li>{esc(empty)}</li>'


def build(result):
    stats, rules, drc = result.get('stats', {}), result.get('rules', {}), result.get('drc', {})
    analysis, agent = result.get('analysis', {}), result.get('agent', {})
    intent = infer_design_intent(result.get('terminals', []), analysis)
    roles = {item['net']: item['name_inference'] for item in intent['networks']}
    rows = route_metrics(result)
    risk = rows[:10]
    top_keys = [(row.get('net'), row.get('bump'), row.get('pad')) for row in rows[:3]]
    zoom_points = [point for row in rows[:3] for point in (row.get('points') or [])]
    zoom = None
    if zoom_points:
        xs, ys = [p[0] for p in zoom_points], [p[1] for p in zoom_points]
        margin = max(max(xs)-min(xs), max(ys)-min(ys), 100)*.06+100
        zoom = [min(xs)-margin, min(ys)-margin, max(xs)+margin, max(ys)+margin]

    drc_errors = int(drc.get('summary', {}).get('errors', len(drc.get('violations', []))) or 0)
    manufacturing_ready = bool(drc.get('manufacturing_ready'))
    rules_confirmed = bool(agent.get('rules_confirmed'))
    boundary_explicit = rules.get('boundary_source') == 'explicit'
    pending = analysis.get('pending_thickening', [])
    routed, total = int(stats.get('routed', 0)), int(stats.get('total', 0))
    net_routed, net_total = int(stats.get('net_routed', 0)), int(stats.get('net_total', 0))
    if routed < total:
        verdict, verdict_class = '布线尚未全部完成，需要先关闭未布通分支', 'bad'
    elif drc_errors:
        verdict, verdict_class = '内部几何/连通性检查未通过，不能进入制造输出', 'bad'
    elif manufacturing_ready:
        verdict, verdict_class = '当前输入已通过软件制造门控，可进入封装厂完整签核', 'good'
    else:
        verdict, verdict_class = '几何连通性完成，但尚不具备制造签核条件', 'warn'

    facts = [f'{routed}/{total} 条分支已布通，{net_routed}/{net_total} 个网络完整。',
             f'软件独立 DRC：{drc_errors} 个错误。',
             f'已保存逐分支坐标、长度、转弯数与布线宽度，可追溯复核。']
    gaps = []
    if not rules_confirmed:
        gaps.append('工艺规则未确认；当前线宽和间距只能作为预览参数。')
    if pending:
        gaps.append(f'{len(pending)} 个带加粗标记的网络尚未设置加粗线宽：{esc("、".join(map(str, pending[:12])))}。')
    if not boundary_explicit:
        gaps.append('未设置封装厂确认的明确布线边界；当前边界由端点范围和余量自动生成。')
    if intent['type_conflicts']:
        gaps.append(f'{len(intent["type_conflicts"])} 个网络存在上传 Type 冲突，需要人工核对。')
    gaps.append('未提供电流、允许压降、阻抗、边沿、串扰、等长或 EM/IR 约束，不能完成电气签核。')

    lengths = [row['_length'] for row in rows]
    detours = [row['_detour'] for row in rows]
    bends = [row['_bends'] for row in rows]
    p50_len, p90_len, p95_len = (percentile(lengths, p) for p in (.5, .9, .95))
    p50_detour, p95_detour = (percentile(detours, p) for p in (.5, .95))
    detour15 = sum(value > 1.5 for value in detours)
    detour2 = sum(value > 2 for value in detours)
    bends15 = sum(value >= 15 for value in bends)

    groups = defaultdict(list)
    for row in rows:
        groups[row.get('net', '')].append(row)
    networks = sorted(({'net': net, 'branches': len(items),
                        'total': sum(item['_length'] for item in items),
                        'maximum': max(item['_length'] for item in items),
                        'bends': sum(item['_bends'] for item in items),
                        'detour': max(item['_detour'] for item in items)}
                       for net, items in groups.items()), key=lambda item: item['total'], reverse=True)
    net_rows = ''.join(f'<tr><td><i class="dot" style="background:{color_for(roles.get(item["net"], "other"))}"></i>{esc(item["net"])}</td><td>{item["branches"]}</td><td>{item["total"]:.1f}</td><td>{item["maximum"]:.1f}</td><td>{item["bends"]}</td><td>{item["detour"]:.2f}x</td></tr>' for item in networks[:15])
    risk_rows = ''.join(f'<tr><td>{esc(row.get("net"))}</td><td>{esc(row.get("bump"))} → {esc(row.get("pad"))}</td><td>{row["_length"]:.1f}</td><td>{row["_detour"]:.2f}x</td><td>{row["_bends"]}</td></tr>' for row in risk)
    role_counts = Counter(roles.values())
    role_badges = ''.join(f'<span class="badge"><i class="dot" style="background:{color_for(role)}"></i>{esc(CATEGORIES.get(role, (role,))[0])} {count}</span>' for role, count in sorted(role_counts.items()))
    type_conflicts = ''.join(f'<li><b>{esc(item["net"])}</b>：{esc(" / ".join(item["types"]))}</li>' for item in intent['type_conflicts'])
    advice = agent.get('advice', {}) if isinstance(agent.get('advice'), dict) else {}
    advice_text = str(advice.get('text', '')).strip()
    advice_mode = '模型 AI 分析' if advice.get('mode') == 'model' else '本地自动化工程分析'
    history = agent.get('history', []) if isinstance(agent.get('history'), list) else []
    candidate_rows = []
    for item in history:
        objective = item.get('objective', {}) if isinstance(item.get('objective'), dict) else {}
        quality = objective.get('route_quality', {}) if isinstance(objective.get('route_quality'), dict) else {}
        candidate_rows.append(
            f'<tr><td>{esc(item.get("pass"))}{" · 采用" if item.get("selected") else ""}</td>'
            f'<td>{esc(item.get("strategy", "full"))}</td><td>{esc(item.get("drc", {}).get("errors", "—"))}</td>'
            f'<td>{esc(item.get("stats", {}).get("routed", "—"))}/{esc(item.get("stats", {}).get("total", "—"))}</td>'
            f'<td>{float(quality.get("p95_detour_ratio", 0)):.2f}x</td>'
            f'<td>{int(quality.get("branches_over_2x", 0))}</td>'
            f'<td>{float(item.get("stats", {}).get("total_length", 0)):,.1f}</td>'
            f'<td>{int(item.get("stats", {}).get("bends", 0))}</td></tr>')
    candidate_table = ''.join(candidate_rows) or '<tr><td colspan="8">本次结果没有多候选优化记录。</td></tr>'
    risk_notes = []
    for row in risk[:5]:
        role = roles.get(row.get('net'), 'other')
        risk_notes.append(f'<b>{esc(row.get("net"))}</b>（{esc(row.get("bump"))} → {esc(row.get("pad"))}）：{row["_length"]:.1f} {esc(rules.get("unit", "µm"))}，{row["_bends"]} 次转弯，绕行比 {row["_detour"]:.2f}x；按名称推测为{esc(CATEGORIES.get(role, CATEGORIES["other"])[0])}候选，需结合真实功能复核。')

    full_svg = make_svg(result, roles)
    risk_svg = make_svg(result, roles, top_keys, zoom)
    unit = 'mm' if rules.get('unit') == 'mm' else 'µm'
    generated_gds = result.get('manufacturing', {}).get('format') == 'GDSII'
    generated_label = '已生成' if generated_gds else '未生成（门控阻止）'
    boundary = rules.get('boundary') or result.get('boundary') or []
    blocker_rows = ''.join(
        f'<li>{esc(BLOCKER_LABELS.get(str(item), item))}</li>'
        for item in drc.get('manufacturing_blockers', [])
    ) or '<li>无软件制造门控阻断项。</li>'
    conclusion = f'{verdict} 当前结果适合用于几何走线评审与风险定位；' + ('可提交封装厂继续进行完整 DRC/制造审核。' if manufacturing_ready else '在工艺、电气约束补齐前不能作为制造或电气签核。')

    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>RDL 布线专业评审报告</title>
<style>
@page{{size:A4;margin:13mm 13mm 15mm}}*{{box-sizing:border-box}}body{{margin:0;background:#edf2f7;color:#172536;font:10.5pt/1.55 "Microsoft YaHei","Noto Sans SC",Arial,sans-serif}}main{{max-width:1100px;margin:auto;background:#fff;padding:34px 42px 48px;box-shadow:0 4px 28px #17253618}}.cover{{margin:-34px -42px 26px;padding:40px 42px 32px;color:#fff;background:linear-gradient(135deg,#0d1b2a,#17435f 62%,#087f8c);position:relative;overflow:hidden}}.cover:after{{content:"RDL";position:absolute;right:20px;bottom:-52px;font-size:170px;font-weight:800;color:#ffffff12}}h1{{font-size:29px;margin:0 0 8px}}h2{{font-size:17px;color:#0d496a;border-bottom:2px solid #d9e5ee;padding-bottom:5px;margin:28px 0 12px}}h3{{font-size:12.5px;color:#174f70;margin:16px 0 7px}}.sub{{color:#d9eff8;max-width:760px}}.tag{{display:inline-block;margin:12px 7px 0 0;padding:3px 10px;border:1px solid #8ed8e4;border-radius:999px;color:#e5fbff;font-size:9.5px}}.status{{border:1px solid #e3b85f;border-left:6px solid #d99519;background:#fff8e8;border-radius:8px;padding:13px 15px}}.status.good{{background:#edf9f2;border-color:#92c9a8}}.status.bad{{background:#fff0ef;border-color:#e39a94}}.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0}}.metric{{border:1px solid #dbe6ef;background:#f6f9fc;border-radius:8px;padding:10px 12px}}.metric small{{display:block;color:#60778b}}.metric b{{display:block;font-size:18px;color:#123c59;margin:2px 0}}.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:15px;align-items:start}}.box{{border:1px solid #d8e4ed;background:#f6f9fc;border-radius:8px;padding:11px 13px}}.box.warn{{background:#fff8ed;border-color:#efd19a}}.figure{{background:#0b1220;border:1px solid #2c4057;border-radius:9px;padding:8px}}.figure svg{{display:block;width:100%;height:auto;max-height:470px}}.caption{{font-size:8.7px;color:#61778a;margin-top:5px}}table{{width:100%;border-collapse:collapse;font-size:9.2px}}th{{text-align:left;background:#123c59;color:#fff;padding:6px 7px}}td{{padding:6px 7px;border-bottom:1px solid #e1e9f0}}tr:nth-child(even) td{{background:#f7fafc}}.dot{{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px}}.badge{{display:inline-flex;align-items:center;border:1px solid #d7e2eb;border-radius:999px;padding:3px 8px;margin:3px;font-size:9px}}ul,ol{{margin:6px 0 4px 20px;padding:0}}li{{margin:4px 0}}.small{{font-size:9px;color:#63798a}}.ai{{white-space:pre-wrap}}.pagebreak{{break-before:page}}footer{{margin-top:28px;padding-top:9px;border-top:1px solid #dbe5ec;display:flex;justify-content:space-between;color:#718393;font-size:8px}}@media(max-width:760px){{main{{padding:20px}}.cover{{margin:-20px -20px 20px;padding:28px 20px}}.metrics,.grid2{{grid-template-columns:1fr}}}}@media print{{body{{background:#fff}}main{{box-shadow:none;max-width:none;margin:0;padding:0}}.cover{{margin:0 0 24px;padding:32px 0 26px}}.grid2,.box,.figure,table{{break-inside:avoid}}}}
@media print{{.metrics{{grid-template-columns:repeat(4,1fr)}}.grid2{{grid-template-columns:1fr 1fr}}h2,h3{{break-after:avoid-page;page-break-after:avoid}}thead{{display:table-header-group}}tr{{break-inside:avoid;page-break-inside:avoid}}}}</style></head><body><main>
<section class="cover"><div class="tag">RDL ROUTING REVIEW · ENGINEERING ANALYSIS</div><h1>RDL 布线专业评审报告</h1><div class="sub">根据本次端点数据、逐分支几何、内部 DRC、设计意图线索和 AI/本地分析动态生成。事实、名称推测与尚未确认项分别标识。</div><div class="tag">{routed}/{total} 分支</div><div class="tag">{net_routed}/{net_total} 网络</div><div class="tag">单位：{esc(unit)}</div></section>
<div class="status {verdict_class}"><b>总体结论：{esc(conclusion)}</b></div>
<h2>1. 评审摘要</h2><div class="metrics"><div class="metric"><small>布通率</small><b>{routed}/{total}</b><small>树分支</small></div><div class="metric"><small>完整网络</small><b>{net_routed}/{net_total}</b><small>匹配网络</small></div><div class="metric"><small>独立 DRC</small><b>{drc_errors} errors</b><small>几何 / 连通性</small></div><div class="metric"><small>总布线长度</small><b>{float(stats.get('total_length',0)):,.1f}</b><small>{esc(unit)} · {int(stats.get('bends',0))} 次转弯</small></div></div>
<div class="grid2"><div class="box"><b>已验证事实</b><ul>{_list(map(esc, facts))}</ul></div><div class="box warn"><b>制造/电气签核缺口</b><ul>{_list(gaps)}</ul></div></div>
<h2>2. 全局布线图</h2><div class="figure">{full_svg}</div><div class="caption">图 1. 全局路径。颜色依据上传 Type 与网络名称线索分类，仅用于审查导航，不等同于已确认的电气功能或工艺层。</div>
<h2>3. 路径质量与绕行分析</h2><div class="grid2"><div class="box"><b>分布指标</b><ul><li>中位 / P90 / P95 线长：{p50_len:.1f} / {p90_len:.1f} / {p95_len:.1f} {esc(unit)}</li><li>中位 / P95 绕行比：{p50_detour:.2f}x / {p95_detour:.2f}x</li><li>绕行比 &gt;1.5x：{detour15}/{len(rows)}；&gt;2.0x：{detour2}/{len(rows)}</li><li>转弯数 ≥15：{bends15}/{len(rows)}</li></ul></div><div class="box warn"><b>指标解释</b><p>绕行比将实际路径与端点间无障碍 45°/90°几何下界比较，用于定位拥塞和蛇形绕行。它不是阻抗、压降、时序或可靠性指标。</p></div></div>
<h3>候选方案比较与自动选优</h3><table><thead><tr><th>轮次</th><th>策略</th><th>DRC</th><th>布通分支</th><th>P95 绕行</th><th>&gt;2x</th><th>总长 ({esc(unit)})</th><th>转弯</th></tr></thead><tbody>{candidate_table}</tbody></table><p class="small">只有满足硬 DRC 与连通性门槛的候选才按极端绕行、P95/最大绕行、总长和转弯继续比较；“采用”表示最终输出方案。</p>
<h3>网络级长度与复杂度 Top 15</h3><table><thead><tr><th>网络</th><th>分支</th><th>总长 ({esc(unit)})</th><th>最长分支</th><th>转弯</th><th>最大绕行</th></tr></thead><tbody>{net_rows}</tbody></table>
<h2 class="pagebreak">4. 异常路径高亮</h2><div class="figure">{risk_svg}</div><div class="caption">图 2. 按绕行比、长度和转弯数排序的前三条路径高亮；用于人工审查定位，不表示 DRC 错误。</div><table><thead><tr><th>网络</th><th>端点</th><th>长度 ({esc(unit)})</th><th>绕行</th><th>转弯</th></tr></thead><tbody>{risk_rows}</tbody></table><div class="box warn"><b>工程复核建议</b><ul>{_list(risk_notes, '没有可分析的已布通路径。')}</ul></div>
<h2>5. 从上传表格识别的设计意图</h2><p>{role_badges or '没有可分类的网络。'}</p><div class="grid2"><div class="box"><b>识别方法</b><p>优先采用上传表格中的 Type 与加粗标记；缺失时才按网络名称推测。网络名称推测不会自动成为线宽、电流或时序约束。</p></div><div class="box {'warn' if intent['type_conflicts'] else ''}"><b>数据冲突</b><ul>{type_conflicts or '<li>未发现同一网络的显式 Type 冲突。</li>'}</ul></div></div>
<h2>6. AI / 自动化工程分析</h2><div class="box ai"><b>{esc(advice_mode)}</b><p>{esc(advice_text) if advice_text else '本次结果未附带可用的模型文本；报告仍已完成几何、连通性与制造门控分析。'}</p></div>
<h2>7. 制造前检查</h2><table><thead><tr><th>检查项</th><th>当前状态</th><th>结论</th></tr></thead><tbody><tr><td>分支 / 网络连通</td><td>{routed}/{total}；{net_routed}/{net_total}</td><td>{'通过' if routed == total and net_routed == net_total else '未通过'}</td></tr><tr><td>内部 DRC</td><td>{drc_errors} errors</td><td>{'通过当前检查器' if not drc_errors else '必须修复'}</td></tr><tr><td>线宽 / 间距</td><td>{esc(rules.get('width'))} / {esc(rules.get('spacing'))} {esc(unit)}</td><td>{'已由用户确认' if rules_confirmed else '仅为预览输入'}</td></tr><tr><td>加粗网络</td><td>{len(pending)} 个待设置</td><td>{'已关闭' if not pending else '必须指定线宽并重跑'}</td></tr><tr><td>布线边界</td><td>{esc(rules.get('boundary_source','unknown'))} · {esc(boundary)}</td><td>{'明确边界' if boundary_explicit else '自动边界，仅供预览'}</td></tr><tr><td>GDS</td><td>{generated_label}</td><td>{'仍需封装厂完整审核' if generated_gds else '门控行为符合预期'}</td></tr></tbody></table>
<div class="box warn"><b>软件制造门控说明</b><ul>{blocker_rows}</ul></div>
<h2>8. 建议优先级</h2><ol><li><b>P0：</b>关闭未布通、内部 DRC、Type 冲突、工艺规则、加粗线宽和明确边界等硬门槛。</li><li><b>P1：</b>人工复核高绕行、高转弯和长分支，优先检查电源/地、稳压控制、时钟和敏感接收候选网络。</li><li><b>P2：</b>补充电流、压降、频率/边沿、目标阻抗、串扰、差分/等长及 EM/IR 约束，再进行电气分析。</li><li><b>P3：</b>用封装厂规则 deck 执行完整 DRC、LVS（如适用）、SI/PI 与制造审核后再签核。</li></ol>
<footer><span>RDL Studio · Professional Routing Review</span><span>软件内部评审，不替代封装厂签核</span></footer></main></body></html>'''


def find_browser():
    configured = os.environ.get('RDL_PDF_BROWSER')
    candidates = [configured] if configured else []
    candidates += [shutil.which('msedge'), shutil.which('chrome'), shutil.which('chromium'),
                   r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                   r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
                   r'C:\Program Files\Google\Chrome\Application\chrome.exe',
                   r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe']
    return next((Path(path) for path in candidates if path and Path(path).is_file()), None)


def render_pdf(html_path, pdf_path, timeout=90):
    browser = find_browser()
    if not browser:
        raise RuntimeError('未找到 Microsoft Edge、Chrome 或 Chromium，无法自动生成 PDF。')
    html_path, pdf_path = Path(html_path).resolve(), Path(pdf_path).resolve()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='rdl-report-') as profile:
        command = [str(browser), '--headless=new', '--disable-gpu', '--disable-extensions',
                   '--no-pdf-header-footer', f'--user-data-dir={profile}',
                   f'--print-to-pdf={pdf_path}', html_path.as_uri()]
        completed = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding='utf-8', errors='replace', timeout=timeout, check=False)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or '').strip()[-600:]
        raise RuntimeError(f'浏览器 PDF 输出失败（退出码 {completed.returncode}）：{detail}')
    if not pdf_path.is_file() or pdf_path.stat().st_size < 1000:
        raise RuntimeError('浏览器未生成有效的 PDF 文件。')
    with pdf_path.open('rb') as stream:
        if stream.read(5) != b'%PDF-':
            raise RuntimeError('生成文件不是有效的 PDF。')
    return pdf_path
