"""Build draft software-copyright registration materials for RDL Studio."""
from pathlib import Path
from unicodedata import east_asian_width
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    Image,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "softcopyright"
VERSION = "V3.2"
TITLE = "RDL 智能布线与工程评审软件"
FONT = "SoftCopyrightCJK"
FONT_FILE = Path("C:/Windows/Fonts/msyh.ttc")
SCREENSHOTS = ROOT / "tmp" / "pdfs" / "softcopyright-screens"


def register_fonts():
    pdfmetrics.registerFont(TTFont(FONT, str(FONT_FILE), subfontIndex=0))


def make_styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "ManualTitle", parent=base["Title"], fontName=FONT, fontSize=26,
            leading=36, alignment=TA_CENTER, textColor=colors.HexColor("#192638"),
        ),
        "subtitle": ParagraphStyle(
            "ManualSubtitle", fontName=FONT, fontSize=13, leading=22,
            alignment=TA_CENTER, textColor=colors.HexColor("#536476"),
        ),
        "h1": ParagraphStyle(
            "ManualH1", fontName=FONT, fontSize=17, leading=25,
            spaceBefore=7, spaceAfter=10, keepWithNext=True,
            textColor=colors.HexColor("#173a50"),
        ),
        "h2": ParagraphStyle(
            "ManualH2", fontName=FONT, fontSize=12.5, leading=19,
            spaceBefore=7, spaceAfter=5, keepWithNext=True,
            textColor=colors.HexColor("#255a63"),
        ),
        "body": ParagraphStyle(
            "ManualBody", fontName=FONT, fontSize=10, leading=16,
            spaceAfter=6, textColor=colors.HexColor("#263342"),
        ),
        "small": ParagraphStyle(
            "ManualSmall", fontName=FONT, fontSize=8.5, leading=13,
            spaceAfter=4, textColor=colors.HexColor("#536476"),
        ),
        "caption": ParagraphStyle(
            "ManualCaption", fontName=FONT, fontSize=8.5, leading=13,
            alignment=TA_CENTER, spaceBefore=3, spaceAfter=7,
            textColor=colors.HexColor("#536476"),
        ),
        "cell": ParagraphStyle(
            "ManualCell", fontName=FONT, fontSize=8.5, leading=13,
            textColor=colors.HexColor("#263342"),
        ),
        "cell_head": ParagraphStyle(
            "ManualCellHead", fontName=FONT, fontSize=8.5, leading=13,
            textColor=colors.white,
        ),
    }


class NumberedCanvas:
    """Draw a compact fixed footer without inserting a blank cover header."""

    def __init__(self, canvas, document, label):
        self.canvas = canvas
        self.document = document
        self.label = label

    def __call__(self, canvas, document):
        canvas.saveState()
        width, _ = document.pagesize
        canvas.setStrokeColor(colors.HexColor("#D6DEE5"))
        canvas.setLineWidth(0.5)
        canvas.line(18 * mm, 15 * mm, width - 18 * mm, 15 * mm)
        canvas.setFont(FONT, 8)
        canvas.setFillColor(colors.HexColor("#657487"))
        canvas.drawString(18 * mm, 10 * mm, f"{TITLE} {VERSION}  {self.label}")
        canvas.drawRightString(width - 18 * mm, 10 * mm, str(document.page))
        canvas.restoreState()


def paragraph(text, styles, style="body"):
    return Paragraph(escape(text), styles[style])


def bullet(text, styles):
    return paragraph("• " + text, styles)


