"""Versioned, single-layer RDL process-rule normalization."""
import math


SCHEMA_VERSION = 1


def normalize(raw, unit='µm'):
    raw = raw if isinstance(raw, dict) else {}
    unit = 'mm' if raw.get('unit', unit) == 'mm' else 'µm'
    width = _positive(raw.get('width', raw.get('trace_width', 4)), 'width')
    spacing = _nonnegative(raw.get('spacing', raw.get('min_spacing', 4)), 'spacing')
    boundary_raw = raw.get('boundary')
    boundary = None
    if boundary_raw not in (None, ''):
        if not isinstance(boundary_raw, (list, tuple)) or len(boundary_raw) != 4:
            raise ValueError('boundary must be [x_min, y_min, x_max, y_max]')
        boundary = [_finite(v, 'boundary') for v in boundary_raw]
        if boundary[0] >= boundary[2] or boundary[1] >= boundary[3]:
            raise ValueError('boundary must have positive area')
    keepouts = []
    for i, item in enumerate(raw.get('keepouts', []) or []):
        if isinstance(item, dict):
            rect = item.get('rect', item.get('bounds'))
            name = str(item.get('name', f'keepout_{i+1}'))[:80]
        else:
            rect, name = item, f'keepout_{i+1}'
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            raise ValueError(f'keepout {i+1} must be [x_min, y_min, x_max, y_max]')
        rect = [_finite(v, f'keepout {i+1}') for v in rect]
        if rect[0] >= rect[2] or rect[1] >= rect[3]:
            raise ValueError(f'keepout {i+1} must have positive area')
        keepouts.append({'name': name, 'rect': rect})
    # GDSII uses signed 16-bit INT2 records for these fields in this writer.
    layer = _integer(raw.get('layer_number', 1), 'layer_number', 0, 32767)
    datatype = _integer(raw.get('datatype', 0), 'datatype', 0, 32767)
    min_segment = _nonnegative(raw.get('min_segment_length', 0), 'min_segment_length')
    bias = _finite(raw.get('etch_bias', 0), 'etch_bias')
    if width + 2*bias <= 0:
        raise ValueError('etch_bias makes the effective trace width non-positive')
    corner = raw.get('corner_style', 'round')
    if corner != 'round':
        raise ValueError('corner_style currently supports round joins only')
    return {
        'schema_version': SCHEMA_VERSION,
        'profile_name': str(raw.get('profile_name', '')).strip()[:80],
        'unit': unit, 'width': width, 'spacing': spacing,
        'min_width': _positive(raw.get('min_width', width), 'min_width'),
        'min_spacing': spacing, 'min_segment_length': min_segment,
        'corner_style': corner,
        'layer_name': str(raw.get('layer_name', 'RDL')).strip()[:80] or 'RDL',
        'layer_number': layer, 'datatype': datatype,
        'precision': _positive(raw.get('precision', 0.001 if unit == 'µm' else 0.000001), 'precision'),
        'etch_bias': bias, 'boundary': boundary, 'keepouts': keepouts,
        'boundary_source': 'explicit' if boundary else 'terminal_margin',
    }


def _finite(value, name):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f'{name} must be a finite number') from None
    if not math.isfinite(value):
        raise ValueError(f'{name} must be a finite number')
    return value


def _positive(value, name):
    value = _finite(value, name)
    if value <= 0:
        raise ValueError(f'{name} must be positive')
    return value


def _nonnegative(value, name):
    value = _finite(value, name)
    if value < 0:
        raise ValueError(f'{name} cannot be negative')
    return value


def _integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} must be an integer from {low} through {high}')
    return value
