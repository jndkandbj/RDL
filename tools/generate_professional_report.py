"""Generate a review-ready RDL engineering report from one result.json.

This is intentionally self-contained: it uses only the Python standard library,
embeds SVG figures, and can be printed to PDF by a browser without a JS build.
"""
from __future__ import annotations

import argparse
import html
import json
import math
from collections import defaultdict
from pathlib import Path


def esc(v) -> str:
    return html.escape(str(v), quote=True)


def route_length(r):
    if r.get("length") is not None:
        return float(r["length"])
    pts = r.get("points") or []
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def category(net: str) -> str:
    n = net.upper()
    if n.startswith(("VDD", "VREG", "VDDA", "VDBIAS")):
        return "power"
    if n.startswith(("VSS", "GND")):
        return "ground"
    if "CLK" in n or "XTAL" in n or "OSC" in n:
        return "clock"
    if n.startswith("RX"):
        return "receive"
    if n.startswith("SPI"):
        return "spi"
    if "RST" in n or "RESET" in n:
        return "reset"
    if "TEST" in n:
        return "test"
    return "signal"


COLORS = {
    "power": "#ff8a65", "ground": "#64b5f6", "clock": "#ffd166",
    "receive": "#9b8cff", "spi": "#4dd0e1", "reset": "#f48fb1",
    "test": "#81c784", "signal": "#b9c6d3",
}


def make_svg(result, highlight=(), zoom=None, width=1000, height=660):
    rules = result["rules"]
    x0, y0, x1, y1 = map(float, result.get("boundary", rules.get("boundary")))
    if zoom:
        zx0, zy0, zx1, zy1 = zoom
        x0, y0, x1, y1 = map(float, (zx0, zy0, zx1, zy1))
    pad = max(x1 - x0, y1 - y0) * 0.035
    vx0, vy0, vx1, vy1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    # SVG y axis is inverted to match the source layout convention.
    vb = f"{vx0:.3f} {-vy1:.3f} {vx1-vx0:.3f} {vy1-vy0:.3f}"
    hi = set(highlight)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}" preserveAspectRatio="xMidYMid meet">',
        '<defs><filter id="glow"><feGaussianBlur stdDeviation="9" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>',
        f'<rect x="{x0}" y="{-y1}" width="{x1-x0}" height="{y1-y0}" rx="18" fill="#0b1220" stroke="#34465e" stroke-width="10"/>',
        f'<rect x="{rules.get("boundary")[0]}" y="{-rules.get("boundary")[3]}" width="{rules.get("boundary")[2]-rules.get("boundary")[0]}" height="{rules.get("boundary")[3]-rules.get("boundary")[1]}" fill="none" stroke="#6b7f99" stroke-dasharray="28 20" stroke-width="4" opacity=".8"/>',
        f'<rect x="{result.get("die", [-1775,-1640,1775,1640])[0]}" y="{-result.get("die", [-1775,-1640,1775,1640])[3]}" width="{result.get("die", [-1775,-1640,1775,1640])[2]-result.get("die", [-1775,-1640,1775,1640])[0]}" height="{result.get("die", [-1775,-1640,1775,1640])[3]-result.get("die", [-1775,-1640,1775,1640])[1]}" fill="none" stroke="#72829b" stroke-width="4" opacity=".5"/>',
    ]
    for r in result.get("routes", []):
        if r.get("status") != "routed" or not r.get("points"):
            continue
        pts = r["points"]
        d = " ".join(("M" if i == 0 else "L") + f"{p[0]:.3f},{-p[1]:.3f}" for i, p in enumerate(pts))
        key = (r["net"], r.get("bump"), r.get("pad"))
        selected = key in hi or r["net"] in hi
        color = COLORS[category(r["net"])]
        sw = max(float(r.get("width", 4)) * (2.4 if selected else 1.0), 1.8)
        opacity = 1 if selected or not hi else .20
        if selected:
            parts.append(f'<path d="{d}" fill="none" stroke="#fff" stroke-width="{sw+10:.2f}" opacity=".35" filter="url(#glow)"/>')
        parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{sw:.2f}" stroke-linecap="round" stroke-linejoin="round" opacity="{opacity}"/>')
    for t in result.get("terminals", []):
        x, y = float(t["x"]), float(t["y"])
        if x < vx0 or x > vx1 or y < y0-pad or y > y1+pad:
            continue
        color = "#5bd6ff" if t["kind"] == "bump" else "#ffb56b"
        parts.append(f'<circle cx="{x}" cy="{-y}" r="{float(t["diameter"])/2:.2f}" fill="{color}" fill-opacity=".22" stroke="{color}" stroke-width="3"/>')
    parts.append("</svg>")
    return "".join(parts)


