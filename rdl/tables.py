"""Bounded, read-only XLSX/CSV import. No Excel installation or dependencies needed."""
import csv
import io
import math
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

MAX_ROWS = 5000
MAX_COLS = 100
NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
ALIASES = {
    'id': ['id', '序号', 'name', 'pin', 'pinname', 'bumpid', 'padid', 'bump', 'pad', '名称', '编号', '引脚'],
    'net': ['net', 'netname', 'ballname', 'padname', 'signal', 'signalname', '网络', '网络名', '信号', '信号名'],
    'x': ['x', 'posx', 'centerx', 'xcoord', 'xcoordinate', 'x坐标', '横坐标'],
    'y': ['y', 'posy', 'centery', 'ycoord', 'ycoordinate', 'y坐标', '纵坐标'],
    'width': ['width', 'w', '宽', '宽度'],
    'height': ['height', 'h', '高', '高度'],
    'diameter': ['diameter', 'dia', '直径'],
    'type': ['padtype', 'type', '类型'],
    'thicken': ['是否加粗rdl線寬', '是否加粗rdl线宽', '加粗'],
}


def norm(value):
    s = str(value).strip().lower()
    s = re.sub(r'\([^)]*\)|（[^）]*）', '', s)
    return re.sub(r'[\s_\-./]', '', s)


def guess(headers):
    return {key: next((i for i, h in enumerate(headers) if norm(h) in names), None)
            for key, names in ALIASES.items()}


def inspect_sheet(sheet):
    """Recognize headers and adjacent design notes without treating notes as pins."""
    rows = sheet['rows']
    header = next((i for i, row in enumerate(rows[:30])
                   if guess(row)['x'] is not None and guess(row)['y'] is not None), 0)
    metadata = {}
    for row in rows[:30]:
        for i, value in enumerate(row):
            label = norm(value)
            neighbor = str(row[i+1]).strip() if i+1 < len(row) else ''
            if label in ('diesizex', 'diesizey'):
                try:
                    metadata['die_width' if label.endswith('x') else 'die_height'] = number(neighbor, label, True)
                except ValueError:
                    pass
            if label in ('ballsize', 'bumpsize', 'pasize', 'padsize'):
                match = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)\s*', neighbor)
                if match and all(float(x) > 0 for x in match.groups()):
                    metadata['size'] = [float(x) for x in match.groups()]
            if '中心点为原点' in str(value):
                metadata['origin'] = 'die_center'
    if any(re.search(r'\b[μµu]m\b', str(v), re.I) for v in (rows[header] if rows else [])):
        metadata['unit'] = 'µm'
    return {'header': header, 'guesses': guess(rows[header] if rows else []), 'metadata': metadata}


def read_table(name, data):
    if len(data) > 8*1024*1024:
        raise ValueError('单个文件不能超过 8 MB。')
    if name.lower().endswith(('.csv', '.tsv')):
        text = None
        encodings = ('utf-16',) if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ('utf-8-sig', 'gb18030')
        for encoding in encodings:
            try:
                text = data.decode(encoding)
                break
            except UnicodeError:
                pass
        if text is None:
            raise ValueError('无法识别 CSV 编码，请另存为 UTF-8 CSV。')
        delimiter = '\t' if name.lower().endswith('.tsv') else ','
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=',\t;').delimiter
        except csv.Error:
            pass
        rows = []
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            if len(rows) >= MAX_ROWS+30 or len(row) > MAX_COLS:
                raise ValueError('表格超出限制：最多 5000 条数据、100 列。')
            rows.append(row)
        return {'sheets': [{'name': 'CSV', 'rows': rows}], 'warnings': []}
    if not name.lower().endswith('.xlsx'):
        raise ValueError('支持 .xlsx、.csv、.tsv；旧版 .xls 请先另存为 .xlsx。')
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        if len(archive.infolist()) > 3000 or sum(x.file_size for x in archive.infolist()) > 40*1024*1024:
            raise ValueError('Excel 解压后过大，请删除多余工作表或导出 CSV。')
        shared = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            root = ET.fromstring(archive.read('xl/sharedStrings.xml'))
            shared = [''.join(s.itertext()) for s in root.findall('m:si', NS)]
        rels = ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
        paths = {r.attrib['Id']: r.attrib.get('Target', '') for r in rels
                 if r.attrib.get('TargetMode') != 'External'}
        book = ET.fromstring(archive.read('xl/workbook.xml'))
        sheets, warnings = [], []
        for sheet in book.findall('m:sheets/m:sheet', NS):
            if len(sheets) >= 20:
                raise ValueError('最多读取 20 个工作表，请精简文件。')
            target = paths.get(sheet.attrib.get(REL), '')
            path = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
            if not path.startswith('xl/') or path not in archive.namelist():
                raise ValueError('Excel 工作表引用无效。')
            root = ET.fromstring(archive.read(path))
            rows = []
            for row in root.findall('m:sheetData/m:row', NS):
                row_num = int(row.attrib.get('r', len(rows)+1))
                if row_num <= len(rows) or row_num > MAX_ROWS+30:
                    raise ValueError('工作表行号超过 5030，请删除多余格式行后重试。')
                values = []
                for cell in row.findall('m:c', NS):
                    address = cell.attrib.get('r', '')
                    letters = re.match(r'[A-Z]+', address)
                    idx = 0
                    for letter in letters.group() if letters else 'A':
                        idx = idx*26+ord(letter)-64
                    if idx > MAX_COLS:
                        raise ValueError('工作表超过 100 列，请仅保留坐标相关字段。')
                    while len(values) < idx:
                        values.append('')
                    kind = cell.attrib.get('t')
                    v = cell.find('m:v', NS)
                    value = v.text if v is not None and v.text is not None else ''
                    if kind == 's':
                        value = shared[int(value)] if value else ''
                    elif kind == 'inlineStr':
                        value = ''.join(t.text or '' for t in cell.findall('.//m:t', NS))
                    if cell.find('m:f', NS) is not None and not value:
                        value = '#FORMULA_NO_CACHE'
                        warnings.append('存在无缓存结果的公式，请在 Excel 重新计算并保存，或粘贴为数值。')
                    values[idx-1] = value
                while len(rows) < row_num-1:
                    rows.append([])
                rows.append(values)
            sheets.append({'name': sheet.attrib['name'], 'rows': rows})
        return {'sheets': sheets, 'warnings': sorted(set(warnings))}
    except (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, TypeError) as exc:
        raise ValueError('无法读取 Excel；请确认文件未加密且为有效 .xlsx。') from exc


