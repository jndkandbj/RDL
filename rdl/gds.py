"""Small deterministic GDSII writer and readback verifier for single-layer RDL."""
import math
import struct


def _record(kind, dtype, data=b''):
    if isinstance(data, str):
        data = data.encode('ascii')
        if len(data) % 2:
            data += b'\0'
    return struct.pack('>HH', len(data)+4, (kind << 8) | dtype) + data


def _int2(value):
    return struct.pack('>h', value)


def _real8(value):
    if value == 0:
        return b'\0'*8
    sign = 0x80 if value < 0 else 0
    value = abs(float(value))
    exponent = 0
    while value >= 1:
        value /= 16
        exponent += 1
    while value < 1/16:
        value *= 16
        exponent -= 1
    mantissa = int(value*(1 << 56))
    if mantissa >= 1 << 56:
        mantissa >>= 4
        exponent += 1
    return bytes([sign | ((exponent+64) & 0x7f)]) + mantissa.to_bytes(7, 'big')


def copper_polygons(result, facets=32):
    rules = result['rules']
    bias = rules.get('etch_bias', 0)
    polygons = []
    for route in result['routes']:
        if route['status'] != 'routed':
            continue
        radius = (route['width'] + 2*bias)/2
        points = route['points']
        for a, b in zip(points, points[1:]):
            dx, dy = b[0]-a[0], b[1]-a[1]
            length = math.hypot(dx, dy)
            if not length:
                continue
            nx, ny = -dy/length*radius, dx/length*radius
            polygons.append({'net': route['net'], 'xy': [(a[0]+nx,a[1]+ny), (b[0]+nx,b[1]+ny),
                                                         (b[0]-nx,b[1]-ny), (a[0]-nx,a[1]-ny)]})
        # Circular joins and landings ensure continuous copper at bends and pads.
        centers = [(x, y, radius) for x, y in points]
        for terminal in result['terminals']:
            if terminal['net'] == route['net'] and (terminal['x'], terminal['y']) in (tuple(points[0]), tuple(points[-1])):
                centers.append((terminal['x'], terminal['y'], terminal['diameter']/2+bias))
        for cx, cy, circle_radius in centers:
            polygons.append({'net': route['net'], 'xy': [(cx+circle_radius*math.cos(2*math.pi*i/facets),
                                                         cy+circle_radius*math.sin(2*math.pi*i/facets))
                                                        for i in range(facets)]})
    return polygons


def write(result):
    rules = result['rules']
    unit_m = 1e-3 if rules['unit'] == 'mm' else 1e-6
    precision = rules['precision']
    polygons = copper_polygons(result)
    data = bytearray()
    data += _record(0x00, 0x02, _int2(600))
    data += _record(0x01, 0x02, b'\0'*24)
    data += _record(0x02, 0x06, 'RDL_LAYOUT')
    data += _record(0x03, 0x05, _real8(precision) + _real8(precision*unit_m))
    data += _record(0x05, 0x02, b'\0'*24)
    data += _record(0x06, 0x06, 'RDL')
    for polygon in polygons:
        xy = polygon['xy']
        coords = []
        for x, y in xy+[xy[0]]:
            ix, iy = round(x/precision), round(y/precision)
            if not (-(2**31) <= ix < 2**31 and -(2**31) <= iy < 2**31):
                raise ValueError('GDS coordinate exceeds signed 32-bit database range')
            coords.extend((ix, iy))
        data += _record(0x08, 0x00)
        data += _record(0x0D, 0x02, _int2(rules['layer_number']))
        data += _record(0x0E, 0x02, _int2(rules['datatype']))
        data += _record(0x10, 0x03, struct.pack('>'+('i'*len(coords)), *coords))
        data += _record(0x11, 0x00)
    data += _record(0x07, 0x02, b'\0'*24)
    data += _record(0x04, 0x00)
    raw = bytes(data)
    readback = verify(raw, rules['layer_number'], rules['datatype'], len(polygons))
    return raw, {'format': 'GDSII', 'single_layer': True, 'layer_name': rules['layer_name'],
                 'layer_number': rules['layer_number'], 'datatype': rules['datatype'],
                 'polygon_count': len(polygons), 'readback': readback}


def verify(raw, layer, datatype, expected_polygons):
    offset, boundaries, current_layer, current_dtype = 0, 0, None, None
    seen_header = seen_endlib = False
    boundary_open = xy_seen = False
    while offset < len(raw):
        if offset+4 > len(raw):
            raise ValueError('truncated GDS record header')
        length, record = struct.unpack_from('>HH', raw, offset)
        if length < 4 or length % 2 or offset+length > len(raw):
            raise ValueError('invalid GDS record length')
        kind, dtype = record >> 8, record & 255
        body = raw[offset+4:offset+length]
        if kind == 0x00:
            seen_header = True
        elif kind == 0x08:
            if boundary_open:
                raise ValueError('nested GDS boundary element')
            boundaries += 1
            current_layer = current_dtype = None
            boundary_open, xy_seen = True, False
        elif kind == 0x0D:
            if not boundary_open:
                raise ValueError('GDS layer record outside a boundary element')
            current_layer = struct.unpack('>h', body)[0]
        elif kind == 0x0E:
            if not boundary_open:
                raise ValueError('GDS datatype record outside a boundary element')
            current_dtype = struct.unpack('>h', body)[0]
        elif kind == 0x10:
            if not boundary_open or xy_seen:
                raise ValueError('GDS XY record outside a boundary or repeated')
            if len(body) < 32 or len(body) % 8:
                raise ValueError('GDS boundary must contain at least four coordinate pairs')
            if current_layer != layer or current_dtype != datatype:
                raise ValueError('GDS readback found unexpected layer/datatype')
            coords = struct.unpack('>'+('i'*(len(body)//4)), body)
            if coords[:2] != coords[-2:]:
                raise ValueError('GDS boundary polygon is not closed')
            xy_seen = True
        elif kind == 0x11:
            if not boundary_open or not xy_seen:
                raise ValueError('GDS boundary is missing its XY polygon')
            boundary_open = xy_seen = False
        elif kind == 0x04:
            if boundary_open:
                raise ValueError('GDS library ended inside a boundary element')
            seen_endlib = True
        offset += length
    if not seen_header or not seen_endlib or boundaries != expected_polygons:
        raise ValueError(f'GDS readback mismatch: {boundaries} boundaries, expected {expected_polygons}')
    return {'valid': True, 'boundaries': boundaries, 'layer_number': layer, 'datatype': datatype}