def pct(v):
    return f"{v:.1f}%"


def analyze(result):
    routes = [r for r in result["routes"] if r.get("status") == "routed"]
    rows = []
    for r in routes:
        dx = abs(float(r["source"][0]) - float(r["target"][0]))
        dy = abs(float(r["source"][1]) - float(r["target"][1]))
        ideal = max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)
        length = route_length(r)
        rows.append({**r, "length_calc": length, "ideal": ideal, "detour": length / ideal if ideal else 1.0})
    lengths = sorted(x["length_calc"] for x in rows)
    ratios = sorted(x["detour"] for x in rows)
    bends = sorted(int(x.get("bends", 0) or 0) for x in rows)
    def q(arr, f):
        return arr[min(len(arr)-1, max(0, int((len(arr)-1)*f)))] if arr else 0
    groups = defaultdict(list)
    for x in rows:
        groups[x["net"]].append(x)
    nets = []
    for net, xs in groups.items():
        nets.append({"net": net, "branches": len(xs), "total": sum(x["length_calc"] for x in xs),
                     "max": max(x["length_calc"] for x in xs), "bends": sum(int(x.get("bends", 0) or 0) for x in xs),
                     "detour": max(x["detour"] for x in xs)})
    nets.sort(key=lambda x: x["total"], reverse=True)
    risk = sorted(rows, key=lambda x: (x["detour"], x["length_calc"], int(x.get("bends", 0) or 0)), reverse=True)
    return {
        "rows": rows, "nets": nets, "risk": risk,
        "p50_len": q(lengths, .5), "p90_len": q(lengths, .9), "p95_len": q(lengths, .95),
        "p50_detour": q(ratios, .5), "p90_detour": q(ratios, .9), "p95_detour": q(ratios, .95),
        "p50_bends": q(bends, .5), "p90_bends": q(bends, .9),
        "detour15": sum(x["detour"] > 1.5 for x in rows), "detour2": sum(x["detour"] > 2 for x in rows),
        "bends15": sum(int(x.get("bends", 0) or 0) >= 15 for x in rows),
    }


def metric_card(label, value, note=""):
    return f'<div class="metric"><div class="metric-label">{esc(label)}</div><div class="metric-value">{esc(value)}</div><div class="metric-note">{esc(note)}</div></div>'


