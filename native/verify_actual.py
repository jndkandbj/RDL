"""Route the user's actual workbooks through the same native bridge as the web."""
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from rdl.tables import read_table, inspect_sheet
from rdl.router import prepare
from rdl.native_router import Router


def payload():
    data = {}
    for kind, name in [('bump', 'Bump List.xlsx'), ('pad', 'Pad List.xlsx')]:
        path = ROOT.parent/name
        sheet = read_table(path.name, path.read_bytes())['sheets'][0]
        info = inspect_sheet(sheet)
        data[kind] = {'rows': sheet['rows'][info['header']+1:],
                      'mapping': info['guesses'], 'metadata': info['metadata']}
    data['rules'] = {'width': 1, 'spacing': 1, 'pitch': 10, 'margin': 100,
                     'bend_penalty': 15, 'diagonal': True}
    return data


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    target = ROOT/'logs'/f'native-actual-{stamp}'
    target.parent.mkdir(exist_ok=True)
    with target.with_suffix('.jsonl').open('w', encoding='utf-8') as log:
        def report(**event):
            log.write(json.dumps(event, ensure_ascii=False)+'\n')
            log.flush()
            if event.get('log'):
                print(event['log'], flush=True)
        result = Router(*prepare(payload()), report=report).run()
    target.with_suffix('.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result['stats'], ensure_ascii=False), flush=True)
    print(target, flush=True)