def table(rows, widths, styles):
    wrapped = []
    for row_index, row in enumerate(rows):
        cell_style = styles["cell_head"] if row_index == 0 else styles["cell"]
        wrapped.append([Paragraph(str(value), cell_style) for value in row])
    result = Table(wrapped, colWidths=widths, repeatRows=1, hAlign="LEFT")
    result.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#244A5C")),
        ("BACKGROUND", (0, 1), (-1, -1), colors.white),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F7")]),
        ("GRID", (0, 0), (-1, -1), 0.45, colors.HexColor("#CFD8DE")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return result


def image_and_caption(path, label, max_width=174 * mm, max_height=108 * mm):
    path = Path(path)
    image = Image(str(path), width=max_width, height=max_height, kind="proportional")
    image.hAlign = "CENTER"
    return [image, paragraph(label, make_styles(), "caption")]


def cover(styles):
    story = [Spacer(1, 27 * mm)]
    story.append(paragraph(TITLE, styles, "title"))
    story.append(Spacer(1, 5 * mm))
    story.append(paragraph("用户操作手册", styles, "subtitle"))
    story.append(Spacer(1, 3 * mm))
    story.append(paragraph(f"登记材料草稿  {VERSION}", styles, "subtitle"))
    story.append(Spacer(1, 12 * mm))
    story.extend(image_and_caption(SCREENSHOTS / "upload.png", "图 1  软件主界面与表格导入步骤", 174 * mm, 100 * mm))
    story.append(Spacer(1, 6 * mm))
    story.append(paragraph("适用对象：从事 RDL 布线数据整理、规则核对、自动布线和工程评审的设计人员。", styles, "body"))
    story.append(paragraph("本手册对应软件界面版本 3.2。登记前请核对软件名称、版本、截图和实际交付程序。", styles, "small"))
    story.append(PageBreak())
    return story


def add_step(story, styles, heading, description, screenshot, caption, steps, note=None):
    story.append(paragraph(heading, styles, "h1"))
    story.append(paragraph(description, styles))
    for item in steps:
        story.append(bullet(item, styles))
    if note:
        story.append(paragraph(note, styles, "small"))
    story.append(Spacer(1, 3 * mm))
    story.extend(image_and_caption(screenshot, caption, 174 * mm, 103 * mm))
    story.append(PageBreak())


def manual_content():
    styles = make_styles()
    story = cover(styles)
    story += [paragraph("1 软件简介", styles, "h1"),
              paragraph("本软件面向封装设计人员，将 Bump/Pad 原始表格处理为布线输入，并把单层自动布线结果组织为可复查的工程评审报告。工作台界面显示为 RDL Studio，本地 C++ 布线引擎基于 OpenROAD RDLRouter 改编。", styles),
              paragraph("技术特点", styles, "h2"),
              paragraph("布线前自动识别表头和中英文列名，统一端点、网络、坐标及尺寸字段，提示未匹配端点和网络类型冲突。AI 根据表格样例协助校核列对应。网格步长等搜索参数建议经过范围和网格规模校验，供用户编辑确认。布线后，报告汇总连通性、内部 DRC 和候选结果，结合绕行比、长度和转弯数高亮待复核分支，并列出待确认的工艺条件。", styles),
              paragraph("软件环境", styles, "h2"),
              table([["项目", "要求或说明"], ["操作系统", "Windows x64"], ["运行环境", "Python 3.10 或更高版本，项目提供 native/bin/rdl_router.exe"], ["网络", "Web 工作台默认只监听本机 127.0.0.1。配置 AI 服务或远程 MCP 时需要相应网络连接"], ["导入文件", "Excel .xlsx、CSV、TSV。单个上传文件最大 8 MB。旧版 .xls 请先另存为 .xlsx"], ["启动", "在项目目录运行 python app.py，或双击 start.cmd；默认地址为 http://127.0.0.1:8765"]], [36*mm, 138*mm], styles),
              paragraph("2 启动软件", styles, "h1"),
              paragraph("在 Windows 文件管理器进入软件目录，在地址栏输入 powershell 并回车。于 PowerShell 中运行 python app.py。启动成功后，命令行显示本机访问地址。在浏览器打开该地址即可进入工作台。", styles),
              paragraph("也可以双击 start.cmd 启动。端口被占用时，使用 python app.py --port 8766，并在浏览器访问 http://127.0.0.1:8766。关闭运行窗口或按 Ctrl+C 可停止本地服务。", styles),
              paragraph("页面右上角显示本地引擎连接状态。若服务无法使用，请确认引擎文件存在并重新启动服务。首次启动会在项目 logs 目录创建任务数据库和诊断日志。", styles),
              paragraph("3 工作流程", styles, "h1"),
              table([["步骤", "操作目的", "主要结果"], ["1 上传表格", "导入 Bump 与 Pad 坐标数据", "表格内容、列识别和导入提示"], ["2 核对连接", "检查坐标列、网络名称、单位及端点匹配", "可确认的网络计划与数据问题"], ["3 设置规则并布线", "设置线宽、间距、网格、边界和搜索选项", "异步布线任务与过程诊断"], ["4 查看结果", "查看布局、连通性、DRC 与报告", "SVG、CSV、JSON、HTML/PDF 报告及结果包"]], [24*mm, 62*mm, 88*mm], styles),
              PageBreak()]
    add_step(story, styles, "4 上传 Bump 和 Pad 表格", "分别导入 Bump 坐标表和 Pad 坐标表。软件清理单元格首尾空白，读取端点编号、网络名称、X/Y 坐标和尺寸信息，并在下一步显示识别结果。", SCREENSHOTS / "upload.png", "图 2  表格上传与示例入口", ["将文件拖入 Bump 或 Pad 区域，或点击对应的选择文件按钮。", "支持 .xlsx、.csv、.tsv。对于无缓存结果的 Excel 公式，重新计算并保存工作簿，或将相关单元格粘贴为值。", "可点击“没有文件？载入示例”体验 20 对连接，也可分别下载 Bump 与 Pad 模板。"])
    add_step(story, styles, "5 核对表格与连接", "进入“核对连接”，逐张检查编号、网络、X/Y 列和端点尺寸。通过“预览数据”查看原表；需要修正时，展开“高级：列对应 / 表头设置”选择工作表、表头行和字段。", SCREENSHOTS / "review.png", "图 3  表格识别、坐标单位和列对应", ["按名称连接时，网络名区分大小写。核对别名候选和未匹配端点，确认需要用于布线的名称对应关系。", "按行连接适用于两表有效行数相同且已经确认逐行对应的情况。", "将两表统一到同一坐标系和单位。界面的单位选择仅标记输入数值所用的单位。"])
    add_step(story, styles, "6 设置规则并开始布线", "在“设置并布线”填写基础线宽、最小间距、网格步长和边界余量。按需设置加粗网络线宽、默认端点直径、允许布线方向和转弯惩罚。", SCREENSHOTS / "rules.png", "图 4  常用布线参数与自适应优化开关", ["表格中的有效端点尺寸优先于默认尺寸。按工艺文件确认线宽、间距、单位和加粗要求。", "可保存和应用规则模板。模板存放在当前浏览器中。", "启用自适应布线优化后，软件按设置次数诊断并比较候选布线结果。", "点击“开始自动布线”。运行时可查看进度、实时日志或取消任务。"])
    add_step(story, styles, "7 查看布线结果与诊断", "结果页显示已布通与未布通分支数、完整网络数、总线长和布局图。下图使用内置 20 对连接示例。", SCREENSHOTS / "result.png", "图 5  示例布线结果与报告入口", ["使用布局画布缩放、平移、选择网络、显示端点标签或查看未布通飞线。", "切换到“布线诊断”查看各轮尝试、比较结果和未布通原因。通过“连接与日志”查询路径和运行日志。", "需要调整输入时，返回对应步骤修正设置并重新布线。"])
    add_step(story, styles, "8 使用 AI 检查表格与列对应", "在“核对连接”打开“模型设置”，填写所用模型服务的配置并测试连接。返回后勾选“允许本次任务使用 AI”，再点击“AI 检查表格与列对应”。", SCREENSHOTS / "ai-table.png", "图 6  AI 授权与表格和列对应检查", ["表格检查会发送每表最多 3 行样例及列对应信息。", "查看建议中的表格、字段、对应列和理由，与原表核对后逐项点击“采用建议”。", "模型未配置时，可通过本地表格识别和规则助手完成数据准备。"])
    add_step(story, styles, "9 使用 AI 生成规则建议", "授权并配置模型后，在“设置并布线”点击“AI 生成规则建议”。软件将有效的网格步长、边界余量、转弯惩罚和允许方向建议填入可编辑参数框。", SCREENSHOTS / "ai-rules.png", "图 7  AI 规则建议入口", ["发送的上下文包括端点和网络统计、坐标范围、必要的网络名及类型、加粗摘要、冲突和当前参数。", "检查建议说明和已填入的参数，再按工艺资料核对线宽、间距与尺寸。确认后由用户启动布线。"])
    add_step(story, styles, "10 预览和导出工程评审报告", "点击“预览专业评审报告”。先查看分支、网络连通情况和内部 DRC，再通过“异常路径高亮”按网络名和两端端点定位需要复核的分支。制造前检查表列出规则确认、加粗线宽和布线边界的当前状态。", SCREENSHOTS / "report.png", "图 8  内置示例任务的工程评审报告", ["通过预览窗口右上角下载 HTML。后台 PDF 就绪后，在结果页点击“下载专业报告 PDF”。", "点击“下载完整结果包”获取报告、布线数据及诊断文件。也可单独导出 SVG、JSON 和路径 CSV。", "若 PDF 生成失败，按页面提示查看已生成的 HTML 报告。"])
    story += [paragraph("11 结果文件说明", styles, "h1"),
              table([["文件", "用途"], ["professional_report.html / .pdf", "工程评审报告及其 PDF 版本。PDF 生成受本机浏览器环境影响，失败时可能只保留 HTML"], ["report.md", "便于文本查看的简明结果摘要"], ["layout.svg", "矢量布线示意图"], ["paths.csv", "逐路线点坐标、布线状态与原因"], ["drc.json", "内部几何与连通性检查结果"], ["result.json", "包含输入分析、规则、路径、统计和诊断的结构化结果"], ["layout.gds", "符合内部制造门控时生成的单层 GDSII 输出"]], [50*mm, 124*mm], styles),
              paragraph("12 内部设计规则检查与故障处理", styles, "h1"),
              paragraph("内部设计规则检查（DRC）覆盖几何净距、边界、端点落点和网络连通性。接口任务提供显式边界、完成工艺规则确认、布通全部线路并通过内部 DRC 后，可输出单层 GDSII。实际投产仍需封装厂执行完整工艺和电气审核。", styles),
              paragraph("发生导入或参数错误时，按页面提示修正文件、字段、单位或约束后重新分析。发生布线失败时，查看未布通原因和日志，并确认端点通道、禁布区、边界、线宽、间距及网格步长。", styles),
              paragraph("13 任务记录", styles, "h1"),
              bullet("任务元数据和结果索引写入 logs/rdl.sqlite3。完整任务文件位于 logs/rdl-<任务ID>/，诊断事件位于 logs/rdl-<任务ID>.jsonl。", styles),
              bullet("服务重启后，已完成任务可从数据库和结果文件恢复。重启时仍处于运行中的任务会标记为中断。", styles),
              bullet("结果包和日志可能包含输入端点名称、坐标、规则和诊断信息。对外发送前按项目数据要求检查并脱敏。", styles),
              bullet("本机服务默认仅监听 127.0.0.1。远程 MCP HTTP 服务没有内置身份验证，不要直接暴露到公网。", styles)]
    return story


def build_manual():
    output = OUT / "RDL智能布线与工程评审软件_用户操作手册_V3.2.pdf"
    doc = BaseDocTemplate(str(output), pagesize=A4, leftMargin=18*mm, rightMargin=18*mm,
                          topMargin=17*mm, bottomMargin=21*mm, title=f"{TITLE} 用户操作手册",
                          author="软件著作权登记材料草稿")
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height,
                  leftPadding=0, rightPadding=0, id="manual")
    doc.addPageTemplates([PageTemplate(id="manual", frames=[frame],
                                      onPage=NumberedCanvas(None, doc, "用户操作手册"))])
    doc.build(manual_content())
    return output