def number(value, label, positive=False):
    try:
        result = float(str(value).strip())
    except (ValueError, TypeError):
        raise ValueError(f'{label} 必须是数值，当前为 {value!r}。') from None
    if not math.isfinite(result) or abs(result) > 1e7 or (positive and result <= 0):
        raise ValueError(f'{label} 数值无效或超出范围。')
    return result


def terminals(table, kind, default_size):
    rows, mapping = table.get('rows', []), table.get('mapping', {})
    if not rows or len(rows) > MAX_ROWS:
        raise ValueError(f'{kind} 数据为空或超过 5000 行。')
    for field in ('x', 'y'):
        if mapping.get(field) is None:
            raise ValueError(f'请为 {kind} 选择 {field.upper()} 坐标列。')
    out, ids = [], set()
    for i, row in enumerate(rows):
        if not isinstance(row, list) or len(row) > MAX_COLS:
            raise ValueError('表格行结构无效。')
        # Only selected endpoint fields determine whether a row is a data row.
        selected = [col for field, col in mapping.items() if field in ('id', 'net', 'x', 'y') and isinstance(col, int)]
        if all(col >= len(row) or str(row[col]).strip() == '' for col in selected):
            continue
        def get(field):
            col = mapping.get(field)
            if col is None:
                return ''
            if not isinstance(col, int) or col < 0 or col >= MAX_COLS:
                raise ValueError('字段映射无效。')
            return row[col] if col < len(row) else ''
        label = f'{kind} 第 {i+1} 条数据'
        ident = str(get('id')).strip() or f'{kind}{i+1}'
        if ident in ids:
            raise ValueError(f'{kind} 存在重复 ID：{ident}。')
        ids.add(ident)
        diameter = get('diameter')
        width, height = get('width'), get('height')
        # Circular terminals: explicit diameter wins; otherwise use the larger size.
        default_w, default_h = default_size if isinstance(default_size, (list, tuple)) else (default_size, default_size)
        w = number(width if str(width).strip() else diameter if str(diameter).strip() else default_w, label+' 宽度', True)
        h = number(height if str(height).strip() else diameter if str(diameter).strip() else default_h, label+' 高度', True)
        d = number(diameter, label+' 直径', True) if str(diameter).strip() else max(w, h)
        out.append({'id': ident, 'net': str(get('net')).strip(),
                    'x': number(get('x'), label+' X'), 'y': number(get('y'), label+' Y'),
                    'width': d, 'height': d, 'diameter': d, 'shape': 'circle', 'kind': kind,
                    'type': str(get('type')).strip(), 'thicken_note': str(get('thicken')).strip(),
                    'thicken': str(get('thicken')).strip().startswith(('是', 'yes', 'Yes', 'YES'))})
    if not out:
        raise ValueError(f'{kind} 没有有效数据。')
    return out
