"""Stop only the lab pipeline, observe real Prometheus windows, then restore it."""
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'infra'))
from orchestrate import dc

NAMES = {'ScrapeDown', 'PipelineStalled'}


def snapshot():
    with urlopen('http://127.0.0.1:28106/api/v1/alerts', timeout=10) as r:
        alerts = json.load(r)['data']['alerts']
    return sorted((a['labels']['alertname'], a['state']) for a in alerts
                  if a['labels']['alertname'] in NAMES and
                  (a['labels']['alertname'] != 'ScrapeDown' or a['labels'].get('job') == 'pipeline'))


def main():
    report = {'started': datetime.now(timezone.utc).isoformat(), 'poll_seconds': 10,
              'rules_modified': False, 'events': [], 'passed': False}
    path = Path('evidence/pipeline-alerts-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '.json')
    last = None

    def record(phase):
        nonlocal last
        state = snapshot()
        key = (phase, state)
        if key != last:
            event = {'timestamp': datetime.now(timezone.utc).isoformat(), 'phase': phase, 'alerts': state}
            report['events'].append(event)
            path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
            print(json.dumps(event), flush=True)
            last = key
        return state

    assert not record('baseline'), 'Pipeline alerts are already active'
    try:
        dc('stop', 'pipeline')
        deadline = time.monotonic() + 20 * 60
        while time.monotonic() < deadline:
            state = record('stopped')
            if {name for name, status in state if status == 'firing'} == NAMES:
                report['both_fired'] = True
                break
            time.sleep(10)
        else:
            raise TimeoutError('Both alerts did not fire within 20 minutes')
    except Exception as e:
        report['error_type'] = type(e).__name__
    finally:
        dc('start', 'pipeline')
        deadline = time.monotonic() + 5 * 60
        while time.monotonic() < deadline:
            if not record('restored'):
                report['recovered'] = True
                break
            time.sleep(10)
        report['passed'] = report.get('both_fired', False) and report.get('recovered', False)
        report['finished'] = datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
        print(json.dumps({'evidence': str(path), 'passed': report['passed']}), flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