def build_editable_manual():
    path = OUT / "用户操作手册_可编辑稿.md"
    markdown = []
    images = OUT / "手册截图"
    images.mkdir(exist_ok=True)
    for item in manual_content():
        if isinstance(item, Paragraph):
            prefix = {"ManualTitle": "# ", "ManualH1": "## ", "ManualH2": "### "}.get(item.style.name, "")
            line = item.getPlainText()
            markdown.append(prefix + ("- " + line[2:] if line.startswith("• ") else line))
        elif isinstance(item, Image):
            original = Path(item.filename)
            destination = images / original.name
            destination.write_bytes(original.read_bytes())
            markdown.append(f"![软件界面](手册截图/{destination.name})")
        elif isinstance(item, Table):
            rows = [
                "| " + " | ".join(cell.getPlainText() for cell in row) + " |"
                for row in item._cellvalues
            ]
            rows.insert(1, "| " + " | ".join("---" for _ in item._cellvalues[0]) + " |")
            markdown.append("\n".join(rows))
    path.write_text("\n\n".join(markdown) + "\n", encoding="utf-8")


SOURCE_FILES = [
    "app.py",
    "rdl/service.py",
    "rdl/tables.py",
    "rdl/networks.py",
    "rdl/process_rules.py",
    "rdl/agent.py",
    "rdl/native_router.py",
    "web/style.css",
    "web/workflow.css",
    "web/index.html",
    "web/app.js",
    "rdl/router.py",
    "rdl/storage.py",
    "rdl/mcp_server.py",
    "rdl/geometry.py",
    "rdl/drc.py",
    "rdl/gds.py",
    "rdl/artifacts.py",
    "rdl/professional_report.py",
]


