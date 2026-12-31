"""Real registered-source routing switches and outer-wire evidence in the VM."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import runpy
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import quote, urlencode


def run(*args, timeout=100, required=True, **kwargs):
    result = subprocess.run(list(map(str, args)), text=True, capture_output=True, timeout=timeout, **kwargs)
    if required and result.returncode:
        raise AssertionError((args, result.returncode, result.stdout, result.stderr))
    return result


def wait(check, timeout=100):
    until = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < until, 'routing observation deadline'
        time.sleep(.2)


def status():
    return json.loads(run('proxy-status', '--json').stdout)


def request(name, allowed=True, uid=1000):
    path = ['--noproxy', '*', '--resolve', f'{name}:18082:203.0.113.10'] if uid in (1100, 600001) else [
        '--noproxy', '', '-x', 'http://127.0.0.1:33332']
    timeout = '8' if allowed else '4'
    result = run('setpriv', f'--reuid={uid}', '--clear-groups', 'curl', *path, '-fsS', '--max-time', timeout,
                 f'http://{name}:18082/', required=False)
    assert (result.returncode == 0) == allowed, (name, uid, result.stdout, result.stderr)


def lan_request(allowed=True):
    result = run('setpriv', '--reuid=1000', '--clear-groups', 'curl', '--noproxy', '*', '-fsS',
                 '--max-time', '3', 'http://100.67.0.1:18082/', required=False)
    assert (result.returncode == 0) == allowed, (result.returncode, result.stdout, result.stderr)


def ready_proxy(target):
    current = status()
    assert current['routing_requested'] == current['routing_applied'] == target, current
    # The transaction returns at core readiness. The following DNS and Gost
    # assertions need a single observation with both services and a live lease.
    epoch = current['routing_epoch']

    def consumers_ready():
        nonlocal current
        current = status()
        assert current['routing_requested'] == current['routing_applied'] == target, current
        assert current['routing_epoch'] == epoch, current
        return current['mode'] == 'proxy' and current['ready']

    wait(consumers_ready, timeout=60)
    return current


def route(target):
    result = run('proxy-control', 'routing', target, timeout=160)
    assert target in result.stdout and 'Network status' not in result.stdout, result.stdout
    return ready_proxy(target)


def check_routing_loss(old_replies):
    authorization = Path('/run/proxy-mode/authorization.json')
    lease = ('nft', 'get', 'element', 'inet', 'lf_filter', 'b_authorization', '{ ipv4 }')

    def lease_remaining():
        return json.loads(authorization.read_text())['until'] - time.clock_gettime(time.CLOCK_BOOTTIME)

    def drops(hook):
        output = run('nft', '-j', 'list', 'chain', 'inet', 'lf_policy_guard', 'lf_routing_require_' + hook)
        return sum(statement['counter']['packets'] for entry in json.loads(output.stdout)['nftables']
                   for statement in entry.get('rule', {}).get('expr', []) if 'counter' in statement)

    for transaction, hooks in (
        ('flush chain inet lf_routing lf_routing_input\ndelete chain inet lf_routing lf_routing_input\n', ('input',)),
        ('delete table inet lf_routing\n', ('input', 'postrouting')),
    ):
        wait(lambda: lease_remaining() > 12, timeout=35)
        run('systemctl', 'freeze', 'proxy-mode.service')
        try:
            run(*lease)
            before = {hook: drops(hook) for hook in hooks}
            previous_replies = old_replies.read_text()
            run('nft', '-f', '-', input=transaction)
            run('ip', 'netns', 'exec', 'outside', sys.executable, '-c',
                'import socket\nwith socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stream:\n'
                '    stream.sendto(b"fixture", ("100.67.0.2", 18082))')
            lan_request(allowed=False)
            wait(lambda: all(drops(hook) > before[hook] for hook in hooks), timeout=4)
            assert old_replies.read_text() == previous_replies, 'established LAN replies crossed the routing guard'
            run(*lease)
        finally:
            run('systemctl', 'thaw', 'proxy-mode.service')
        wait(lambda: run('nft', 'list', 'chain', 'inet', 'lf_routing', 'lf_routing_input', required=False).returncode == 0
             and status()['ready'])
        request('domestic.fixture.example')


def interrupt_waiting_switch(runtime):
    epoch = status()['routing_epoch']
    run('ip', 'netns', 'exec', 'outside', 'nft', '-f', '-', input='''
table inet routing_interrupt {
 chain input { type filter hook input priority -300; policy accept;
  ip daddr 1.1.1.1 tcp dport 18080 drop
 }
}
''')
    try:
        with subprocess.Popen(['proxy-control', 'routing', 'rules'], text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as switch:
            def waiting_for_health():
                assert switch.poll() is None, switch.communicate()
                record = json.loads((runtime / 'routing.json').read_text())
                if (record['routing_epoch'] <= epoch or record['routing_requested'] != 'rules'
                        or record['routing_phase'] != 'verifying'):
                    return False
                children = Path(f'/proc/{switch.pid}/task/{switch.pid}/children').read_text().split()
                for child in children:
                    try:
                        if Path(f'/proc/{child}/comm').read_text().strip() == 'sleep':
                            return True
                    except FileNotFoundError:
                        continue
                return False

            try:
                wait(waiting_for_health, timeout=60)
                interrupted_at = time.time()
                switch.send_signal(signal.SIGINT)
                stdout, stderr = switch.communicate(timeout=20)
                assert switch.returncode == 130 and '(health' in stdout, (switch.returncode, stdout, stderr)
            finally:
                if switch.poll() is None:
                    switch.terminate()
                    try:
                        switch.communicate(timeout=8)
                    except subprocess.TimeoutExpired:
                        switch.kill()
                        switch.communicate()
        recovered = json.loads((runtime / 'routing.json').read_text())
        assert recovered['routing_phase'] == 'verifying', recovered
        assert (runtime / 'intent').read_text().strip() == 'proxy'
        enforcement = json.loads((runtime / 'state.json').read_text())
        assert enforcement['mode'] == 'blocked', enforcement
        run('systemctl', 'start', 'nftables-verify.service', timeout=30)

        def verified_blocked():
            verified = json.loads(Path('/run/netsec/state.json').read_text())
            current = json.loads((runtime / 'state.json').read_text())
            return (verified['result'], verified['detail'], verified['version']) == ('ok', 'blocked', current['version'])

        wait(verified_blocked, timeout=10)
        request('domestic.fixture.example', allowed=False)
    finally:
        run('ip', 'netns', 'exec', 'outside', 'nft', 'delete', 'table', 'inet', 'routing_interrupt')
    run('proxy-control', 'on', timeout=130)
    ready_proxy('rules')
    journal = run('journalctl', '-u', 'proxy-mode.service', '--since', f'@{interrupted_at:.6f}', '--no-pager').stdout
    assert 'transaction-or-enforcement-unavailable' not in journal, journal


def recover_source(runtime):
    digest = (runtime / 'config-digest').read_text()
    run('systemctl', 'stop', 'mihomo.service')
    wait(lambda: status()['mode'] == 'blocked', timeout=20)
    requests = Path('/run/managed-source-requests')
    count = len(requests.read_text().splitlines())
    unavailable = Path('/run/managed-source-unavailable')
    unavailable.touch()
    try:
        failure = run('proxy-control', 'recover', required=False, timeout=90)
        assert failure.returncode and '(recovery-download' in failure.stdout, failure
        assert len(requests.read_text().splitlines()) > count
        assert status()['mode'] == 'blocked'
        assert (runtime / 'intent').read_text().strip() == 'proxy'
        assert (runtime / 'config-digest').read_text() == digest
    finally:
        unavailable.unlink()
    recovery_window(runtime, 'expire')
    change = Path('/run/managed-source-change')
    change.touch()
    try:
        run('proxy-control', 'recover', timeout=100)
        updated = (runtime / 'config-digest').read_text()
        assert updated != digest
        ready_proxy('rules')
        record = json.loads((runtime / 'profile-refresh.json').read_text())
        assert record['digest'] == updated.strip(), record
        approval = record['audit']['auto_approval']
        assert approval['categories'] == {'node_identity': 1} and approval['nodes'] == 1, approval
    finally:
        change.unlink()


def blocked_node_recovery():
    """Exercise the desktop socket while the strict selector points to a dead node."""
    desktop = runpy.run_path('/etc/netsec_desktop.py')
    def control(path, *args, root=False):
        prefix = [] if root else ['setpriv', f"--reuid={desktop['USER'].pw_uid}", '--clear-groups']
        sock = '/run/mihomo-core/core/mihomo.sock' if root else desktop['SOCKET']
        result = run(*prefix, 'curl', '--noproxy', '*', '--max-time', '12', '-sS', '-w', '\n%{http_code}',
                     '--unix-socket', sock, *args, f'http://localhost/proxies/{path}', timeout=15)
        body, code = result.stdout.rsplit('\n', 1)
        return int(code), json.loads(body) if body else {}

    def select(name):
        assert control('lf-remote', '-X', 'PUT', '-H', 'Content-Type: application/json',
                       '--data-binary', json.dumps({'name': name}))[0] == 204

    assert control('Choice/recovery-delay')[0] == 403
    assert control('Choice/selection')[0] == 403
    assert control('lf-remote/selection', root=True)[1]['match'] == 'Choice'
    current = control('Choice/selection', root=True)[1]
    code, _ = control('Choice/selection', '-X', 'PUT', '-H', 'Content-Type: application/json',
                      '--data-binary', json.dumps(dict(action='trial', token=current['token'],
                                                       name='Unavailable-18084')), root=True)
    assert code == 403 and control('Choice/selection', root=True)[1]['now'] == current['now']
    select('Unavailable-18084')
    wait(lambda: status()['mode'] == 'blocked', timeout=100)
    run('systemctl', 'start', 'nftables-verify.service', timeout=30)
    request('domestic.fixture.example', allowed=False)
    assert control('Recovered/delay?url=https://203.0.113.53/dns-query')[0] == 403
    assert control('Recovered/recovery-delay?url=https://203.0.113.53/dns-query')[0] == 403
    assert control('DIRECT/recovery-delay')[0] == 403
    code, values = control('Choice/recovery-delay')
    assert code == 200 and values['Recovered']['delay'] > 0, (code, values)
    failed = values['Unavailable-18084']
    assert not failed.get('delay') and failed['reason'] in ('timeout', 'transport'), failed
    assert failed['attempts'] == 1, failed
    assert control('Recovered/recovery-delay')[1]['delay'] > 0
    assert status()['mode'] == 'blocked'
    request('domestic.fixture.example', allowed=False)
    select('Recovered')
    wait(lambda: status()['mode'] == 'proxy', timeout=45)
    ready_proxy('rules')
    print('Only the bounded session tests ran in C. A manual selection restored B.', flush=True)


def automatic_recovery():
    generation = Path('/run/current-system/specialisation/next-supervisors')
    run(generation / 'bin/switch-to-configuration', 'test', timeout=140)
    for unit in ('proxy-mode', 'dns-upstream'):
        early = int(Path(f'/run/{unit}.activation-pid').read_text())
        active = int(run('systemctl', 'show', '-p', 'MainPID', '--value', unit + '.service').stdout)
        assert early > 0 and active > 0 and active != early, (unit, early, active)
        assert b'LF_TEST_GENERATION=next' in Path(f'/proc/{active}/environ').read_bytes().split(b'\0')
    print('Both supervisors use the new generation after an early start request.', flush=True)
    route('rules')
    desktop = runpy.run_path('/etc/netsec_desktop.py')
    def control(name, *args):
        output = run('setpriv', f"--reuid={desktop['USER'].pw_uid}", '--clear-groups',
                     'curl', '--noproxy', '*', '--max-time', '3', '-fsS', '--unix-socket', desktop['SOCKET'],
                     *args, f'http://localhost/proxies/{name}').stdout
        return json.loads(output)['now'] if output else None

    def select(group, name):
        control(group, '-X', 'PUT', '-H', 'Content-Type: application/json', '--data-binary', json.dumps({'name': name}))

    runtime = Path('/run/proxy-mode')
    report = Path('/run/proxy-application-health/status.json')
    wait(lambda: report.exists() and json.loads(report.read_text())['checks']['rules-https'] == 'passed', timeout=90)
    wait(lambda: not (runtime / 'profile-refresh-verifying.json').exists(), timeout=100)
    groups = ('Choice', 'lf-dns', 'lf-remote')
    wait(lambda: all(control(group) == 'Fixture' for group in groups), timeout=100)
    def retain(choice):
        data = json.dumps({'action': 'retain', 'choices': {'Choice': choice, 'lf-remote': 'Fixture'}})
        response = run('curl', '--noproxy', '*', '--max-time', '3', '-fsS', '--unix-socket',
                       '/run/mihomo-core/core/mihomo.sock', '-X', 'PUT', '-H', 'Content-Type: application/json',
                       '--data-binary', data, 'http://localhost/proxies/lf-remote/selection')
        return json.loads(response.stdout)['retained']

    assert not retain('Standby') and retain('Fixture')
    assert control('Choice') == control('lf-remote') == 'Fixture'
    health = runtime / 'health.json'
    wait(lambda: json.loads(report.read_text()).get('exit_check') == 'ready'
         and json.loads(health.read_text()).get('exit_check') == 'ready', timeout=100)
    # A fresh manual choice starts without a reference. Only the strict
    # inlet sees two IPv6 connections close before TLS. MATCH retains both.
    no_ipv6 = Path('/run/netsec-no-v6-session')
    no_ipv6.touch()
    try:
        select('lf-remote', 'Fixture')
        wait(lambda: json.loads(health.read_text()).get('exit_check') == 'ready-ipv4', timeout=65)
        assert json.loads(report.read_text())['exit_check'] == 'ready'
    finally:
        no_ipv6.unlink()
    print('The strict inlet established an IPv4 city after two IPv6 session failures.', flush=True)
    digest = (runtime / 'config-digest').read_text()
    peer = json.loads(Path('/run/netsec-node.json').read_text())
    peer['listeners'][0]['port'] = 18084
    profile = Path('/run/netsec-standby.json')
    profile.write_text(json.dumps(peer))
    run('systemd-run', '--unit=control-standby', 'ip', 'netns', 'exec', 'outside',
        Path('/etc/netsec-core').read_text().strip(), '-d', '/run/netsec-standby', '-f', profile)
    wait(lambda: ':18084' in run('ip', 'netns', 'exec', 'outside', 'ss', '-lnt').stdout, timeout=20)
    started = time.time()
    different = Path('/run/netsec-different-exit')
    cold = Path('/run/netsec-validator-unavailable')
    cold.touch()
    try:
        run('systemctl', 'stop', 'control-node.service')
        wait(lambda: status()['mode'] == 'blocked', timeout=105)

        def independent_comparison():
            sample = json.loads(health.read_text())
            return (sample.get('managed_dns_ok') is False and sample.get('failure_stage') == 'validator-dns'
                    and sample.get('alternatives_ok') == 1 and sample.get('exit_check') == 'matched')

        wait(independent_comparison, timeout=95)
        history = json.loads((runtime / 'health-observations.json').read_text())
        assert any(item.get('dns_recovery') == 'cold-validator' and item.get('dns_candidates_ok') == 1
                   and not item['ok'] and not item['managed_dns_ok'] and item['duration_ms'] < 18000
                   for item in history if item['at'] >= started), history
        assert status()['mode'] == 'blocked' and not status()['authorization_lease']['active']
        assert control('lf-dns') == 'Standby' and control('lf-remote') == control('Choice') == 'Fixture'
        request('domestic.fixture.example', allowed=False)
        print('C tested a strict alternative without authorizing traffic on a DoH session alone.', flush=True)
        different.touch()
    finally:
        cold.unlink(missing_ok=True)
    wait(lambda: json.loads(health.read_text()).get('exit_check') == 'different', timeout=95)
    assert status()['mode'] == 'blocked'
    assert control('lf-dns') == 'Standby'
    assert control('Choice') == control('lf-remote') == 'Fixture'
    assert json.loads(health.read_text())['alternatives_ok'] == 1
    request('domestic.fixture.example', allowed=False)
    print('A responsive node in another country could only carry DNS.', flush=True)
    Path('/run/netsec-new-exit').touch()
    different.unlink()
    wait(lambda: status()['mode'] == 'proxy', timeout=120)
    ready_proxy('rules')
    wait(lambda: json.loads(report.read_text()).get('recovered_at', 0) >= started, timeout=100)
    assert all(control(group) == 'Standby' for group in groups)
    for path in (report, health, runtime / 'health-observations.json'):
        assert not any(address in path.read_text() for pair in TRACE_EXITS.values() for address in pair[:2])
    assert digest == (runtime / 'config-digest').read_text()
    checks = json.loads(report.read_text())['checks']
    assert checks['rules-https'] == checks['system-dns'] == 'passed', checks
    history = json.loads((runtime / 'health-observations.json').read_text())
    assert any(item.get('remote_leaf_rotated') and item['ok'] and item['at'] >= started for item in history)
    print('DNS, strict and desktop HTTPS recovered automatically on the same snapshot.', flush=True)

    # Choose the dead node explicitly. This clears the city reference, so
    # recovery now needs the two ordinary desktop PUTs used by the WebUI.
    stamp = json.loads(health.read_text())['core_stamp']
    select('lf-remote', 'Fixture')
    select('Choice', 'Fixture')
    wait(lambda: status()['mode'] == 'blocked', timeout=110)
    select('Choice', 'Standby')
    assert control('Choice') == 'Standby' and control('lf-remote') == 'Fixture'
    assert status()['mode'] == 'blocked'
    select('lf-remote', 'Standby')
    wait(lambda: status()['mode'] == 'proxy', timeout=60)
    ready_proxy('rules')
    assert json.loads(health.read_text())['core_stamp'] == stamp
    assert all(control(group) == 'Standby' for group in groups)
    print('Manual recovery passed without changing DNS or restarting the core.', flush=True)
    guarded_refresh(runtime, control)
    run('proxy-control', 'off')


def guarded_refresh(runtime, control):
    """Keep live choices through a queued rotation and a failed health check."""
    fixture = runpy.run_path('/etc/netsec-managed.py')
    stage = fixture['stage_tool']()
    marker = Path('/run/managed-source-rotation')
    report = runtime / 'profile-refresh.json'
    settled = Path('/var/lib/mihomo-source/selected/approved/rules/settled.json')
    authority = runtime / 'authorized-config'
    original = authority.read_text().strip()

    def update(change, decision):
        wait(lambda: not (runtime / 'source-apply.json').exists()
             and stage.read_record(runtime / 'health.json').get('ok') is True)
        marker.write_text(change)
        start = time.time()
        run('systemctl', 'start', 'mihomo-source-refresh.service')
        fixture['advance_refresh_window'](runtime, stage)
        path = runtime / 'source-apply-status.json'
        wait(lambda: stage.read_record(path).get('at', 0) >= start
             and stage.read_record(path).get('result') != 'pending', timeout=120)
        result = stage.read_record(path)
        assert result.get('decision') == decision, result
        return result

    def confirmed(digest):
        wait(lambda: status()['mode'] == 'proxy')
        current = ready_proxy('rules')
        assert current['authorization_lease']['active']
        assert current['last_proxy_health']['ok']
        assert stage.read_record(settled)['digest'] == authority.read_text().strip() == digest
        assert control('Choice') == control('lf-remote') == 'Standby'

    try:
        result = update('selected', 'exit-deferred')
        assert result['selection_issues'] == {'lf-remote': 'peer-changed', 'MATCH': 'peer-changed'}
        assert status()['source_fetch']['selection_issues'] == result['selection_issues']
        confirmed(original)

        update('unselected', 'verifying')
        candidate = stage.read_record(report)
        assert candidate['result'] == 'verifying' and candidate['previous_digest'] == original, candidate
        assert candidate['audit']['auto_approval']['categories'] == {'node_identity': 1}
        rotated = candidate['digest']
        assert rotated != original and stage.read_record(settled)['digest'] == original
        wait(lambda: stage.read_record(report).get('result') == 'accepted')
        confirmed(rotated)

        update('bad-auth', 'verifying')
        broken = stage.read_record(report)
        assert broken['result'] == 'verifying' and broken['previous_digest'] == rotated, broken
        assert broken['audit']['auto_approval']['categories'] == {'node_authentication': 1}
        wait(lambda: status()['mode'] == 'blocked', timeout=20)
        assert not status()['authorization_lease']['active']
        request('domestic.fixture.example', allowed=False)
        wait(lambda: stage.read_record(report).get('result') == 'rolled_back')
        assert stage.read_record(runtime / 'profile-refresh-pin.json')['digest'] == broken['digest']
        confirmed(rotated)
        print('The live exits survived rotation and a health rollback. Only verified snapshots received B leases.', flush=True)
    finally:
        marker.unlink(missing_ok=True)


def cached_recovery():
    route('rules')
    runtime = Path('/run/proxy-mode')
    source = Path('/var/lib/mihomo-source/selected')
    accepted = (runtime / 'config-digest').read_text().strip()
    settled = source / 'approved/rules/settled.json'
    wait(lambda: settled.exists() and json.loads(settled.read_text())['digest'] == accepted, timeout=130)
    download_status = source / 'status.json'
    accepted_status = download_status.read_bytes()
    accepted_download = source / 'generations' / json.loads(accepted_status)['generation']
    retained_download = runtime / 'fixture-accepted-download'
    shutil.copytree(accepted_download, retained_download)
    run('proxy-control', 'off')
    run('proxy-control', 'wait', 'direct')
    peer = json.loads(Path('/run/netsec-node.json').read_text())
    peer['listeners'][0]['port'] = 18081
    profile = Path('/run/netsec-recovered-node.json')
    profile.write_text(json.dumps(peer))
    core = Path('/etc/netsec-core').read_text().strip()
    run('systemd-run', '--unit=control-recovered-node', 'ip', 'netns', 'exec', 'outside', core,
        '-d', '/run/netsec-recovered-node', '-f', profile)
    wait(lambda: ':18081' in run('ip', 'netns', 'exec', 'outside', 'ss', '-lnt').stdout, timeout=20)
    candidate = Path('/run/managed-source-cached-fixture')
    candidate.touch()
    try:
        downloaded = run('mihomo-source-admin', 'refresh', '--generation').stdout.strip()
    finally:
        candidate.unlink()
    run('systemctl', 'stop', 'control-node.service')
    failure = run('proxy-control', 'routing', 'rules', timeout=120, required=False)
    assert failure.returncode and 'health, timeout' in failure.stdout and 'recover --cached' in failure.stdout, failure
    blocked = status()
    assert blocked['mode'] == 'blocked' and blocked['routing_phase'] == 'verifying', blocked
    assert (runtime / 'config-digest').read_text().strip() == accepted
    download_record = json.loads(download_status.read_text())
    assert (source / 'current').resolve().name != download_record['generation']
    actual_status = download_status.read_bytes()
    helper_pid = run('systemctl', 'show', 'mihomo.service', '-p', 'MainPID', '--value').stdout

    generation = source / 'generations' / download_record['generation']
    manifest = json.loads((generation / 'source-manifest.json').read_text())
    manifest['policy'] = '0' * 64
    incompatible = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    incompatible_path = generation.with_name(incompatible)
    shutil.copytree(generation, incompatible_path)
    (incompatible_path / 'source-manifest.json').write_text(json.dumps(manifest))
    restore_download = not accepted_download.exists()
    if restore_download:
        shutil.copytree(retained_download, accepted_download)
    try:
        for record, code in ((None, 'no-download'), (accepted_status, 'already-accepted'),
                             (json.dumps(dict(download_record, generation=incompatible)).encode(), 'policy-mismatch')):
            if record is None:
                download_status.unlink()
            else:
                download_status.write_bytes(record)
            refusal = run('proxy-control', 'recover', '--cached', timeout=20, required=False)
            assert refusal.returncode and f'recovery-cached: {code}' in refusal.stdout, (code, refusal)
            assert '--cached' not in refusal.stdout and status()['source_recovery_cache'] == code, refusal
            assert status()['routing_epoch'] == blocked['routing_epoch']
            assert run('systemctl', 'show', 'mihomo.service', '-p', 'MainPID', '--value').stdout == helper_pid
    finally:
        download_status.write_bytes(actual_status)
        shutil.rmtree(incompatible_path)
        shutil.rmtree(retained_download)
        if restore_download:
            shutil.rmtree(accepted_download)
    run('proxy-control', 'off')
    run('proxy-control', 'wait', 'direct')
    direct = status()
    assert direct['ready'] and direct['routing_consistent'] and direct['routing_phase'] == 'inactive', direct
    assert direct['routing_applied'] is None and direct['routing_epoch'] > blocked['routing_epoch'], direct
    assert 'rules verification belongs to a different boot' not in direct['reasons'], direct

    # Bring back proxy intent and wait for the old snapshot to fail in C.
    with subprocess.Popen(['proxy-control', 'routing', 'rules'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, start_new_session=True) as start:
        try:
            wait(lambda: status()['mode'] == 'blocked' and status()['routing_phase'] == 'verifying', timeout=35)
            wait(lambda: status().get('last_proxy_health', {}).get('failure_stage') == 'validator-dns', timeout=60)
        finally:
            start.send_signal(signal.SIGINT)
            stdout, stderr = start.communicate(timeout=35)
        assert start.returncode == 130 and 'health, interrupted' in stdout, (stdout, stderr)
        assert 'mixed-request -> validator-dns' in stdout, stdout
    interrupted_epoch = status()['routing_epoch']
    requests = Path('/run/managed-source-requests').read_bytes()
    result = run('proxy-control', 'on', timeout=210)
    assert 'one same-source recovery (recover-cached)' in result.stdout, result.stdout
    assert Path('/run/managed-source-requests').read_bytes() == requests
    assert (runtime / 'config-digest').read_text().strip() == downloaded
    approval = json.loads((runtime / 'profile-refresh.json').read_text())['last_auto_approval']
    assert set(approval['categories']) == {'node_identity', 'node_authentication', 'node_transport'}, approval
    result = ready_proxy('rules')
    assert result['routing_epoch'] > interrupted_epoch + 1, result
    recovered = hashlib.sha256(b'Recovered').hexdigest()
    assert result['sampled_egress_identity'] == recovered[:12], result
    assert result['last_proxy_health']['dns_leaf'] == recovered[:12], result
    history = json.loads((runtime / 'health-observations.json').read_text())
    assert any(item.get('digest') == downloaded and item.get('dns_leaf_rotated')
               and item.get('leaf_sessions', {}).get('session-unavailable', 0) >= 3 for item in history), history
    assert (runtime / 'source-refresh-pending').exists() and not (runtime / 'source-refresh-ready').exists()
    print('Cached recovery stayed in C until the new snapshot proved DNS and HTTP through the usable leaf.', flush=True)

    def healthy_dns_sample():
        for item in json.loads((runtime / 'health-observations.json').read_text()):
            # A successful trial reports the new leaf's session in the same round.
            if (item.get('digest') == downloaded and item.get('ok') and not item.get('dns_leaf_rotated')
                    and item.get('dns_leaf') == recovered[:12] and item.get('dns_leaf_session') == 'ok'
                    and item.get('dns_survey_tested', 0) >= 4):
                assert item['leaf_sessions']['ok'] == 1 and item['dns_survey_ok'] == 1, item
                assert item['dns_survey_total'] == 6 and sum(item['leaf_sessions'].values()) <= 4, item
                return True
        return False

    wait(healthy_dns_sample, timeout=90)
    print('The bounded DNS survey retained the working selection.', flush=True)
    wait(lambda: json.loads(settled.read_text())['digest'] == downloaded, timeout=90)
    blocked_node_recovery()
    run('systemctl', 'stop', 'control-recovered-node.service')
    wait(lambda: status()['mode'] == 'blocked', timeout=100)
    request('domestic.fixture.example', allowed=False)
    run('systemd-run', '--unit=control-original-node', 'ip', 'netns', 'exec', 'outside', core,
        '-d', '/run/netsec-original-node', '-f', '/run/netsec-node.json')
    wait(lambda: ':18080' in run('ip', 'netns', 'exec', 'outside', 'ss', '-lnt').stdout, timeout=20)
    result = run('proxy-control', 'on', timeout=210)
    assert 'one same-source recovery (recover)' in result.stdout, result
    ready_proxy('rules')
    assert Path('/run/managed-source-requests').read_bytes() == requests + b'/one\n'
    assert not (runtime / 'source-recovery').exists()
    assert all('expires' not in run('nft', 'list', 'set', 'inet', 'lf_filter', names).stdout
               for names in ('source_recovery4', 'source_recovery6'))


def recovery_window(runtime, outcome):
    marker = Path('/run/managed-source-recover-hold')
    active = Path('/run/managed-source-recover-active')
    unit = f'routing-recover-{outcome}.service'
    uid = run('id', '-u', 'mihomo-fetch').stdout.strip()
    wire = ('ip', 'netns', 'exec', 'outside', 'nft')
    run(*wire, '-f', '-', input='''
table inet recovery_wire {
 chain incoming { type filter hook prerouting priority -300; policy accept;
  iifname "peer0" tcp dport { 18080, 18082 } counter
 }
}
''')
    marker.touch()
    try:
        run('systemd-run', '--no-block', f'--unit={unit}', 'proxy-control', 'recover')
        # The recovery transaction first stops the core and establishes C.
        wait(active.exists, 40)
        assert status()['mode'] == 'blocked'
        assert (runtime / 'intent').read_text().strip() == 'proxy'
        assert '1.1.1.1 . 443' in run('nft', 'list', 'set', 'inet', 'lf_filter',
                                     'source_recovery4').stdout
        for identity in (uid, '1000'):
            for port in (443, 18080):
                # The node IP equals the subscription IP in this fixture.
                # Only the source downloader may open the leased HTTPS port.
                result = run('setpriv', f'--reuid={identity}', '--clear-groups', 'curl',
                             '--noproxy', '*', '-ksS', '--max-time', '1',
                             f'https://1.1.1.1:{port}/outside-probe', required=False)
                assert (result.returncode == 0) == (identity == uid and port == 443), result
        for target in ('http://203.0.113.10:18082/', 'http://[2001:db8:dead::1]:18082/'):
            for prefix in (['setpriv', '--reuid=1000', '--clear-groups'],
                           ['ip', 'netns', 'exec', 'routing-guest-240']):
                assert run(*prefix, 'curl', '--noproxy', '*', '-fsS', '--max-time', '1',
                           target, required=False).returncode != 0
        assert 'counter packets 0 bytes 0' in run(*wire, 'list', 'table', 'inet', 'recovery_wire').stdout
        if outcome == 'expire':
            # Freeze both userspace paths so only the kernel clock can revoke.
            with Path('/tmp/recovery-stream').open('wb') as output:
                stream = subprocess.Popen(['setpriv', f'--reuid={uid}', '--clear-groups', 'curl',
                                           '--noproxy', '*', '-ksSN', '--max-time', '70',
                                           'https://1.1.1.1/recovery-stream'], stdout=output)
                try:
                    wait(lambda: output.tell() > 20, 5)
                    run('systemctl', 'freeze', 'proxy-mode.service', unit)
                    try:
                        wait(lambda: '1.1.1.1 . 443' not in run(
                            'nft', 'list', 'set', 'inet', 'lf_filter', 'source_recovery4').stdout, 62)
                        assert (runtime / 'source-recovery').exists()
                        assert run('setpriv', f'--reuid={uid}', '--clear-groups', 'curl',
                                   '--noproxy', '*', '-ksS', '--max-time', '1',
                                   'https://1.1.1.1/outside-probe', required=False).returncode != 0
                        received = output.tell()
                        time.sleep(.5)
                        assert output.tell() == received and stream.poll() is None
                    finally:
                        run('systemctl', 'thaw', 'proxy-mode.service', unit)
                finally:
                    stream.terminate()
                    stream.wait(timeout=5)
        else:
            run('systemctl', 'start', 'mihomo-source-recovery-revoke.service')
            assert not (runtime / 'source-recovery').exists()
    finally:
        marker.unlink(missing_ok=True)
        run('systemctl', 'stop', unit)
        active.unlink(missing_ok=True)
        run(*wire, 'delete', 'table', 'inet', 'recovery_wire')
    assert status()['mode'] == 'blocked'


def old_peer():
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(('100.67.0.1', 18081))
    listener.listen()
    while True:
        stream, _ = listener.accept()
        def push(connection=stream):
            try:
                while True:
                    connection.sendall(b'push\n')
                    time.sleep(.1)
            except OSError:
                connection.close()
        threading.Thread(target=push, daemon=True).start()


def old_client():
    stream = socket.create_connection(('100.67.0.1', 18081), timeout=4)
    stream.settimeout(.5)
    count = 0
    while True:
        try:
            data = stream.recv(4096)
            if not data:
                break
            count += len(data)
            Path('/tmp/routing-old-replies').write_text(str(count))
        except TimeoutError:
            pass


DELAY_PATH = '/speed?policy=root'
DELAY_TARGET = 'https://source.fixture.example:17443' + DELAY_PATH
DELAY_RECORDS = Path('/run/netsec-delay-records.jsonl')
DELAY_HOLD = Path('/run/netsec-delay-hold')
DELAY_COLD = Path('/run/netsec-delay-cold')
DELAY_REDIRECT = Path('/run/netsec-delay-redirect')
DELAY_READY = Path('/run/netsec-delay-ready')


def cold_start():
    unit = 'control-http-8080.service'
    run('systemctl', 'freeze', unit)
    with ThreadPoolExecutor(max_workers=1) as executor:
        startup = executor.submit(run, 'proxy-control', 'on', timeout=125)
        try:
            wait(lambda: Path('/run/mihomo-core/core/mihomo.sock').is_socket(), timeout=35)
            time.sleep(36)
            assert not startup.done(), 'cold startup returned before its health target was warm'
            assert Path('/run/proxy-mode/status').read_text().strip() == 'blocked'
        finally:
            run('systemctl', 'thaw', unit)
        assert 'Routing switch succeeded: rules' in startup.result().stdout
    assert 'Routing already active: rules' in run('proxy-control', 'on').stdout
    print('The first start waited through cold health targets in C and committed B.', flush=True)


# Trace response data only. No connections leave the fixture network.
TRACE_EXITS = {
    'initial': ('203.198.1.1', '2404:c800::1', 'HK'),
    'different': ('223.5.5.5', '2400:3200::1', 'CN'),
    'new': ('203.198.1.2', '2406:da1e::1', 'HK'),
}


def delay_origin(automatic=False):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        cold = True

        def do_GET(self):
            if automatic and self.path == '/cdn-cgi/trace':
                assert self.headers['Host'] == 'one.one.one.one'
                key = next((key for key in ('different', 'new')
                            if Path(f'/run/netsec-{key}-exit').exists()), 'initial')
                v4, v6, country = TRACE_EXITS[key]
                ip = v6 if self.connection.family == socket.AF_INET6 else v4
                body = f'ip={ip}\nloc={country}\n'.encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(204 if automatic and self.path in ('/probe', '/desktop') else 404)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_HEAD(self):
            record = (self.path, self.client_address[0], self.connection.getsockname()[0])
            with DELAY_RECORDS.open('a') as output:
                output.write(json.dumps(record) + '\n')
            if self.cold and DELAY_COLD.exists():
                time.sleep(.4)
            self.cold = False
            deadline = time.monotonic() + 12
            while DELAY_HOLD.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            redirect = self.path == DELAY_PATH and DELAY_REDIRECT.exists()
            self.send_response(302 if redirect else 204)
            if redirect:
                self.send_header('Location', '/unapproved')
            self.end_headers()

    tls_path = Path(json.loads(Path('/etc/netsec-managed.json').read_text())['tls'])
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tls_path / 'trusted.pem', tls_path / 'trusted.key')
    server = ThreadingHTTPServer(('0.0.0.0', 17443), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    if automatic:
        class IPv6Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6

            def get_request(self):
                connection, client = super().get_request()
                if Path('/run/netsec-no-v6-session').exists():
                    with connection:
                        connection.settimeout(1)
                        connection.recv(8192)
                    raise OSError('IPv6 session unavailable')
                return context.wrap_socket(connection, server_side=True), client

        for family, host in ((ThreadingHTTPServer, '203.0.113.10'), (ThreadingHTTPServer, '1.0.0.1'),
                             (IPv6Server, '2606:4700:4700::1001')):
            desktop = family((host, 443), Handler)
            if family is not IPv6Server:
                desktop.socket = context.wrap_socket(desktop.socket, server_side=True)
            threading.Thread(target=desktop.serve_forever, daemon=True).start()
    DELAY_READY.touch()
    server.serve_forever()


def check_delay_controls(mode):
    health = 'http://node.fixture.example:8080/'
    desktop = runpy.run_path('/etc/netsec_desktop.py')
    uid, front = desktop['USER'].pw_uid, desktop['SOCKET']
    direct = '/run/mihomo-core/core/mihomo.sock'
    group = 'Choice' if mode == 'rules' else 'lf-remote'

    def controller(path, root=False):
        select = [] if root else ['setpriv', f'--reuid={uid}', '--clear-groups']
        result = run(*select, 'curl', '--noproxy', '*', '--max-time', '13', '-sS', '-w', '\n%{http_code}',
                     '--unix-socket', direct if root else front,
                     '-H', 'X-Forwarded-For: 127.0.0.1',
                     f'http://localhost/{path}', timeout=16)
        body, status = result.stdout.rsplit('\n', 1)
        return int(status), json.loads(body)

    def speed(route, name, target, milliseconds=10000, root=False):
        query = urlencode({'url': target, 'timeout': milliseconds})
        return controller(f'{route}/{quote(name, safe="")}/delay?{query}', root=root)

    def records():
        return [json.loads(line) for line in DELAY_RECORDS.read_text().splitlines()] if DELAY_RECORDS.exists() else []

    assert controller('configs')[1]['unified-delay'] is True
    dns_path = 'dns/query?name=node.fixture.example&type=A'
    assert controller(dns_path)[0] == 200
    initial = len(records())
    DELAY_COLD.touch()
    started = time.monotonic()
    try:
        single = speed('proxies', 'Fixture', DELAY_TARGET)
        elapsed = (time.monotonic() - started) * 1000
    finally:
        DELAY_COLD.unlink(missing_ok=True)
    whole = speed('group', group, DELAY_TARGET)
    assert single[0] == 200 and single[1]['delay'] > 0, (mode, single)
    assert elapsed - single[1]['delay'] >= 350, (mode, elapsed, single)
    assert whole[0] == 200 and whole[1]['Fixture'] > 0, (mode, whole)
    delivered = records()[initial:]
    assert len(delivered) == 4 and all(path == DELAY_PATH and peer == local for path, peer, local in delivered), delivered

    for target in (DELAY_TARGET.replace('https:', 'http:'), DELAY_TARGET.replace('17443', '17444'),
                   DELAY_TARGET.replace('/speed', '/unapproved'), DELAY_TARGET.replace('policy=root', 'policy=other'),
                   DELAY_TARGET.replace('source.fixture.example', 'other.fixture.example')):
        assert speed('proxies', 'Fixture', target)[0] == 403, target
        assert speed('group', group, target)[0] == 403, target
    assert speed('proxies', 'Fixture', DELAY_TARGET, 0)[0] == 400
    assert speed('proxies', 'Fixture', 'http://cp.cloudflare.com/generate_204', 15000)[0] == 200
    assert speed('group', 'lf-remote', health, 1200)[0] == 403
    assert speed('proxies', 'DIRECT', DELAY_TARGET)[0] == 503
    assert [entry[0] for entry in records()[initial:]] == [DELAY_PATH] * 6
    if mode == 'rules':
        # Exercise the exact privileged fallback path also used by health.py.
        wait(lambda: speed('group', 'lf-remote', health, 1200, root=True)[0] == 200, timeout=15)
        DELAY_REDIRECT.touch()
        try:
            assert speed('proxies', 'Fixture', DELAY_TARGET)[0] == 503
            assert [entry[0] for entry in records()[initial + 6:]] == [DELAY_PATH]
        finally:
            DELAY_REDIRECT.unlink(missing_ok=True)

        before = len(records())
        DELAY_HOLD.touch()
        with ThreadPoolExecutor(max_workers=4) as executor:
            single_jobs = [executor.submit(speed, 'proxies', 'Fixture', DELAY_TARGET) for _ in range(3)]
            batch = executor.submit(speed, 'group', group, DELAY_TARGET)
            try:
                wait(lambda: len(records()) >= before + 4, timeout=6)
                assert speed('group', group, DELAY_TARGET)[0] == 429
            finally:
                DELAY_HOLD.unlink(missing_ok=True)
            results = [job.result()[0] for job in [*single_jobs, batch]]
        assert results == [200] * 4, results
        # Freeze only the publisher and move the lease deadline forward in
        # the isolated fixture so the live held request must be canceled.
        lease = Path('/run/proxy-mode/authorization.json')
        staged = lease.with_suffix('.fixture')
        wait(lambda: json.loads(lease.read_text())['until'] > time.clock_gettime(time.CLOCK_BOOTTIME) + 5,
             timeout=15)
        run('systemctl', 'freeze', 'proxy-mode.service')
        original = lease.read_bytes()
        DELAY_HOLD.touch()
        before = len(records())
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(speed, 'proxies', 'Fixture', DELAY_TARGET)
                wait(lambda: len(records()) > before, timeout=5)
                expired = dict(json.loads(original), until=time.clock_gettime(time.CLOCK_BOOTTIME) + .4)
                staged.write_text(json.dumps(expired))
                staged.replace(lease)
                assert pending.result(timeout=4)[0] == 504
            assert controller(dns_path)[0] == 403
            assert speed('group', group, DELAY_TARGET)[0] == 403
            assert controller('proxies')[0] == 200
            assert controller(dns_path, root=True)[0] == 200
            assert controller('dns/query?name=unapproved.fixture.example&type=A', root=True)[0] == 403
            assert len(records()) == before + 1, records()[before:]
        finally:
            DELAY_HOLD.unlink(missing_ok=True)
            staged.write_bytes(original)
            staged.replace(lease)
            run('systemctl', 'thaw', 'proxy-mode.service')
    print(f'{mode}: exact desktop delay URL, real leaf, root-only health and request limits verified', flush=True)


def check():
    if Path('/etc/netsec-gui-webdriver.json').exists():
        run('systemd-run', '--unit=netsec-delay-origin', 'ip', 'netns', 'exec', 'outside',
            sys.executable, __file__, 'delay-origin')
        wait(DELAY_READY.exists, timeout=25)
        current = status()
        assert current['routing_applied'] == 'rules', current
        for target in ('rules', 'proxy-only'):
            if target != 'rules':
                route(target)
            run(sys.executable, '/etc/netsec-control.py', 'check_gui_controls')
            check_delay_controls(target)
            print(run(sys.executable, '/etc/netsec-gui-webdriver.py', 'check', timeout=180).stdout,
                  end='', flush=True)
        route('rules')
        run(sys.executable, '/etc/netsec-control.py', 'check_gui_controls')
        print('desktop controls preserved system ownership in both submodes; root restored rules', flush=True)
        return

    run('systemd-run', '--unit=routing-http', 'ip', 'netns', 'exec', 'outside',
        sys.executable, '-m', 'http.server', '18082', '--bind', '0.0.0.0')
    run('systemd-run', '--unit=routing-old-peer', 'ip', 'netns', 'exec', 'outside', sys.executable, __file__, 'peer')
    wait(lambda: run('ip', 'netns', 'exec', 'outside', 'curl', '--noproxy', '*',
                     '-fsS', 'http://203.0.113.10:18082/', required=False).returncode == 0)
    current = status()
    assert current['routing_applied'] == 'rules', current
    run(sys.executable, '/etc/netsec-control.py', 'check_gui_controls')
    request('domestic.fixture.example')
    request('denied.fixture.example', False)
    lan_request()
    print(run(sys.executable, '/etc/netsec-assurance.py', 'dns-roles').stdout, end='', flush=True)
    source = Path('/var/lib/mihomo-source/selected').resolve()
    wait(lambda: (source / 'approved/rules/settled.json').exists(), 100)
    rule_snapshot = json.loads((source / 'approved/rules/settled.json').read_text())['digest']
    original = (source / 'approved/rules' / rule_snapshot / 'source-data.json').read_bytes()
    run('systemd-run', '--unit=routing-old-client', 'setpriv', '--reuid=1000', '--clear-groups',
        sys.executable, __file__, 'client')
    old_replies = Path('/tmp/routing-old-replies')
    wait(old_replies.exists)

    strict = route('proxy-only')
    print(run(sys.executable, '/etc/netsec-assurance.py', 'dns-roles').stdout, end='', flush=True)
    run(sys.executable, '/etc/netsec-control.py', 'check_gui_controls')
    assert strict['capabilities']['icmp'] == 'blocked'
    assert strict['capabilities']['udp'] == 'not-probed'
    assert strict['capabilities']['dns'] == 'validated-via-proxy'
    request('domestic.fixture.example')
    request('denied.fixture.example')
    request('denied.fixture.example', uid=1100)
    request('denied.fixture.example', uid=600001)
    time.sleep(.7)
    before = old_replies.read_text()
    time.sleep(1)
    assert old_replies.read_text() == before, 'old LAN pushes crossed the strict boundary'
    check_routing_loss(old_replies)
    run('systemctl', 'stop', 'routing-old-client.service', 'routing-old-peer.service')
    wait(lambda: (source / 'approved/proxy-only/settled.json').exists(), 180)
    strict_snapshot = json.loads((source / 'approved/proxy-only/settled.json').read_text())['digest']
    assert (source / 'approved/proxy-only' / strict_snapshot / 'source-data.json').read_bytes() == original

    # Observe the physical peer independently of host/core policy verdicts.
    run('ip', 'netns', 'exec', 'outside', 'nft', '-f', '-', input='''
table inet routing_wire {
 chain incoming { type filter hook prerouting priority -300; policy accept;
  iifname "peer0" ip daddr 1.1.1.1 meta l4proto { tcp, udp } th dport 18080 counter return comment "node"
  iifname "peer0" meta l4proto udp th dport { 67, 68, 546, 547 } return
  iifname "peer0" meta l4proto { tcp, udp } counter comment "unexpected"
 }
}
''')
    for uid in (0, 1000, 1100, 600001):
        for family, target in (('-4', '100.67.0.1'), ('-6', '[fd42:96::1]')):
            denied = run('setpriv', f'--reuid={uid}', '--clear-groups', 'curl', family, '--noproxy', '*',
                         '-fsS', '--max-time', '1', f'http://{target}:18082/', required=False)
            assert denied.returncode != 0, (uid, target)
        for address in ('203.0.113.53', '100.67.0.1'):
            run('setpriv', f'--reuid={uid}', '--clear-groups', 'dig', '+time=1', '+tries=1',
                '@' + address, '-p', '853', 'unsigned.fixture.example', required=False)
    # Configured transparent IPv4 guests work; other routed traffic is refused.
    for interface, subnet, allowed in (('virbr0', '122', False), ('waydroid0', '240', True)):
        namespace, peer = 'routing-guest-' + subnet, 'routing-peer' + subnet
        run('ip', 'netns', 'add', namespace)
        run('ip', 'link', 'add', interface, 'type', 'veth', 'peer', 'name', peer)
        run('ip', 'link', 'set', peer, 'netns', namespace)
        run('ip', 'addr', 'add', f'192.168.{subnet}.1/24', 'dev', interface)
        run('ip', '-6', 'addr', 'add', f'fd42:{subnet}::1/64', 'dev', interface, 'nodad')
        run('ip', 'link', 'set', interface, 'up')
        run('ip', '-n', namespace, 'addr', 'add', f'192.168.{subnet}.2/24', 'dev', peer)
        run('ip', '-n', namespace, '-6', 'addr', 'add', f'fd42:{subnet}::2/64', 'dev', peer, 'nodad')
        run('ip', '-n', namespace, 'link', 'set', peer, 'up')
        run('ip', '-n', namespace, 'link', 'set', 'lo', 'up')
        run('ip', '-n', namespace, 'route', 'add', 'default', 'via', f'192.168.{subnet}.1')
        run('ip', '-n', namespace, '-6', 'route', 'add', 'default', 'via', f'fd42:{subnet}::1')
        for target in ('203.0.113.10', '[2001:db8:dead::1]', '100.67.0.1'):
            reached = run('ip', 'netns', 'exec', namespace, 'curl', '--noproxy', '*', '-fsS',
                          '--max-time', '3', f'http://{target}:18082/', required=False).returncode == 0
            assert reached == (allowed and target == '203.0.113.10'), (interface, target, reached)
    for uid in (1100, 600001):
        answer = run('setpriv', f'--reuid={uid}', '--clear-groups', 'dig', '+short', '+time=3', '+tries=1',
                     '@127.0.0.1', 'unsigned.fixture.example', 'A').stdout
        assert '203.0.113.42' in answer and '198.18.' not in answer, answer
    request('denied.fixture.example')
    raw = run('dig', '+time=3', '+tries=1', '+short', '@127.0.0.1', '-p', '1056',
              'unsigned.fixture.example', 'A').stdout
    assert '203.0.113.42' in raw and '198.18.' not in raw, raw
    run('python3', '/etc/netsec-assurance.py', 'dns', timeout=100)
    # A refresh must resolve real source/node addresses and download over the proxy.
    run('systemctl', 'start', 'mihomo-source-refresh.service', timeout=160)
    wait(lambda: status()['ready'])
    wire = json.loads(run('ip', 'netns', 'exec', 'outside', 'nft', '-j', 'list', 'table', 'inet', 'routing_wire').stdout)
    counters = {}
    for entry in wire['nftables']:
        rule = entry.get('rule', {})
        for expression in rule.get('expr', []):
            if 'counter' in expression and rule.get('comment'):
                counters[rule['comment']] = expression['counter']['packets']
    assert counters.get('node', 0) > 0 and counters.get('unexpected') == 0, counters
    node_log = run('journalctl', '-u', 'control-node.service', '--no-pager').stdout
    assert '203.0.113.10:18082' in node_log, 'the remote node did not receive the application target'
    print('Wire evidence: application TCP, source refresh and real DNS used only pinned node transports', counters, flush=True)

    # Repeating a ready selection must preserve the core and policy generation.
    pid = run('systemctl', 'show', 'mihomo.service', '-p', 'MainPID', '--value').stdout
    epoch = status()['routing_epoch']
    route('proxy-only')
    assert run('systemctl', 'show', 'mihomo.service', '-p', 'MainPID', '--value').stdout == pid
    assert status()['routing_epoch'] == epoch
    invalid = run('proxy-control', 'routing', '../rules', required=False)
    assert invalid.returncode and status()['routing_epoch'] == epoch

    run('proxy-control', 'off')
    wait(lambda: json.loads(Path('/run/proxy-mode/state.json').read_text())['mode'] == 'direct')
    assert json.loads(Path('/run/proxy-mode/routing.json').read_text())['routing_requested'] == 'proxy-only'
    lan_request()
    run('proxy-control', 'on', timeout=160)
    assert status()['routing_applied'] == 'proxy-only'

    # Emulate an activation whose new routing artifacts no longer match the
    # previous boot-scoped selection, with direct intent already committed.
    run('proxy-control', 'off')
    runtime = Path('/run/proxy-mode')
    active = runtime / 'routing-active'
    epoch_before_reload = json.loads((runtime / 'routing.json').read_text())['routing_epoch']
    active.unlink()
    active.symlink_to('/etc')
    run('systemctl', 'reload', 'nftables.service', timeout=20)
    run('systemctl', 'restart', 'proxy-mode.service', timeout=20)
    assert (runtime / 'intent').read_text().strip() == 'direct'
    assert json.loads((runtime / 'state.json').read_text())['mode'] == 'direct'
    direct = json.loads((runtime / 'routing.json').read_text())
    assert direct['routing_requested'] == 'rules' and direct['routing_epoch'] > epoch_before_reload
    assert not (runtime / 'authorized-config').exists()
    assert run('systemctl', 'is-active', 'mihomo.service', required=False).returncode != 0
    route('proxy-only')

    # Missing complete evidence remains C and cannot reuse a prior epoch proof.
    baseline = source / 'approved/rules' / rule_snapshot / 'source-data.json'
    corrupt = baseline.read_bytes()
    baseline.write_bytes(b'{}')
    try:
        failed = run('proxy-control', 'routing', 'rules', required=False, timeout=160)
        assert failed.returncode and 'prepare' in failed.stdout, failed
        wait(lambda: json.loads(Path('/run/proxy-mode/state.json').read_text())['mode'] == 'blocked')
        assert json.loads(Path('/run/proxy-mode/routing.json').read_text())['routing_requested'] == 'rules'
        assert run('proxy-control', 'status', 'proxy', '--check', required=False).returncode != 0
    finally:
        baseline.write_bytes(corrupt)
    restored = route('rules')
    assert restored['routing_epoch'] > epoch
    request('domestic.fixture.example')
    request('denied.fixture.example', False)

    with ThreadPoolExecutor(max_workers=2) as workers:
        jobs = [workers.submit(run, 'proxy-control', 'routing', mode, required=False, timeout=160)
                for mode in ('proxy-only', 'rules')]
        results = [job.result() for job in jobs]
    assert any(result.returncode == 0 for result in results), results
    wait(lambda: status()['ready'])
    last = status()
    assert last['routing_applied'] == last['routing_requested']
    route('proxy-only')
    run('systemctl', 'stop', 'mihomo.service')
    wait(lambda: status()['mode'] == 'blocked', timeout=20)
    recovery_window(runtime, 'revoke')
    assert status()['routing_requested'] == 'proxy-only'
    route('proxy-only')
    interrupt_waiting_switch(runtime)
    recover_source(runtime)
    route('proxy-only')
    print(run('python3', '/etc/netsec-assurance.py', 'lease', timeout=240).stdout, end='', flush=True)
    wait(lambda: status()['ready'])
    print('Routing: bidirectional switches, idempotence, off/on memory, corruption failure, concurrency, '
          'interrupted wait recovery and kernel expiry passed', flush=True)


if __name__ == '__main__':
    {'check': check, 'peer': old_peer, 'client': old_client, 'delay-origin': delay_origin,
     'automatic-recovery': automatic_recovery, 'automatic-origin': lambda: delay_origin(True),
     'cold-start': cold_start, 'cached-recovery': cached_recovery}[sys.argv[1]]()