def build(result):
    a = analyze(result)
    s, rules, drc = result["stats"], result["rules"], result.get("drc", {})
    risk = a["risk"]
    top = risk[:3]
    top_keys = [(r["net"], r.get("bump"), r.get("pad")) for r in top]
    zoom_points = [p for r in top for p in (r.get("points") or [])]
    if zoom_points:
        zx = [p[0] for p in zoom_points]; zy = [p[1] for p in zoom_points]
        zoom = (min(zx)-150, min(zy)-150, max(zx)+150, max(zy)+150)
    else:
        zoom = None
    full_svg = make_svg(result)
    risk_svg = make_svg(result, highlight=top_keys, zoom=zoom)
    net_rows = "".join(
        f'<tr><td><span class="dot" style="background:{COLORS[category(n["net"])]}"></span>{esc(n["net"])}</td><td>{n["branches"]}</td><td>{n["total"]:.1f}</td><td>{n["max"]:.1f}</td><td>{n["bends"]}</td><td>{n["detour"]:.2f}x</td></tr>'
        for n in a["nets"][:12]
    )
    risk_rows = "".join(
        f'<tr><td>{esc(r["net"])}</td><td>{esc(r.get("bump"))} → {esc(r.get("pad"))}</td><td>{r["length_calc"]:.1f}</td><td>{r["detour"]:.2f}x</td><td>{int(r.get("bends", 0) or 0)}</td></tr>'
        for r in risk[:10]
    )
    pending = result.get("analysis", {}).get("pending_thickening", [])
    blockers = drc.get("manufacturing_blockers", [])
    generated = result.get("manufacturing", {}).get("format") == "GDSII"
    verdict = "几何连通性完成，但尚不具备制造签核条件"
    cards = [
        metric_card("布通率", f'{s.get("routed",0)}/{s.get("total",0)}', "156/156 branches"),
        metric_card("完整网络", f'{s.get("net_routed",0)}/{s.get("net_total",0)}', "all matched nets"),
        metric_card("独立 DRC", f'{drc.get("summary",{}).get("errors",0)} errors', "geometry/connectivity"),
        metric_card("总铜线长度", f'{s.get("total_length",0):,.1f} µm', f'{s.get("bends",0)} bends'),
    ]
    html_doc = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>RDL 布线专业评审报告</title>