def source_rows():
    rows = []
    for relative in SOURCE_FILES:
        path = ROOT / relative
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if line.strip():
                rows.append((relative, number, line.expandtabs(4)))
    return rows


def wrap_code(text, width, font_size):
    current = []
    line_width = 0
    for char in text:
        char_width = pdfmetrics.stringWidth(char, FONT, font_size)
        if line_width + char_width > width and current:
            yield "".join(current)
            current = []
            line_width = 0
        current.append(char)
        line_width += char_width
    if current:
        yield "".join(current)


def build_source_listing():
    rows = source_rows()
    if len(rows) < 3000:
        raise ValueError(f"Expected at least 3000 application source lines, found {len(rows)}")
    selected = rows[:1500] + rows[-1500:]
    output = OUT / "RDL智能布线与工程评审软件_源程序鉴别材料草稿_V3.2.pdf"
    page_size = A4
    page_width, page_height = page_size
    margin_x = 13 * mm
    margin_y = 14 * mm
    from reportlab.pdfgen.canvas import Canvas

    canvas = Canvas(str(output), pagesize=page_size, pageCompression=1)
    canvas.setTitle(f"{TITLE} 源程序鉴别材料草稿 {VERSION}")
    canvas.setAuthor("软件著作权登记材料草稿")
    usable_height = page_height - 2 * margin_y - 37
    line_start = margin_x + 110
    code_width = page_width - margin_x - line_start
    logical_pages = [selected[index:index + 50] for index in range(0, len(selected), 50)]
    physical_count = 0
    for page_no, logical_rows in enumerate(logical_pages, start=1):
        for font_size in (7.8, 7.3, 6.8, 6.3, 5.8):
            page_rows = [
                (f"{name} {number:04d}" if index == 0 else "", part)
                for name, number, line in logical_rows
                for index, part in enumerate(wrap_code(line, code_width, font_size))
            ]
            leading = min(13.7, usable_height / len(page_rows))
            if leading >= font_size + 0.4:
                break
        else:
            raise ValueError(f"Source page {page_no} needs more space ({len(page_rows)} rendered lines)")
        physical_count += len(page_rows)
        first_source = logical_rows[0][0]
        last_source = logical_rows[-1][0]
        canvas.setFont(FONT, 9)
        canvas.setFillColor(colors.HexColor("#173A50"))
        canvas.drawString(margin_x, page_height - margin_y, f"{TITLE} {VERSION}  源程序鉴别材料")
        canvas.drawRightString(page_width - margin_x, page_height - margin_y,
                               "前 30 页" if page_no <= 30 else "后 30 页")
        canvas.setFont(FONT, font_size)
        canvas.setFillColor(colors.HexColor("#202A35"))
        y = page_height - margin_y - 18
        for source_name, code in page_rows:
            if source_name:
                canvas.setFont(FONT, min(font_size, 6.4))
                canvas.drawString(margin_x, y, source_name)
            canvas.setFont(FONT, font_size)
            canvas.drawString(line_start, y, code)
            y -= leading
        canvas.setStrokeColor(colors.HexColor("#D6DEE5"))
        canvas.line(margin_x, margin_y, page_width - margin_x, margin_y)
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(colors.HexColor("#657487"))
        canvas.drawString(margin_x, margin_y - 10, f"源文件范围：{first_source} 至 {last_source}")
        canvas.drawRightString(page_width - margin_x, margin_y - 10, f"材料页 {page_no}")
        canvas.showPage()
    canvas.save()
    return output, len(rows), len(selected), physical_count, len(logical_pages)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    register_fonts()
    manual = build_manual()
    build_editable_manual()
    source, total, selected, physical, source_pages = build_source_listing()
    print(f"MANUAL={manual}")
    print(f"SOURCE={source}")
    print(f"APPLICATION_SOURCE_NONBLANK_LINES={total}")
    print(f"SELECTED_SOURCE_LINES={selected}")
    print(f"WRAPPED_SOURCE_LINES={physical}")
    print(f"SOURCE_PAGES={source_pages}")


if __name__ == "__main__":
    main()
