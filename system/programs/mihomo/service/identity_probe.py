"""Renew the strict identity inlet's short-lived HTTPS proof within the core netns."""
import json
from pathlib import Path
import subprocess
import sys
import time

STATE = Path('/run/proxy-mode')
PROOF = Path('/run/mihomo-identity-health/status.json')


def authority():
    routing = json.loads((STATE / 'routing.json').read_bytes())
    lease = json.loads((STATE / 'authorization.json').read_bytes())
    now = time.clock_gettime(time.CLOCK_BOOTTIME)
    if (not routing.get('chain') or routing['routing_phase'] != 'ready'
            or (STATE / 'status').read_text().strip() != 'proxy'
            or lease['chain'] != routing['chain'] or lease['until'] <= now
            or lease['routing_epoch'] != routing['routing_epoch']
            or lease['digest'] != routing['chain_snapshot']):
        raise ValueError('chain unavailable')
    return {key: lease[key] for key in ('boot_id', 'digest', 'authorization_epoch', 'core_stamp', 'entry_stamp', 'routing_epoch')}


def main(curl, port, url):
    if not url.startswith('https://'):
        raise ValueError('HTTPS required')
    while True:
        try:
            binding = authority()
            started = time.clock_gettime(time.CLOCK_BOOTTIME)
            result = subprocess.run([curl, '-q', '-fsS', '-I', '--noproxy', '', '--proxy',
                'http://127.0.0.1:' + port, '--max-time', '7', '--', url], timeout=8,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if result.returncode or authority() != binding:
                raise ValueError('identity unavailable')
            temporary = PROOF.with_suffix('.new')
            temporary.write_text(json.dumps(dict(binding, until=started + 22)))
            temporary.replace(PROOF)
            time.sleep(10)
        except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired):
            PROOF.unlink(missing_ok=True)
            time.sleep(3)


if __name__ == '__main__':
    main(*sys.argv[1:])