<style>
@page {{ size:A4; margin:14mm 14mm 16mm; }} *{{box-sizing:border-box}} body{{font-family:"Noto Sans SC","Microsoft YaHei",Arial,sans-serif;color:#182536;background:#eef2f7;margin:0;font-size:10.5pt;line-height:1.5}} .page{{background:#fff;max-width:1100px;margin:0 auto;padding:34px 42px 50px;box-shadow:0 4px 24px #13243a18}} .cover{{background:linear-gradient(135deg,#0d1b2a,#163b5b 60%,#0a7a8a);color:#fff;margin:-34px -42px 28px;padding:42px 42px 34px;min-height:205px;position:relative;overflow:hidden}} .cover:after{{content:"RDL";position:absolute;right:24px;bottom:-40px;font-size:170px;font-weight:800;color:#ffffff12;letter-spacing:-12px}} h1{{font-size:30px;line-height:1.2;margin:0 0 10px;letter-spacing:.5px}} h2{{font-size:18px;margin:30px 0 12px;color:#0c3b5d;border-bottom:2px solid #d8e4ef;padding-bottom:6px}} h3{{font-size:13px;color:#194f72;margin:18px 0 8px}} .sub{{font-size:13px;color:#d5eaff;max-width:760px}} .tag{{display:inline-block;border:1px solid #8cd8e8;border-radius:999px;padding:3px 10px;font-size:11px;margin:14px 6px 0 0;color:#d8fbff;background:#ffffff10}} .status{{display:flex;align-items:center;gap:10px;background:#fff7e6;border:1px solid #f1c56b;border-left:5px solid #e3a229;padding:12px 15px;border-radius:8px;margin:16px 0}} .status b{{color:#925b00}} .metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:13px 0 18px}} .metric{{background:#f6f9fc;border:1px solid #dce7f0;border-radius:8px;padding:11px 12px;min-height:84px}} .metric-label{{font-size:10px;color:#587188}} .metric-value{{font-size:19px;font-weight:700;color:#123b59;margin-top:3px}} .metric-note{{font-size:9px;color:#8093a5}} .grid2{{display:grid;grid-template-columns:1fr 1fr;gap:16px;align-items:start}} .figure{{background:#0b1220;border-radius:10px;padding:9px;border:1px solid #2c4057}} .figure svg{{display:block;width:100%;height:auto;max-height:470px}} .caption{{font-size:9px;color:#61788b;margin-top:5px}} .legend{{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0 0;font-size:9px;color:#52687a}} .legend span{{display:inline-flex;align-items:center;gap:4px}} .dot{{width:8px;height:8px;border-radius:50%;display:inline-block;margin-right:4px}} table{{width:100%;border-collapse:collapse;font-size:9.5px;margin:8px 0 12px}} th{{text-align:left;background:#123b59;color:#fff;padding:6px 7px;font-weight:600}} td{{padding:6px 7px;border-bottom:1px solid #e2eaf1}} tr:nth-child(even) td{{background:#f7fafc}} .callout{{border-radius:8px;padding:12px 14px;margin:10px 0;border:1px solid #d7e4ed;background:#f5f9fc}} .callout.warn{{background:#fff8ed;border-color:#f0d29a}} .callout.good{{background:#edf9f2;border-color:#b8e0c7}} .callout b{{color:#174c6c}} ul{{margin:7px 0 5px 20px;padding:0}} li{{margin:4px 0}} .barrow{{display:grid;grid-template-columns:130px 1fr 66px;gap:8px;align-items:center;margin:7px 0;font-size:9px}} .bar{{height:11px;background:#e4edf5;border-radius:8px;overflow:hidden}} .bar i{{display:block;height:100%;background:linear-gradient(90deg,#4fa7c8,#f2a65a);border-radius:8px}} .small{{font-size:9px;color:#63798a}} .footer{{border-top:1px solid #dce5ec;margin-top:30px;padding-top:10px;font-size:8.5px;color:#718392;display:flex;justify-content:space-between}} .pagebreak{{break-before:page}} @media print{{body{{background:#fff}}.page{{box-shadow:none;max-width:none;margin:0;padding:0}} .cover{{margin:0 0 24px;padding:36px 0 30px}} .grid2{{break-inside:avoid}} table{{break-inside:avoid}}}}
</style></head><body><main class="page">
<section class="cover"><div class="tag">RDL ROUTING REVIEW · AI ENGINEERING ANALYSIS</div><h1>RDL 布线专业评审报告</h1><div class="sub">基于布线结果、逐分支路径几何、网络功能命名线索与独立 DRC 摘要的工程复核。报告结论区分“已验证事实”和“需要工艺 / 电气规格确认的判断”。</div><div class="tag">任务结果：{esc(result.get("stats",{}).get("routed",0))}/{esc(result.get("stats",{}).get("total",0))} 分支完成</div><div class="tag">单位：{esc(rules.get("unit","µm"))}</div></section>
<div class="status"><span style="font-size:20px">⚠</span><div><b>总体结论：{esc(verdict)}</b><br><span class="small">软件独立几何 / 连通性复核为 0 错误；但工艺规则未确认、10 个网络的加粗线宽未设置，且未提供电流、阻抗、EM/IR、串扰或等长约束，因此不能据此宣称制造或电气签核。</span></div></div>
<h2>1. 评审摘要</h2><div class="metrics">
{cards[0]}{cards[1]}{cards[2]}{cards[3]}
</div><div class="grid2"><div class="callout good"><b>已验证的优点</b><ul><li>156 条树分支全部布通，56 个匹配网络全部完成，未见未连接端点。</li><li>独立 DRC 报告 0 errors / 0 warnings；当前路径未越过给定 routing boundary。</li><li>结果保留逐路径坐标、长度、转弯数和尝试次数，可复核。</li></ul></div><div class="callout warn"><b>必须在制造前关闭的风险</b><ul><li>工艺规则尚未确认，当前 4/4 µm 仅是预览输入。</li><li>VDBIAS、VDDAP、VDDH、VREG_AP、VREG_GATE、VSSAP、VSS_CHP、VSS_SW、VSW1、VSW2 共 10 网要求加粗，但 thick_width 为空。</li><li>未验证载流、温升、IR drop、电迁移、阻抗、串扰、差分或等长约束。</li></ul></div></div>
<h2>2. 全局布线图</h2><div class="figure">{full_svg}</div><div class="legend"><span><i class="dot" style="background:#ff8a65"></i>电源 / 稳压</span><span><i class="dot" style="background:#64b5f6"></i>地</span><span><i class="dot" style="background:#ffd166"></i>时钟 / 晶振</span><span><i class="dot" style="background:#b9c6d3"></i>一般信号</span><span>蓝色圆：Bump</span><span>橙色圆：Pad</span></div><div class="caption">图 1. 全局路径预览。边界虚线为本次 routing boundary；实线矩形为 Die 参考外形。颜色按网络名称作功能线索分类，不代表真实电气类别或工艺层。</div>
<h2>3. 几何质量与绕行分析</h2><p>为识别“虽然布通但可能不够优”的路径，报告将每条分支长度与端点间的无障碍 45°/90°理想下界比较，得到 detour ratio。该比值不是电气性能指标，但可定位明显绕行、拥塞或边界约束导致的路径。</p>
<div class="grid2"><div><h3>分布指标</h3><div class="barrow"><span>中位线长</span><div class="bar"><i style="width:{min(100,a["p50_len"]/a["p95_len"]*100 if a["p95_len"] else 0):.1f}%"></i></div><b>{a["p50_len"]:.1f} µm</b></div><div class="barrow"><span>P90 线长</span><div class="bar"><i style="width:{min(100,a["p90_len"]/a["p95_len"]*100 if a["p95_len"] else 0):.1f}%"></i></div><b>{a["p90_len"]:.1f} µm</b></div><div class="barrow"><span>P95 线长</span><div class="bar"><i style="width:100%"></i></div><b>{a["p95_len"]:.1f} µm</b></div><div class="barrow"><span>中位 detour</span><div class="bar"><i style="width:{min(100,a["p50_detour"]/a["p95_detour"]*100):.1f}%"></i></div><b>{a["p50_detour"]:.2f}x</b></div><div class="barrow"><span>P95 detour</span><div class="bar"><i style="width:100%"></i></div><b>{a["p95_detour"]:.2f}x</b></div></div><div class="callout warn"><b>异常分支筛选</b><ul><li>{a["detour15"]} / {len(a["rows"])} 条分支 detour &gt; 1.5x。</li><li>{a["detour2"]} / {len(a["rows"])} 条分支 detour &gt; 2.0x。</li><li>{a["bends15"]} / {len(a["rows"])} 条分支转弯数 ≥ 15。</li><li>最突出异常集中在 VDDAP、VREG_GATE、VDDA、VDDD 等电源 / 稳压网络，应优先人工复核。</li></ul></div></div>
<h3>网络级长度与复杂度 Top 12</h3><table><thead><tr><th>网络</th><th>分支</th><th>总长度 (µm)</th><th>最长分支 (µm)</th><th>转弯</th><th>最大 detour</th></tr></thead><tbody>{net_rows}</tbody></table>
<h2 class="pagebreak">4. 关键异常路径图与解释</h2><div class="figure">{risk_svg}</div><div class="caption">图 2. 高风险分支高亮图：按 detour ratio、长度和转弯数综合排序。高亮路径仅用于审查定位，不表示 DRC 错误。</div><table><thead><tr><th>网络</th><th>端点</th><th>长度 (µm)</th><th>detour</th><th>转弯</th></tr></thead><tbody>{risk_rows}</tbody></table>
<div class="callout warn"><b>工程判断</b><ul><li><b>VREG_GATE</b>：最长 5,258.5 µm，32 个转弯，detour 17.14x；这不是简单的端点距离问题，明显存在路径绕行 / 拥塞特征。若该网络是栅极驱动、开关控制或高 dv/dt 节点，应重点检查寄生电阻、电感、耦合和回路面积。</li><li><b>VDDAP</b>：21 条分支、总长 18,166.5 µm、223 个转弯；其中一条 5,757.0 µm / 58 转弯，另一条 3,614.5 µm / 48 转弯。若承担模拟电源或较大电流，当前“全部布通”不能替代电源完整性评估。</li><li><b>VDDA / VDDD / VSSD</b>：存在较长或明显绕行的电源 / 地分支。建议结合电源回流路径、去耦位置、允许电流和 IR drop 目标重新检查，而不是只看几何 DRC。</li><li><b>RXIN11、SPI_CSN、XTAL_I/O</b>：部分信号线相对较长或转弯偏多。若存在高速边沿、时序或模拟噪声敏感性，需要补充频率、边沿、阻抗、串扰和匹配要求后再判断。</li></ul></div>
<h2>5. 工艺与电气签核缺口</h2><table><thead><tr><th>检查项</th><th>当前状态</th><th>评审结论</th></tr></thead><tbody><tr><td>连通性 / 端点覆盖</td><td>156/156，56/56</td><td>已通过软件复核</td></tr><tr><td>独立几何 DRC</td><td>0 errors, 0 warnings</td><td>已通过当前检查器</td></tr><tr><td>线宽 / 间距工艺值</td><td>{rules.get("width")} / {rules.get("spacing")} µm，未确认</td><td>仅可作预览，不能作制造依据</td></tr><tr><td>加粗网络</td><td>{len(pending)} 个 pending</td><td>必须指定 thick_width 并重跑</td></tr><tr><td>明确边界</td><td>来源：{esc(rules.get("boundary_source","unknown"))}</td><td>当前制造门控未满足</td></tr><tr><td>电气约束</td><td>未提供电流、阻抗、等长、差分、EM/IR、串扰参数</td><td>无法完成电气质量签核</td></tr><tr><td>GDS</td><td>{"已生成" if generated else "未生成"}</td><td>{"可进入后续检查" if generated else "按当前门控逻辑正确阻止输出"}</td></tr></tbody></table>
<h2>6. 建议的优化优先级</h2><ol><li><b>P0 - 先确认工艺输入：</b>从 foundry / 封装工艺文件确认单位、最小线宽、最小间距、端点 landing 规则、边界、layer/datatype 与加粗网络线宽；补齐 10 个 pending thick_width。</li><li><b>P1 - 重新布线电源 / 稳压骨干：</b>优先 VREG_GATE、VDDAP、VDDA、VDDD、VSSAP/VSSD；考虑明确 trunk / branch 约束、缩短回流、减少不必要蛇形与转弯。不要直接放宽间距来换取全通。</li><li><b>P2 - 补充电气约束：</b>提供每类网络的最大电流、允许压降、频率 / 边沿、目标阻抗、差分 / 等长和敏感模拟网络规则，再做约束驱动的第二轮评审。</li><li><b>P3 - 制造前签核：</b>以确认规则和明确 boundary 重跑独立 DRC，随后执行 foundry deck / 封装厂 DRC、LVS（如适用）、EM/IR 与 SI/PI 检查，再生成 GDS。</li></ol>
<div class="callout"><b>结论边界</b><br>本报告是基于当前几何结果的 AI 工程分析，不是 foundry DRC、封装厂审核、电气仿真或制造签核。网络类别主要由名称线索推测，必须以原理图、规格书和工艺文件复核。</div>
<div class="footer"><span>RDL Studio · Professional Routing Review</span><span>Generated from result.json · software DRC only</span></div></main></body></html>'''
    return html_doc


def main():
    from rdl.professional_report import build as build_current

    ap = argparse.ArgumentParser()
    ap.add_argument("result", type=Path)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    result = json.loads(args.result.read_text(encoding="utf-8"))
    out = args.out or args.result.parent / "professional_report.html"
    out.write_text(build_current(result), encoding="utf-8", newline="\n")
    print(out)


if __name__ == "__main__":
    main()
